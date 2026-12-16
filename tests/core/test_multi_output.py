"""Transactional behavior for operations that commit more than one output."""

from __future__ import annotations

import os
from pathlib import Path

import pikepdf
import pytest
from PIL import Image

from leafkit.core import engine, fileio
from leafkit.core.errors import (
    CommitRollbackError,
    ImageOptionError,
    OperationCancelled,
    SameFileError,
)
from leafkit.core.images import ImageOptions, _ensure_unique_targets, images_to_pdf


def _pdf(path: Path, pages: int = 3) -> Path:
    pdf = pikepdf.new()
    for _ in range(pages):
        pdf.add_blank_page(page_size=(200, 200))
    pdf.save(path)
    return path


def _image(path: Path) -> Path:
    Image.new("RGB", (32, 32), "red").save(path)
    return path


def _fail_on(monkeypatch: pytest.MonkeyPatch, name: str, error: BaseException) -> None:
    """Make publishing one named target fail while the rest commit normally."""
    real_publish = fileio._publish

    def publish(source: Path, target: Path, *, overwrite: bool = False) -> None:
        if Path(target).name == name:
            raise error
        real_publish(source, target, overwrite=overwrite)

    monkeypatch.setattr(fileio, "_publish", publish)


# -- F-01: rollback restores pre-existing destinations ------------------------


def test_rollback_restores_the_first_overwritten_target(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _pdf(tmp_path / "doc.pdf")
    source_bytes = source.read_bytes()
    output_dir = tmp_path / "parts"
    output_dir.mkdir()
    first = output_dir / "doc_p1.pdf"
    first.write_bytes(b"ORIGINAL USER DATA")
    _fail_on(monkeypatch, "doc_p2.pdf", OSError("second publish failed"))

    with pytest.raises(OSError, match="second publish failed"):
        engine.split(source, output_dir, "1,2", overwrite=True)

    assert first.read_bytes() == b"ORIGINAL USER DATA"
    assert not (output_dir / "doc_p2.pdf").exists()
    assert source.read_bytes() == source_bytes
    assert sorted(path.name for path in output_dir.iterdir()) == ["doc_p1.pdf"]


def test_rollback_restores_several_existing_targets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _pdf(tmp_path / "doc.pdf")
    output_dir = tmp_path / "parts"
    output_dir.mkdir()
    originals = {}
    for label in ("1", "2", "3"):
        target = output_dir / f"doc_p{label}.pdf"
        originals[label] = f"original {label}".encode()
        target.write_bytes(originals[label])
    _fail_on(monkeypatch, "doc_p3.pdf", OSError("last publish failed"))

    with pytest.raises(OSError, match="last publish failed"):
        engine.split(source, output_dir, "1,2,3", overwrite=True)

    for label, contents in originals.items():
        assert (output_dir / f"doc_p{label}.pdf").read_bytes() == contents
    assert sorted(path.name for path in output_dir.iterdir()) == [
        "doc_p1.pdf",
        "doc_p2.pdf",
        "doc_p3.pdf",
    ]


def test_rollback_removes_new_outputs_but_restores_existing_ones(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _pdf(tmp_path / "doc.pdf")
    output_dir = tmp_path / "parts"
    output_dir.mkdir()
    first = output_dir / "doc_p1.pdf"
    last = output_dir / "doc_p3.pdf"
    first.write_bytes(b"keep this")
    last.write_bytes(b"and this")
    _fail_on(monkeypatch, "doc_p3.pdf", OSError("third publish failed"))

    with pytest.raises(OSError, match="third publish failed"):
        engine.split(source, output_dir, "1,2,3", overwrite=True)

    assert first.read_bytes() == b"keep this"
    assert last.read_bytes() == b"and this"
    assert not (output_dir / "doc_p2.pdf").exists()
    assert sorted(path.name for path in output_dir.iterdir()) == ["doc_p1.pdf", "doc_p3.pdf"]


def test_failure_before_first_commit_changes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _pdf(tmp_path / "doc.pdf")
    output_dir = tmp_path / "parts"
    output_dir.mkdir()
    existing = output_dir / "doc_p1.pdf"
    existing.write_bytes(b"untouched")
    _fail_on(monkeypatch, "doc_p1.pdf", OSError("first publish failed"))

    with pytest.raises(OSError, match="first publish failed"):
        engine.split(source, output_dir, "1,2", overwrite=True)

    assert existing.read_bytes() == b"untouched"
    assert sorted(path.name for path in output_dir.iterdir()) == ["doc_p1.pdf"]


def test_successful_commit_leaves_no_backups_or_temps(tmp_path: Path) -> None:
    source = _pdf(tmp_path / "doc.pdf")
    output_dir = tmp_path / "parts"
    output_dir.mkdir()
    (output_dir / "doc_p1.pdf").write_bytes(b"old contents")

    results = engine.split(source, output_dir, "1,2", overwrite=True)

    assert [path.name for path in results] == ["doc_p1.pdf", "doc_p2.pdf"]
    assert [engine.page_count(path) for path in results] == [1, 1]
    assert sorted(path.name for path in output_dir.iterdir()) == ["doc_p1.pdf", "doc_p2.pdf"]


def test_failed_rollback_reports_both_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _pdf(tmp_path / "doc.pdf")
    source_bytes = source.read_bytes()
    output_dir = tmp_path / "parts"
    output_dir.mkdir()
    (output_dir / "doc_p1.pdf").write_bytes(b"ORIGINAL")
    real_publish = fileio._publish
    real_replace = os.replace
    restoring = {"now": False}

    def flaky_replace(source_path, target, *args, **kwargs):
        if restoring["now"] and Path(target).name == "doc_p1.pdf":
            raise OSError("rollback failed")
        return real_replace(source_path, target, *args, **kwargs)

    def publish(source_path: Path, target: Path, *, overwrite: bool = False) -> None:
        if Path(target).name == "doc_p2.pdf":
            restoring["now"] = True
            raise OSError("commit failed")
        real_publish(source_path, target, overwrite=overwrite)

    monkeypatch.setattr(fileio, "_publish", publish)
    monkeypatch.setattr(fileio.os, "replace", flaky_replace)

    with pytest.raises(CommitRollbackError) as captured:
        engine.split(source, output_dir, "1,2", overwrite=True)

    message = str(captured.value)
    assert "commit failed" in message
    assert "rollback failed" in message
    assert captured.value.commit_error is not None
    assert captured.value.rollback_errors
    assert source.read_bytes() == source_bytes


def test_image_batch_rollback_restores_existing_pdf(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = _image(tmp_path / "a.png")
    second = _image(tmp_path / "b.png")
    first_bytes, second_bytes = first.read_bytes(), second.read_bytes()
    output_dir = tmp_path / "pdfs"
    output_dir.mkdir()
    existing = output_dir / "a.pdf"
    existing.write_bytes(b"ORIGINAL")
    _fail_on(monkeypatch, "b.pdf", OSError("second image failed"))

    options = ImageOptions(one_pdf_per_image=True, output_dir=output_dir)
    with pytest.raises(OSError, match="second image failed"):
        images_to_pdf([first, second], options=options, overwrite=True)

    assert existing.read_bytes() == b"ORIGINAL"
    assert not (output_dir / "b.pdf").exists()
    assert first.read_bytes() == first_bytes
    assert second.read_bytes() == second_bytes


def test_cancelled_image_batch_leaves_no_partial_outputs(tmp_path: Path) -> None:
    images = [_image(tmp_path / f"{name}.png") for name in ("a", "b", "c")]
    output_dir = tmp_path / "pdfs"
    output_dir.mkdir()
    stop = {"now": False}

    def progress(done: int, total: int) -> None:
        if done == 1:
            stop["now"] = True

    options = ImageOptions(one_pdf_per_image=True, output_dir=output_dir)
    with pytest.raises(OperationCancelled):
        images_to_pdf(
            images,
            options=options,
            progress=progress,
            cancelled=lambda: stop["now"],
        )

    assert list(output_dir.iterdir()) == []


# -- F-02: split outputs must never resolve to the input --------------------


def test_split_rejects_output_that_is_a_symlink_to_the_input(tmp_path: Path) -> None:
    source = _pdf(tmp_path / "report.pdf")
    source_bytes = source.read_bytes()
    alias = tmp_path / "report_p1.pdf"
    try:
        alias.symlink_to(source)
    except OSError as exc:
        pytest.skip(f"symlinks are unavailable here: {exc}")

    with pytest.raises(SameFileError):
        engine.split(source, tmp_path, "1", overwrite=True)

    assert source.read_bytes() == source_bytes
    assert alias.is_symlink()
    assert alias.resolve() == source


def test_split_rejects_alias_through_a_relative_output_directory(tmp_path: Path) -> None:
    folder = tmp_path / "in"
    folder.mkdir()
    source = _pdf(folder / "report.pdf")
    source_bytes = source.read_bytes()
    alias = folder / "report_p1.pdf"
    try:
        alias.symlink_to(source)
    except OSError as exc:
        pytest.skip(f"symlinks are unavailable here: {exc}")

    with pytest.raises(SameFileError):
        engine.split(source, folder / "sub" / "..", "1", overwrite=True)

    assert source.read_bytes() == source_bytes
    assert alias.is_symlink()


# -- F-05: linear duplicate-target detection --------------------------------


def _targets(*names: str) -> list[Path]:
    return [Path("out") / name for name in names]


def test_duplicate_targets_are_detected() -> None:
    _ensure_unique_targets(_targets("a.pdf", "b.pdf"))
    with pytest.raises(ImageOptionError, match=r"a\.pdf"):
        _ensure_unique_targets(_targets("a.pdf", "b.pdf", "a.pdf"))
    with pytest.raises(ImageOptionError, match=r"a\.pdf, z\.pdf"):
        _ensure_unique_targets(_targets("z.pdf", "a.pdf", "z.pdf", "a.pdf"))


def test_large_target_list_detects_one_duplicate() -> None:
    targets = _targets(*(f"image-{index:05d}.pdf" for index in range(10_000)))
    targets.append(Path("out") / "image-09999.pdf")

    _ensure_unique_targets(targets[:-1])
    with pytest.raises(ImageOptionError, match=r"image-09999\.pdf"):
        _ensure_unique_targets(targets)


def test_distinct_directories_keep_existing_semantics() -> None:
    # The helper compares full paths, as it did before the linear rewrite.
    _ensure_unique_targets([Path("out/a.pdf"), Path("other/a.pdf")])
    with pytest.raises(ImageOptionError):
        _ensure_unique_targets([Path("out/a.pdf"), Path("out/a.pdf")])
