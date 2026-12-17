"""Tests for atomic writes and path checks."""

from __future__ import annotations

import errno
import os
from pathlib import Path

import pytest

from leafkit.core import fileio
from leafkit.core.errors import InputFileError, OutputExistsError, SameFileError
from leafkit.core.fileio import atomic_write, check_input_file, ensure_distinct


def test_atomic_write_creates_parent_directories(tmp_path: Path) -> None:
    output = tmp_path / "deep" / "nested" / "out.pdf"

    atomic_write(output, lambda temp: temp.write_bytes(b"data"))

    assert output.read_bytes() == b"data"
    assert [path.name for path in output.parent.iterdir()] == ["out.pdf"]


def test_atomic_write_refuses_to_replace_existing_file(tmp_path: Path) -> None:
    output = tmp_path / "out.pdf"
    output.write_bytes(b"keep me")

    with pytest.raises(OutputExistsError):
        atomic_write(output, lambda temp: temp.write_bytes(b"new data"))

    assert output.read_bytes() == b"keep me"


def test_atomic_write_can_overwrite_on_request(tmp_path: Path) -> None:
    output = tmp_path / "out.pdf"
    output.write_bytes(b"old")

    atomic_write(output, lambda temp: temp.write_bytes(b"new"), overwrite=True)

    assert output.read_bytes() == b"new"


def test_failed_write_leaves_no_partial_file(tmp_path: Path) -> None:
    output = tmp_path / "out.pdf"

    def writer(temp: Path) -> None:
        temp.write_bytes(b"half-written")
        raise RuntimeError("simulated failure")

    with pytest.raises(RuntimeError):
        atomic_write(output, writer)

    assert not output.exists()
    assert list(tmp_path.iterdir()) == []


def test_failed_overwrite_keeps_existing_file(tmp_path: Path) -> None:
    output = tmp_path / "out.pdf"
    output.write_bytes(b"original")

    def writer(temp: Path) -> None:
        temp.write_bytes(b"half-written")
        raise RuntimeError("simulated failure")

    with pytest.raises(RuntimeError):
        atomic_write(output, writer, overwrite=True)

    assert output.read_bytes() == b"original"
    assert list(tmp_path.iterdir()) == [output]


def test_check_input_file_missing(tmp_path: Path) -> None:
    with pytest.raises(InputFileError):
        check_input_file(tmp_path / "does-not-exist.pdf")


def test_check_input_file_rejects_directories(tmp_path: Path) -> None:
    with pytest.raises(InputFileError):
        check_input_file(tmp_path)


def test_check_input_file_returns_path(tmp_path: Path) -> None:
    source = tmp_path / "in.pdf"
    source.write_bytes(b"%PDF-1.7\n")

    assert check_input_file(source) == source


def test_ensure_distinct_rejects_same_path(tmp_path: Path) -> None:
    source = tmp_path / "in.pdf"
    source.write_bytes(b"")

    with pytest.raises(SameFileError):
        ensure_distinct(source, Path(str(source)))


def test_destination_created_at_publish_is_not_clobbered(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    output = tmp_path / "out.pdf"
    real_link = os.link

    def competing_link(source: Path, target: Path, *args, **kwargs) -> Path:
        Path(target).write_bytes(b"competing file")
        return real_link(source, target, *args, **kwargs)

    monkeypatch.setattr(fileio.os, "link", competing_link)

    with pytest.raises(OutputExistsError):
        atomic_write(output, lambda temp: temp.write_bytes(b"our output"))

    assert output.read_bytes() == b"competing file"
    assert list(tmp_path.iterdir()) == [output]


def test_no_clobber_falls_back_when_hard_links_are_unsupported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    output = tmp_path / "out.pdf"

    def unsupported(source: Path, target: Path, *args, **kwargs) -> None:
        raise OSError(errno.EOPNOTSUPP, "hard links unavailable")

    monkeypatch.setattr(fileio.os, "link", unsupported)

    atomic_write(output, lambda temp: temp.write_bytes(b"written exclusively"))

    assert output.read_bytes() == b"written exclusively"
    assert list(tmp_path.iterdir()) == [output]


def test_failed_publish_leaves_no_temp_or_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    output = tmp_path / "out.pdf"

    def denied(source: Path, target: Path, *args, **kwargs) -> None:
        raise OSError(errno.EACCES, "publish denied")

    monkeypatch.setattr(fileio.os, "link", denied)

    with pytest.raises(OSError):
        atomic_write(output, lambda temp: temp.write_bytes(b"data"))

    assert list(tmp_path.iterdir()) == []
