"""Tests for progress reporting and cancellation in long-running core jobs."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

from leafkit.core import engine
from leafkit.core.compress import CompressionPreset, compress
from leafkit.core.errors import OperationCancelled


def _collect() -> tuple[list[tuple[int, int]], Callable[[int, int], None]]:
    updates: list[tuple[int, int]] = []

    def progress(done: int, total: int) -> None:
        updates.append((done, total))

    return updates, progress


def _assert_monotonic(updates: list[tuple[int, int]]) -> None:
    assert updates
    assert updates[0][0] == 0
    assert updates[-1][0] == updates[-1][1]
    assert all(total == updates[0][1] for _, total in updates)
    assert [done for done, _ in updates] == sorted(done for done, _ in updates)


# -- merge ------------------------------------------------------------------


def test_merge_reports_progress(multipage_pdf: Path, one_page_pdf: Path, tmp_path: Path) -> None:
    updates, progress = _collect()

    output = engine.merge([multipage_pdf, one_page_pdf], tmp_path / "merged.pdf", progress=progress)

    _assert_monotonic(updates)
    assert updates[-1] == (2, 2)
    assert engine.page_count(output) == 6


def test_merge_cancels_without_writing(multipage_pdf: Path, tmp_path: Path) -> None:
    output = tmp_path / "merged.pdf"

    with pytest.raises(OperationCancelled):
        engine.merge([multipage_pdf], output, cancelled=lambda: True)

    assert not output.exists()


# -- split ------------------------------------------------------------------


def test_split_reports_progress_per_part(multipage_pdf: Path, tmp_path: Path) -> None:
    updates, progress = _collect()

    results = engine.split(multipage_pdf, tmp_path / "parts", "1-2, 3, 4-5", progress=progress)

    _assert_monotonic(updates)
    assert updates[-1] == (3, 3)
    assert len(results) == 3


def test_cancelled_split_leaves_no_files_or_temps(multipage_pdf: Path, tmp_path: Path) -> None:
    output_dir = tmp_path / "parts"
    stop = {"now": False}

    def progress(done: int, total: int) -> None:
        if done > 0:
            stop["now"] = True

    with pytest.raises(OperationCancelled):
        engine.split(
            multipage_pdf,
            output_dir,
            "1-2, 3-4, 5",
            progress=progress,
            cancelled=lambda: stop["now"],
        )

    assert list(output_dir.iterdir()) == []


def test_cancelled_split_does_not_touch_existing_outputs(
    multipage_pdf: Path, tmp_path: Path
) -> None:
    output_dir = tmp_path / "parts"
    output_dir.mkdir()
    existing = output_dir / "multipage_p1-2.pdf"
    existing.write_bytes(b"old contents")
    stop = {"now": False}

    def progress(done: int, total: int) -> None:
        if done > 0:
            stop["now"] = True

    with pytest.raises(OperationCancelled):
        engine.split(
            multipage_pdf,
            output_dir,
            "1-2, 3-4",
            overwrite=True,
            progress=progress,
            cancelled=lambda: stop["now"],
        )

    assert existing.read_bytes() == b"old contents"
    assert list(output_dir.iterdir()) == [existing]


# -- compress ---------------------------------------------------------------


def test_compress_reports_progress_including_the_write(
    image_heavy_pdf: Path, tmp_path: Path
) -> None:
    updates, progress = _collect()

    result = compress(
        image_heavy_pdf,
        tmp_path / "small.pdf",
        CompressionPreset.BALANCED,
        progress=progress,
    )

    _assert_monotonic(updates)
    assert updates[-1] == (2, 2)  # one page plus the write step
    assert result.new_size < result.original_size


def test_compress_cancels_without_writing(multipage_pdf: Path, tmp_path: Path) -> None:
    output = tmp_path / "compressed.pdf"

    with pytest.raises(OperationCancelled):
        compress(multipage_pdf, output, cancelled=lambda: True)

    assert not output.exists()


def test_compress_can_cancel_while_scanning_pages(multipage_pdf: Path, tmp_path: Path) -> None:
    output = tmp_path / "compressed.pdf"
    stop = {"now": False}

    def progress(done: int, total: int) -> None:
        if done > 0:
            stop["now"] = True

    with pytest.raises(OperationCancelled):
        compress(multipage_pdf, output, progress=progress, cancelled=lambda: stop["now"])

    assert not output.exists()
