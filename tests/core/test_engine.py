"""Tests for the merge, split, rotate, delete, and reorder operations."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pikepdf
import pytest

from leafkit.core import engine
from leafkit.core.errors import (
    CorruptPdfError,
    EncryptedPdfError,
    InputFileError,
    InvalidRotationError,
    OutputExistsError,
    PageOutOfBoundsError,
    PageSelectionError,
    SameFileError,
)


def _page_widths(path: Path) -> list[float]:
    with pikepdf.open(path) as pdf:
        return [float(page.MediaBox[2]) for page in pdf.pages]


def _rotations(path: Path) -> list[int]:
    with pikepdf.open(path) as pdf:
        return [int(page.get("/Rotate", 0)) for page in pdf.pages]


# --- merge -----------------------------------------------------------------


def test_merge_appends_inputs_in_order(
    one_page_pdf: Path, mixed_size_pdf: Path, tmp_path: Path
) -> None:
    output = engine.merge([one_page_pdf, mixed_size_pdf], tmp_path / "merged.pdf")

    assert _page_widths(output) == [612.0, 612.0, 792.0, 400.0]


def test_merge_leaves_inputs_untouched(
    multipage_pdf: Path, tmp_path: Path, digest: Callable[[Path], str]
) -> None:
    before = digest(multipage_pdf)

    engine.merge([multipage_pdf, multipage_pdf], tmp_path / "merged.pdf")

    assert digest(multipage_pdf) == before


def test_merge_needs_at_least_one_input(tmp_path: Path) -> None:
    with pytest.raises(PageSelectionError):
        engine.merge([], tmp_path / "merged.pdf")


def test_merge_refuses_existing_output(multipage_pdf: Path, tmp_path: Path) -> None:
    output = tmp_path / "merged.pdf"
    output.write_bytes(b"keep")

    with pytest.raises(OutputExistsError):
        engine.merge([multipage_pdf], output)

    assert output.read_bytes() == b"keep"


def test_merge_can_overwrite(multipage_pdf: Path, tmp_path: Path) -> None:
    output = tmp_path / "merged.pdf"
    output.write_bytes(b"old")

    engine.merge([multipage_pdf], output, overwrite=True)

    assert engine.page_count(output) == 5


def test_merge_refuses_to_write_over_input(multipage_pdf: Path) -> None:
    with pytest.raises(SameFileError):
        engine.merge([multipage_pdf], multipage_pdf)


def test_merge_missing_input(tmp_path: Path) -> None:
    with pytest.raises(InputFileError):
        engine.merge([tmp_path / "missing.pdf"], tmp_path / "out.pdf")


def test_merge_reports_encrypted_input(
    multipage_pdf: Path, encrypted_pdf: Path, tmp_path: Path
) -> None:
    output = tmp_path / "out.pdf"

    with pytest.raises(EncryptedPdfError):
        engine.merge([multipage_pdf, encrypted_pdf], output)

    assert not output.exists()


def test_merge_reports_corrupt_input(corrupt_pdf: Path, tmp_path: Path) -> None:
    with pytest.raises(CorruptPdfError):
        engine.merge([corrupt_pdf], tmp_path / "out.pdf")


# --- split -----------------------------------------------------------------


def test_split_ranges_writes_one_file_per_range(
    multipage_pdf: Path, tmp_path: Path, digest: Callable[[Path], str]
) -> None:
    before = digest(multipage_pdf)
    output_dir = tmp_path / "parts"

    results = engine.split(multipage_pdf, output_dir, "1-2, 4, 5-end")

    assert [path.name for path in results] == [
        "multipage_p1-2.pdf",
        "multipage_p4.pdf",
        "multipage_p5.pdf",
    ]
    assert [engine.page_count(path) for path in results] == [2, 1, 1]
    assert digest(multipage_pdf) == before


def test_split_invalid_range_writes_nothing(multipage_pdf: Path, tmp_path: Path) -> None:
    output_dir = tmp_path / "parts"

    with pytest.raises(PageOutOfBoundsError):
        engine.split(multipage_pdf, output_dir, "1-2, 9")

    assert list(output_dir.iterdir()) == []


def test_split_refuses_existing_outputs(multipage_pdf: Path, tmp_path: Path) -> None:
    output_dir = tmp_path / "parts"
    engine.split(multipage_pdf, output_dir, "1")

    with pytest.raises(OutputExistsError):
        engine.split(multipage_pdf, output_dir, "1")


def test_split_rejects_duplicate_ranges(multipage_pdf: Path, tmp_path: Path) -> None:
    with pytest.raises(PageSelectionError):
        engine.split(multipage_pdf, tmp_path / "parts", "1, 1")


def test_split_every_page(multipage_pdf: Path, tmp_path: Path) -> None:
    results = engine.split_every_page(multipage_pdf, tmp_path / "parts")

    assert len(results) == 5
    assert all(engine.page_count(path) == 1 for path in results)
    assert results[-1].name == "multipage_p5.pdf"


def test_split_every_n_pages(multipage_pdf: Path, tmp_path: Path) -> None:
    results = engine.split_every_n_pages(multipage_pdf, tmp_path / "parts", 2)

    assert [engine.page_count(path) for path in results] == [2, 2, 1]
    assert [path.name for path in results] == [
        "multipage_p1-2.pdf",
        "multipage_p3-4.pdf",
        "multipage_p5.pdf",
    ]


def test_split_every_n_pages_rejects_zero(multipage_pdf: Path, tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        engine.split_every_n_pages(multipage_pdf, tmp_path / "parts", 0)


def test_split_reports_encrypted(encrypted_pdf: Path, tmp_path: Path) -> None:
    with pytest.raises(EncryptedPdfError):
        engine.split(encrypted_pdf, tmp_path / "parts", "1")


# --- rotate ----------------------------------------------------------------


def test_rotate_sets_selected_pages(
    mixed_size_pdf: Path, tmp_path: Path, digest: Callable[[Path], str]
) -> None:
    before = digest(mixed_size_pdf)

    output = engine.rotate(mixed_size_pdf, tmp_path / "rotated.pdf", {1: 90, 3: 270})

    assert _rotations(output) == [90, 0, 270]
    assert digest(mixed_size_pdf) == before


def test_rotate_rejects_unsupported_angle(multipage_pdf: Path, tmp_path: Path) -> None:
    with pytest.raises(InvalidRotationError):
        engine.rotate(multipage_pdf, tmp_path / "rotated.pdf", {1: 45})


def test_rotate_rejects_out_of_bounds_page(multipage_pdf: Path, tmp_path: Path) -> None:
    with pytest.raises(PageOutOfBoundsError):
        engine.rotate(multipage_pdf, tmp_path / "rotated.pdf", {9: 90})


def test_rotate_writes_nothing_on_failure(multipage_pdf: Path, tmp_path: Path) -> None:
    output = tmp_path / "rotated.pdf"

    with pytest.raises(PageOutOfBoundsError):
        engine.rotate(multipage_pdf, output, {9: 90})

    assert not output.exists()


# --- delete ----------------------------------------------------------------


def test_delete_pages(multipage_pdf: Path, tmp_path: Path, digest: Callable[[Path], str]) -> None:
    before = digest(multipage_pdf)

    output = engine.delete_pages(multipage_pdf, tmp_path / "deleted.pdf", [2, 4])

    assert engine.page_count(output) == 3
    assert digest(multipage_pdf) == before


def test_delete_ignores_duplicate_page_numbers(multipage_pdf: Path, tmp_path: Path) -> None:
    output = engine.delete_pages(multipage_pdf, tmp_path / "deleted.pdf", [2, 2])

    assert engine.page_count(output) == 4


def test_delete_refuses_to_remove_every_page(multipage_pdf: Path, tmp_path: Path) -> None:
    with pytest.raises(PageSelectionError):
        engine.delete_pages(multipage_pdf, tmp_path / "deleted.pdf", range(1, 6))


def test_delete_rejects_out_of_bounds_page(multipage_pdf: Path, tmp_path: Path) -> None:
    with pytest.raises(PageOutOfBoundsError):
        engine.delete_pages(multipage_pdf, tmp_path / "deleted.pdf", [6])


# --- reorder ---------------------------------------------------------------


def test_reorder_pages(mixed_size_pdf: Path, tmp_path: Path, digest: Callable[[Path], str]) -> None:
    before = digest(mixed_size_pdf)

    output = engine.reorder_pages(mixed_size_pdf, tmp_path / "reordered.pdf", [3, 1, 2])

    assert _page_widths(output) == [400.0, 612.0, 792.0]
    assert digest(mixed_size_pdf) == before


def test_reorder_requires_every_page_once(mixed_size_pdf: Path, tmp_path: Path) -> None:
    with pytest.raises(PageSelectionError):
        engine.reorder_pages(mixed_size_pdf, tmp_path / "reordered.pdf", [1, 2])
    with pytest.raises(PageSelectionError):
        engine.reorder_pages(mixed_size_pdf, tmp_path / "reordered.pdf", [1, 1, 2])


def test_reorder_rejects_out_of_bounds_page(mixed_size_pdf: Path, tmp_path: Path) -> None:
    with pytest.raises(PageOutOfBoundsError):
        engine.reorder_pages(mixed_size_pdf, tmp_path / "reordered.pdf", [1, 2, 4])


# --- page_count and failure safety -----------------------------------------


def test_page_count(multipage_pdf: Path) -> None:
    assert engine.page_count(multipage_pdf) == 5


def test_page_count_reports_encrypted(encrypted_pdf: Path) -> None:
    with pytest.raises(EncryptedPdfError):
        engine.page_count(encrypted_pdf)


def test_page_count_reports_corrupt(corrupt_pdf: Path) -> None:
    with pytest.raises(CorruptPdfError):
        engine.page_count(corrupt_pdf)


def test_failed_save_leaves_no_output(
    multipage_pdf: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken_save(self: pikepdf.Pdf, path: Path, *args: object, **kwargs: object) -> None:
        Path(path).write_bytes(b"%PDF-1.7\npartial")
        raise OSError("simulated disk full")

    monkeypatch.setattr(pikepdf.Pdf, "save", broken_save)
    output = tmp_path / "out.pdf"

    with pytest.raises(OSError):
        engine.merge([multipage_pdf], output)

    assert not output.exists()
    assert list(tmp_path.iterdir()) == []
