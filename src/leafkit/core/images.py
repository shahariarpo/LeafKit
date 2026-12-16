"""Batch conversion of images into PDFs.

``img2pdf`` embeds already-compressed images (JPEG, JPEG2000, some PNG/TIFF)
without re-encoding them, so conversion is fast and pixel-lossless. Images that
need a transformation -- alpha channels, mirrored EXIF orientations -- are
re-encoded through Pillow instead, one at a time.

The core stays UI-free (AGENT.md section 3): progress and cancellation use the
callbacks from :mod:`leafkit.core.progress`. Each image is staged as a
single-page PDF before being merged, so a 500-image batch never holds every
source image in memory. Outputs are written atomically and the originals are
never touched.
"""

from __future__ import annotations

import io
import math
import os
import re
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

import img2pdf
import pikepdf
from PIL import Image, ImageOps

from leafkit.core.errors import (
    ImageInputError,
    ImageOptionError,
    OutputExistsError,
)
from leafkit.core.fileio import (
    atomic_write,
    ensure_distinct,
    ensure_output_available,
    fsync_directory,
    fsync_file,
)
from leafkit.core.progress import (
    CancelCheck,
    ProgressCallback,
    check_cancelled,
    report,
)

SUPPORTED_SUFFIXES = frozenset({".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"})

_A4_POINTS = (img2pdf.mm_to_pt(210), img2pdf.mm_to_pt(297))
_LETTER_POINTS = (img2pdf.in_to_pt(8.5), img2pdf.in_to_pt(11))

_FIT_MODES = {
    "fit": img2pdf.FitMode.into,
    "fill": img2pdf.FitMode.fill,
    "stretch": img2pdf.FitMode.exact,
}


class PageSize(StrEnum):
    """Page sizing strategy for the generated PDF."""

    FIT = "fit"
    A4 = "a4"
    LETTER = "letter"


class PageOrientation(StrEnum):
    """Orientation for fixed-size pages."""

    AUTO = "auto"
    PORTRAIT = "portrait"
    LANDSCAPE = "landscape"


class FitMode(StrEnum):
    """How an image is placed on a fixed-size page."""

    FIT = "fit"
    FILL = "fill"
    STRETCH = "stretch"


@dataclass(frozen=True)
class ImageOptions:
    """Options for one batch of images.

    ``output_dir`` is only used in one-PDF-per-image mode; in combined mode the
    caller supplies a single ``output`` file instead.
    """

    page_size: PageSize = PageSize.FIT
    orientation: PageOrientation = PageOrientation.AUTO
    margin_mm: float = 0.0
    fit_mode: FitMode = FitMode.FIT
    one_pdf_per_image: bool = False
    output_dir: Path | None = None


@dataclass(frozen=True)
class ImageFailure:
    """One input that was skipped, with the reason in plain language."""

    path: Path
    reason: str


@dataclass(frozen=True)
class ImageConversionResult:
    """What a batch produced, including the files that were skipped."""

    outputs: list[Path]
    failed: list[ImageFailure]
    converted: int
    total: int

    @property
    def skipped(self) -> int:
        return len(self.failed)


@dataclass(frozen=True)
class _PreparedImage:
    """Image bytes ready for img2pdf, plus the rotation it should apply."""

    data: bytes
    rotation: img2pdf.Rotation


def natural_sort_key(path: Path | str) -> tuple[tuple[int, object], ...]:
    """Sort key that orders digit runs numerically (`img2` before `img10`)."""
    name = Path(path).name.casefold()
    return tuple(
        (1, int(part)) if part.isdigit() else (0, part) for part in re.split(r"(\d+)", name) if part
    )


def sorted_images(paths: Sequence[Path]) -> list[Path]:
    """Return ``paths`` in natural filename order without changing the input."""
    return sorted((Path(path) for path in paths), key=natural_sort_key)


def images_to_pdf(
    inputs: Sequence[Path],
    output: Path | None = None,
    options: ImageOptions | None = None,
    *,
    overwrite: bool = False,
    progress: ProgressCallback | None = None,
    cancelled: CancelCheck | None = None,
) -> ImageConversionResult:
    """Convert ``inputs`` in order into one PDF, or one PDF per image.

    Unreadable images are skipped and returned in ``failed``; the batch only
    fails when no image could be converted. Progress counts input images, so
    the total stays stable even when some are skipped.
    """
    settings = _validate_options(options or ImageOptions())
    paths = [Path(path) for path in inputs]
    if not paths:
        raise ImageInputError("Nothing to convert: add at least one image.")

    if settings.one_pdf_per_image:
        assert settings.output_dir is not None  # validated above
        output_dir = Path(settings.output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)
        targets = [output_dir / f"{path.stem}.pdf" for path in paths]
        _ensure_unique_targets(targets)
        _ensure_targets_available(targets, overwrite)
        staging_dir = output_dir
        final_output: Path | None = None
    else:
        if output is None:
            raise ImageInputError("Choose where to save the combined PDF.")
        final_output = Path(output)
        for path in paths:
            ensure_distinct(path, final_output)
        ensure_output_available(final_output, overwrite=overwrite)
        final_output.parent.mkdir(parents=True, exist_ok=True)
        staging_dir = final_output.parent
        targets = []

    merged: pikepdf.Pdf | None = None if settings.one_pdf_per_image else pikepdf.new()
    staged: list[tuple[Path, Path]] = []
    placed: list[Path] = []
    failed: list[ImageFailure] = []
    converted = 0
    report(progress, 0, len(paths))

    try:
        for index, path in enumerate(paths, start=1):
            check_cancelled(cancelled)
            try:
                prepared = _prepare_image(path)
            except Exception as exc:  # a bad image must not abort the batch
                failed.append(ImageFailure(path, _failure_reason(exc)))
                report(progress, index, len(paths))
                continue

            temp = _temporary_pdf(staging_dir)
            try:
                with temp.open("wb") as stream:
                    img2pdf.convert(
                        prepared.data,
                        outputstream=stream,
                        layout_fun=_layout_fun(prepared, settings),
                        rotation=prepared.rotation,
                    )
                fsync_file(temp)
                if merged is not None:
                    with pikepdf.open(temp) as page_pdf:
                        merged.pages.extend(page_pdf.pages)
            except Exception as exc:
                temp.unlink(missing_ok=True)
                failed.append(ImageFailure(path, _failure_reason(exc)))
                report(progress, index, len(paths))
                continue

            if settings.one_pdf_per_image:
                staged.append((temp, targets[index - 1]))
            else:
                temp.unlink(missing_ok=True)
            converted += 1
            report(progress, index, len(paths))

        check_cancelled(cancelled)
        if converted == 0:
            reasons = "; ".join(f"{item.path.name}: {item.reason}" for item in failed)
            raise ImageInputError(f"No images could be converted. {reasons}".rstrip())

        if settings.one_pdf_per_image:
            _ensure_targets_available(targets, overwrite)
            for temp, target in staged:
                os.replace(temp, target)
                placed.append(target)
            staged.clear()
            fsync_directory(output_dir)
            outputs = placed
        else:
            assert merged is not None and final_output is not None
            atomic_write(final_output, lambda tmp: merged.save(tmp), overwrite=overwrite)
            outputs = [final_output]
    except BaseException:
        for temp, _ in staged:
            temp.unlink(missing_ok=True)
        for target in placed:
            target.unlink(missing_ok=True)
        raise
    finally:
        if merged is not None:
            merged.close()

    return ImageConversionResult(outputs, failed, converted, len(paths))


def _validate_options(options: ImageOptions) -> ImageOptions:
    try:
        page_size = PageSize(options.page_size)
        orientation = PageOrientation(options.orientation)
        fit_mode = FitMode(options.fit_mode)
    except ValueError as exc:
        raise ImageOptionError(f"Invalid image option: {exc}") from exc
    if not math.isfinite(options.margin_mm) or options.margin_mm < 0:
        raise ImageOptionError("The margin must be a non-negative number.")
    if options.one_pdf_per_image and options.output_dir is None:
        raise ImageOptionError("Choose an output folder for one PDF per image.")
    return ImageOptions(
        page_size=page_size,
        orientation=orientation,
        margin_mm=options.margin_mm,
        fit_mode=fit_mode,
        one_pdf_per_image=options.one_pdf_per_image,
        output_dir=options.output_dir,
    )


def _prepare_image(path: Path) -> _PreparedImage:
    """Open one image, applying only the transformations img2pdf cannot do."""
    with Image.open(path) as image:
        exif = image.getexif()
        raw_orientation = exif.get(274) if exif is not None else None
        orientation = 1 if raw_orientation is None else int(raw_orientation)
        has_alpha = image.mode in {"RGBA", "LA", "PA"} or "transparency" in image.info
        mirrored = orientation in {2, 4, 5, 7}

        if mirrored or has_alpha:
            fixed = ImageOps.exif_transpose(image) if mirrored else image.copy()
            if has_alpha:
                background = Image.new("RGB", fixed.size, "white")
                rgba = fixed.convert("RGBA")
                background.paste(rgba, mask=rgba.getchannel("A"))
                fixed = background
            else:
                fixed = fixed.convert("RGB")
            buffer = io.BytesIO()
            fixed.save(buffer, format="PNG")
            return _PreparedImage(buffer.getvalue(), img2pdf.Rotation.none)

    # JPEG (and other directly embeddable formats) keeps its original bytes.
    rotation = img2pdf.Rotation.ifvalid if orientation == 0 else img2pdf.Rotation.auto
    return _PreparedImage(path.read_bytes(), rotation)


def _layout_fun(prepared: _PreparedImage, options: ImageOptions):
    """Build img2pdf's layout callback for one image."""
    margin = img2pdf.mm_to_pt(options.margin_mm)
    if options.page_size is PageSize.FIT:
        return img2pdf.get_layout_fun(border=(margin, margin))

    width, height = _A4_POINTS if options.page_size is PageSize.A4 else _LETTER_POINTS
    if options.orientation is PageOrientation.LANDSCAPE:
        width, height = height, width
    return img2pdf.get_layout_fun(
        pagesize=(width, height),
        border=(margin, margin),
        fit=_FIT_MODES[options.fit_mode.value],
        auto_orient=options.orientation is PageOrientation.AUTO,
    )


def _ensure_unique_targets(targets: Sequence[Path]) -> None:
    duplicates = sorted({path.name for path in targets if targets.count(path) > 1})
    if duplicates:
        raise ImageOptionError(
            "These images would write the same output file: " + ", ".join(duplicates)
        )


def _ensure_targets_available(targets: Sequence[Path], overwrite: bool) -> None:
    if overwrite:
        return
    try:
        for target in targets:
            ensure_output_available(target)
    except OutputExistsError as exc:
        raise OutputExistsError(
            "Some outputs already exist: "
            + ", ".join(str(target) for target in targets if target.exists())
        ) from exc


def _temporary_pdf(directory: Path) -> Path:
    fd, name = tempfile.mkstemp(prefix=".leafkit-img-", suffix=".pdf", dir=directory)
    os.close(fd)
    return Path(name)


def _failure_reason(error: Exception) -> str:
    return (str(error).strip() or type(error).__name__)[:200]
