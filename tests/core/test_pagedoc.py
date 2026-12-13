"""Tests for the in-memory page plan used by the editor."""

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
from leafkit.core.pagedoc import PageEntry, PagePlan


def _layout(path: Path) -> list[tuple[float, int]]:
    with pikepdf.open(path) as pdf:
        return [(float(page.MediaBox[2]), int(page.get("/Rotate", 0))) for page in pdf.pages]


def test_from_pdf_lays_pages_out_in_original_order(multipage_pdf: Path) -> None:
    plan = PagePlan.from_pdf(multipage_pdf)

    assert plan.page_count == 5
    assert plan.entries == tuple(PageEntry(page) for page in range(5))
    assert plan.is_identity


def test_from_pdf_resolves_missing_file(tmp_path: Path) -> None:
    with pytest.raises(InputFileError):
        PagePlan.from_pdf(tmp_path / "missing.pdf")


def test_from_pdf_reports_encrypted(encrypted_pdf: Path) -> None:
    with pytest.raises(EncryptedPdfError):
        PagePlan.from_pdf(encrypted_pdf)


def test_from_pdf_reports_corrupt(corrupt_pdf: Path) -> None:
    with pytest.raises(CorruptPdfError):
        PagePlan.from_pdf(corrupt_pdf)


# -- rotation --------------------------------------------------------------


def test_rotated_adds_to_each_selected_row(mixed_size_pdf: Path) -> None:
    plan = PagePlan.from_pdf(mixed_size_pdf)

    rotated = plan.rotated([0, 2], 90)

    assert [entry.rotation for entry in rotated.entries] == [90, 0, 90]
    assert [entry.rotation for entry in plan.entries] == [0, 0, 0]


def test_rotated_wraps_both_directions(multipage_pdf: Path) -> None:
    plan = PagePlan.from_pdf(multipage_pdf)

    assert plan.rotated([0], -90).entries[0].rotation == 270
    assert plan.rotated([0], 180).rotated([0], 180).entries[0].rotation == 0
    assert plan.rotated([0], 270).rotated([0], 90).entries[0].rotation == 0


def test_rotated_ignores_duplicate_rows(multipage_pdf: Path) -> None:
    plan = PagePlan.from_pdf(multipage_pdf)

    assert plan.rotated([1, 1, 1], 90).entries[1].rotation == 90


def test_rotated_rejects_angle_that_is_not_a_quarter_turn(multipage_pdf: Path) -> None:
    plan = PagePlan.from_pdf(multipage_pdf)

    with pytest.raises(InvalidRotationError):
        plan.rotated([0], 45)


def test_rotated_rejects_out_of_bounds_row(multipage_pdf: Path) -> None:
    plan = PagePlan.from_pdf(multipage_pdf)

    with pytest.raises(PageOutOfBoundsError):
        plan.rotated([5], 90)


def test_rotated_by_full_turn_is_a_no_op(multipage_pdf: Path) -> None:
    plan = PagePlan.from_pdf(multipage_pdf)

    assert plan.rotated([0], 360) is plan


# -- deletion --------------------------------------------------------------


def test_without_removes_rows(multipage_pdf: Path) -> None:
    plan = PagePlan.from_pdf(multipage_pdf)

    trimmed = plan.without([1, 3])

    assert [entry.page for entry in trimmed.entries] == [0, 2, 4]


def test_without_refuses_to_remove_every_page(multipage_pdf: Path) -> None:
    plan = PagePlan.from_pdf(multipage_pdf)

    with pytest.raises(PageSelectionError):
        plan.without(range(5))


def test_without_rejects_out_of_bounds_row(multipage_pdf: Path) -> None:
    plan = PagePlan.from_pdf(multipage_pdf)

    with pytest.raises(PageOutOfBoundsError):
        plan.without([5])


def test_without_duplicates_removes_once(multipage_pdf: Path) -> None:
    plan = PagePlan.from_pdf(multipage_pdf)

    assert plan.without([2, 2]).page_count == 4


# -- reordering ------------------------------------------------------------


def test_moved_page_to_front(mixed_size_pdf: Path) -> None:
    plan = PagePlan.from_pdf(mixed_size_pdf)

    moved = plan.moved([2], 0)

    assert [entry.page for entry in moved.entries] == [2, 0, 1]


def test_moved_page_to_end(mixed_size_pdf: Path) -> None:
    plan = PagePlan.from_pdf(mixed_size_pdf)

    moved = plan.moved([0], 3)

    assert [entry.page for entry in moved.entries] == [1, 2, 0]


def test_moved_several_pages_keeps_their_order(multipage_pdf: Path) -> None:
    plan = PagePlan.from_pdf(multipage_pdf)

    moved = plan.moved([3, 1], 0)

    assert [entry.page for entry in moved.entries] == [1, 3, 0, 2, 4]


def test_moved_to_its_own_position_is_a_no_op(multipage_pdf: Path) -> None:
    plan = PagePlan.from_pdf(multipage_pdf)

    assert plan.moved([1], 1) is plan
    assert plan.moved([1, 2], 1) is plan


def test_moved_rejects_out_of_bounds_target(multipage_pdf: Path) -> None:
    plan = PagePlan.from_pdf(multipage_pdf)

    with pytest.raises(PageOutOfBoundsError):
        plan.moved([0], 6)
    with pytest.raises(PageOutOfBoundsError):
        plan.moved([0], -1)


def test_rotation_travels_with_the_page_when_moved(multipage_pdf: Path) -> None:
    plan = PagePlan.from_pdf(multipage_pdf).rotated([0], 90)

    moved = plan.moved([0], 5)

    assert moved.entries[-1] == PageEntry(page=0, rotation=90)


# -- saving ----------------------------------------------------------------


def test_save_writes_planned_order_and_rotation(
    mixed_size_pdf: Path,
    tmp_path: Path,
    digest: Callable[[Path], str],
) -> None:
    before = digest(mixed_size_pdf)
    plan = PagePlan.from_pdf(mixed_size_pdf).rotated([1], 270).moved([2], 0)

    output = plan.save(tmp_path / "edited.pdf")

    assert _layout(output) == [(400.0, 0), (612.0, 0), (792.0, 270)]
    assert digest(mixed_size_pdf) == before


def test_save_adds_rotation_to_the_pages_own_angle(tmp_path: Path) -> None:
    source = tmp_path / "pre-rotated.pdf"
    pdf = pikepdf.new()
    pdf.add_blank_page(page_size=(612, 792))
    pdf.add_blank_page(page_size=(612, 792))
    pdf.pages[0].obj.Rotate = 90
    pdf.save(source)
    plan = PagePlan.from_pdf(source)

    output = plan.rotated([0], 90).save(tmp_path / "out.pdf")

    assert [rotation for _, rotation in _layout(output)] == [180, 0]


def test_save_can_cancel_rotation(multipage_pdf: Path, tmp_path: Path) -> None:
    plan = PagePlan.from_pdf(multipage_pdf).rotated([0], 90)

    output = plan.rotated([0], 270).save(tmp_path / "out.pdf")

    assert _layout(output)[0][1] == 0


def test_save_identity_plan_copies_every_page(mixed_size_pdf: Path, tmp_path: Path) -> None:
    plan = PagePlan.from_pdf(mixed_size_pdf)

    output = plan.save(tmp_path / "copy.pdf")

    assert engine.page_count(output) == 3
    assert _layout(output) == _layout(mixed_size_pdf)


def test_save_refuses_existing_output(multipage_pdf: Path, tmp_path: Path) -> None:
    plan = PagePlan.from_pdf(multipage_pdf)
    output = tmp_path / "exists.pdf"
    output.write_bytes(b"keep")

    with pytest.raises(OutputExistsError):
        plan.save(output)

    assert output.read_bytes() == b"keep"


def test_save_can_overwrite(multipage_pdf: Path, tmp_path: Path) -> None:
    plan = PagePlan.from_pdf(multipage_pdf)
    output = tmp_path / "exists.pdf"
    output.write_bytes(b"old")

    plan.save(output, overwrite=True)

    assert engine.page_count(output) == 5


def test_save_refuses_to_write_over_the_source(multipage_pdf: Path) -> None:
    plan = PagePlan.from_pdf(multipage_pdf)

    with pytest.raises(SameFileError):
        plan.save(multipage_pdf)


def test_save_refuses_empty_plan(multipage_pdf: Path, tmp_path: Path) -> None:
    plan = PagePlan(source=multipage_pdf, entries=())

    with pytest.raises(PageSelectionError):
        plan.save(tmp_path / "empty.pdf")

    assert not (tmp_path / "empty.pdf").exists()


def test_failed_save_leaves_no_output(
    multipage_pdf: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken_save(self: pikepdf.Pdf, path: Path, *args: object, **kwargs: object) -> None:
        Path(path).write_bytes(b"%PDF-1.7\npartial")
        raise OSError("simulated disk full")

    monkeypatch.setattr(pikepdf.Pdf, "save", broken_save)
    plan = PagePlan.from_pdf(multipage_pdf).rotated([0], 90)
    output = tmp_path / "out.pdf"

    with pytest.raises(OSError):
        plan.save(output)

    assert not output.exists()
    assert list(tmp_path.iterdir()) == []
