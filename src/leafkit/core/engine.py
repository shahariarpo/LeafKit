"""Merge, split, rotate, delete, and reorder PDF pages.

This module is UI-free (AGENT.md section 3): it must never import PySide6.
Every public function is atomic: it either produces the complete output file
or leaves the destination untouched.
"""

from __future__ import annotations

import os
import tempfile
from collections.abc import Iterable, Mapping, Sequence
from contextlib import ExitStack
from pathlib import Path

import pikepdf

from leafkit.core.errors import (
    CorruptPdfError,
    EncryptedPdfError,
    InvalidRotationError,
    OutputExistsError,
    PageOutOfBoundsError,
    PageSelectionError,
)
from leafkit.core.fileio import (
    atomic_write,
    check_input_file,
    commit_staged_outputs,
    ensure_distinct,
    ensure_output_available,
    fsync_file,
)
from leafkit.core.progress import (
    CancelCheck,
    ProgressCallback,
    check_cancelled,
    report,
)
from leafkit.core.ranges import parse_page_ranges

_ALLOWED_ROTATIONS = (90, 180, 270)


def page_count(path: Path) -> int:
    """Return the number of pages in ``path``."""
    with open_pdf(path) as pdf:
        return len(pdf.pages)


def merge(
    inputs: Sequence[Path],
    output: Path,
    *,
    overwrite: bool = False,
    progress: ProgressCallback | None = None,
    cancelled: CancelCheck | None = None,
) -> Path:
    """Merge ``inputs`` in order into ``output``."""
    paths = [Path(path) for path in inputs]
    if not paths:
        raise PageSelectionError("Nothing to merge: add at least one PDF.")
    output = Path(output)
    for path in paths:
        check_input_file(path)
        ensure_distinct(path, output)
    ensure_output_available(output, overwrite=overwrite)

    with ExitStack() as stack:
        sources = [stack.enter_context(open_pdf(path)) for path in paths]
        merged = pikepdf.new()
        report(progress, 0, len(sources))
        for index, source in enumerate(sources, start=1):
            check_cancelled(cancelled)
            merged.add_pages_from(source)
            report(progress, index, len(sources))
        check_cancelled(cancelled)
        _write_pdf(merged, output, overwrite=overwrite)
    return output


def split(
    input: Path,
    output_dir: Path,
    ranges: str,
    *,
    overwrite: bool = False,
    progress: ProgressCallback | None = None,
    cancelled: CancelCheck | None = None,
) -> list[Path]:
    """Split ``input`` into one file per page range.

    ``ranges`` uses 1-based inclusive syntax, e.g. ``"1-3, 5, 8-end"``.
    Returns the written paths in the order of the ranges.

    All parts are written to hidden temporary files first and renamed only when
    every part is complete. Cancelling (or failing) therefore removes the
    temporary files and leaves no partial output behind.
    """
    source = check_input_file(Path(input))
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    with open_pdf(source) as pdf:
        parsed = parse_page_ranges(ranges, len(pdf.pages))
        targets = [
            (page_range, output_dir / f"{source.stem}_p{page_range.label}.pdf")
            for page_range in parsed
        ]
        # Generated names must never resolve back to the source, even when
        # overwrite is enabled or the output directory contains symlinks.
        for _, target in targets:
            ensure_distinct(source, target)
        _ensure_unique_targets(targets)
        _ensure_targets_available(targets, overwrite)

        staged: list[tuple[Path, Path]] = []
        try:
            total = len(targets)
            report(progress, 0, total)
            for index, (page_range, target) in enumerate(targets, start=1):
                check_cancelled(cancelled)
                part = pikepdf.new()
                part.pages.extend(pdf.pages[page_range.start - 1 : page_range.stop])
                temp = _temporary_sibling(target)
                staged.append((temp, target))
                part.save(temp)
                fsync_file(temp)
                report(progress, index, total)

            check_cancelled(cancelled)
            _ensure_targets_available(targets, overwrite)
            commit_staged_outputs(staged, overwrite=overwrite)
            staged.clear()
        except BaseException:
            for temp, _ in staged:
                temp.unlink(missing_ok=True)
            raise

    return [target for _, target in targets]


def split_every_page(
    input: Path,
    output_dir: Path,
    *,
    overwrite: bool = False,
    progress: ProgressCallback | None = None,
    cancelled: CancelCheck | None = None,
) -> list[Path]:
    """Split ``input`` into one file per page."""
    count = page_count(input)
    ranges = ", ".join(str(number) for number in range(1, count + 1))
    return split(
        input,
        output_dir,
        ranges,
        overwrite=overwrite,
        progress=progress,
        cancelled=cancelled,
    )


def split_every_n_pages(
    input: Path,
    output_dir: Path,
    pages_per_file: int,
    *,
    overwrite: bool = False,
    progress: ProgressCallback | None = None,
    cancelled: CancelCheck | None = None,
) -> list[Path]:
    """Split ``input`` into chunks of ``pages_per_file`` pages (last may be shorter)."""
    if pages_per_file < 1:
        raise ValueError("pages_per_file must be at least 1")
    count = page_count(input)
    chunks: list[str] = []
    for start in range(1, count + 1, pages_per_file):
        stop = min(start + pages_per_file - 1, count)
        chunks.append(str(start) if start == stop else f"{start}-{stop}")
    return split(
        input,
        output_dir,
        ", ".join(chunks),
        overwrite=overwrite,
        progress=progress,
        cancelled=cancelled,
    )


def rotate(
    input: Path,
    output: Path,
    page_rotations: Mapping[int, int],
    *,
    overwrite: bool = False,
) -> Path:
    """Set the absolute rotation of selected pages.

    ``page_rotations`` maps 1-based page numbers to 90, 180, or 270 degrees.
    """
    source = check_input_file(Path(input))
    output = Path(output)
    ensure_distinct(source, output)

    rotations = {int(page): int(angle) for page, angle in page_rotations.items()}
    for angle in rotations.values():
        if angle not in _ALLOWED_ROTATIONS:
            raise InvalidRotationError(f"Rotation must be 90, 180, or 270 degrees, got {angle}.")

    with open_pdf(source) as pdf:
        for page_number in rotations:
            _check_page_number(page_number, len(pdf.pages))
        for page_number, angle in rotations.items():
            pdf.pages[page_number - 1].obj.Rotate = angle
        _write_pdf(pdf, output, overwrite=overwrite)
    return output


def delete_pages(
    input: Path, output: Path, pages: Iterable[int], *, overwrite: bool = False
) -> Path:
    """Delete the given 1-based page numbers from ``input``."""
    source = check_input_file(Path(input))
    output = Path(output)
    ensure_distinct(source, output)

    with open_pdf(source) as pdf:
        count = len(pdf.pages)
        selected = sorted({int(page) for page in pages})
        for page_number in selected:
            _check_page_number(page_number, count)
        if len(selected) == count:
            raise PageSelectionError("Cannot delete every page: a PDF needs at least one page.")
        for page_number in reversed(selected):
            del pdf.pages[page_number - 1]
        _write_pdf(pdf, output, overwrite=overwrite)
    return output


def reorder_pages(
    input: Path, output: Path, order: Sequence[int], *, overwrite: bool = False
) -> Path:
    """Rewrite ``input`` with its pages in ``order`` (1-based, each page once)."""
    source = check_input_file(Path(input))
    output = Path(output)
    ensure_distinct(source, output)

    sequence = [int(page) for page in order]
    with open_pdf(source) as pdf:
        count = len(pdf.pages)
        for page_number in sequence:
            _check_page_number(page_number, count)
        if sorted(sequence) != list(range(1, count + 1)):
            raise PageSelectionError(f"New order must list each of the {count} pages exactly once.")
        reordered = pikepdf.new()
        reordered.pages.extend([pdf.pages[page_number - 1] for page_number in sequence])
        _write_pdf(reordered, output, overwrite=overwrite)
    return output


def open_pdf(path: Path) -> pikepdf.Pdf:
    """Open ``path``, translating pikepdf failures into typed errors."""
    path = check_input_file(Path(path))
    try:
        return pikepdf.open(path)
    except pikepdf.PasswordError as exc:
        raise EncryptedPdfError(
            f"{path.name} is password-protected. LeafKit cannot open encrypted PDFs yet."
        ) from exc
    except pikepdf.PdfError as exc:
        raise CorruptPdfError(
            f"{path.name} is not a readable PDF. It may be damaged or not a PDF at all."
        ) from exc


def _write_pdf(pdf: pikepdf.Pdf, output: Path, *, overwrite: bool) -> None:
    atomic_write(output, lambda temp_path: pdf.save(temp_path), overwrite=overwrite)


def _check_page_number(page_number: int, count: int) -> None:
    if page_number < 1 or page_number > count:
        raise PageOutOfBoundsError(
            f"Page {page_number} is out of range: the document has {count} pages."
        )


def _ensure_unique_targets(targets: Sequence[tuple[object, Path]]) -> None:
    paths = [target for _, target in targets]
    if len(set(paths)) != len(paths):
        raise PageSelectionError(
            "The page ranges produce duplicate output names; use distinct ranges."
        )


def _ensure_targets_available(targets: Sequence[tuple[object, Path]], overwrite: bool) -> None:
    if overwrite:
        return
    existing = [str(target) for _, target in targets if target.exists()]
    if existing:
        raise OutputExistsError("Some split outputs already exist: " + ", ".join(existing))


def _temporary_sibling(target: Path) -> Path:
    fd, name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=target.parent)
    os.close(fd)
    return Path(name)
