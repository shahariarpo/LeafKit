"""Stress tests: odd names, read-only folders, full disks, deleted inputs."""

from __future__ import annotations

import errno
import os
import sys
from pathlib import Path

import pikepdf
import pytest

from leafkit.core.compress import CompressionPreset, compress
from leafkit.core.engine import merge, page_count, split
from leafkit.core.errors import InputFileError
from leafkit.core.fileio import atomic_write
from leafkit.core.pagedoc import PagePlan


def _make_pdf(path: Path, pages: int = 3) -> Path:
    with pikepdf.new() as pdf:
        for _ in range(pages):
            pdf.add_blank_page(page_size=(612, 792))
        pdf.save(path)
    return path


def test_filenames_with_spaces_unicode_and_symbols(tmp_path: Path) -> None:
    name = "Résumé — 2026 (final) ✓"
    source = _make_pdf(tmp_path / f"{name}.pdf")

    merged = merge([source, source], tmp_path / "out folder" / f"{name} merged.pdf")
    assert page_count(merged) == 6

    parts = split(merged, tmp_path / "分割 folder", "1-2, 4")
    assert [page_count(part) for part in parts] == [2, 1]

    result = compress(merged, tmp_path / f"{name} compressed.pdf", CompressionPreset.LIGHT)
    assert result.output.is_file()

    saved = PagePlan.from_pdf(source).rotated([0], 90).save(tmp_path / f"{name} rotated.pdf")
    assert saved.is_file()


@pytest.mark.skipif(
    sys.platform == "win32" or (hasattr(os, "geteuid") and os.geteuid() == 0),
    reason="POSIX directory permissions do not apply on Windows or as root",
)
def test_read_only_output_folder_is_reported(tmp_path: Path) -> None:
    source = _make_pdf(tmp_path / "source.pdf")
    folder = tmp_path / "read only"
    folder.mkdir()
    folder.chmod(0o500)

    try:
        with pytest.raises(OSError):
            merge([source], folder / "merged.pdf")
    finally:
        folder.chmod(0o700)

    assert list(folder.iterdir()) == []


def test_full_disk_keeps_the_existing_output(tmp_path: Path) -> None:
    output = tmp_path / "out.pdf"
    output.write_bytes(b"original")

    def writer(temp: Path) -> None:
        temp.write_bytes(b"x" * 4096)
        raise OSError(errno.ENOSPC, "No space left on device")

    with pytest.raises(OSError):
        atomic_write(output, writer, overwrite=True)

    assert output.read_bytes() == b"original"
    assert [path.name for path in tmp_path.iterdir()] == ["out.pdf"]


def test_plan_save_leaves_nothing_behind_when_the_disk_fills(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _make_pdf(tmp_path / "source.pdf")
    plan = PagePlan.from_pdf(source)
    target = tmp_path / "edited.pdf"

    def full_disk(self: pikepdf.Pdf, *args: object, **kwargs: object) -> None:
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(pikepdf.Pdf, "save", full_disk)

    with pytest.raises(OSError):
        plan.save(target)

    assert not target.exists()
    assert [path.name for path in tmp_path.iterdir()] == ["source.pdf"]


def test_deleting_the_source_while_open_fails_cleanly(tmp_path: Path) -> None:
    source = _make_pdf(tmp_path / "source.pdf")
    plan = PagePlan.from_pdf(source)
    target = tmp_path / "edited.pdf"
    source.unlink()

    with pytest.raises(InputFileError):
        plan.save(target)

    assert not target.exists()
    assert list(tmp_path.iterdir()) == []
