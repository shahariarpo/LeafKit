"""Safe file handling: input checks and atomic output writes.

Rule (AGENT.md section 3): never write the destination directly. Write a
temporary file in the destination folder, flush it to disk, then rename it
into place. A crash or exception therefore never leaves a half-written file
and never touches the original document.
"""

from __future__ import annotations

import os
import tempfile
from collections.abc import Callable
from pathlib import Path

from leafkit.core.errors import InputFileError, OutputExistsError, SameFileError


def check_input_file(path: Path) -> Path:
    """Return ``path`` as a :class:`Path`, or raise :class:`InputFileError`."""
    path = Path(path)
    if not path.exists():
        raise InputFileError(f"The file does not exist: {path}")
    if not path.is_file():
        raise InputFileError(f"That path is not a file: {path}")
    return path


def ensure_distinct(input_path: Path, output_path: Path) -> None:
    """Raise :class:`SameFileError` if output would overwrite an input."""
    if Path(input_path).resolve() == Path(output_path).resolve():
        raise SameFileError(
            f"The output would replace the input file: {output_path}. Choose a different name."
        )


def ensure_output_available(output: Path, *, overwrite: bool = False) -> None:
    """Raise :class:`OutputExistsError` if ``output`` exists and overwrite is off."""
    if not overwrite and Path(output).exists():
        raise OutputExistsError(
            f"Output file already exists: {output}. Choose another name or allow overwriting."
        )


def atomic_write(
    output: Path,
    writer: Callable[[Path], None],
    *,
    overwrite: bool = False,
) -> Path:
    """Write ``output`` atomically using ``writer``.

    ``writer`` receives the path of a temporary file in the same directory and
    must write the complete result there. On success the temporary file is
    flushed and renamed over ``output``. On any exception the temporary file is
    removed and ``output`` is left untouched.
    """
    output = Path(output)
    ensure_output_available(output, overwrite=overwrite)
    output.parent.mkdir(parents=True, exist_ok=True)

    fd, tmp_name = tempfile.mkstemp(prefix=f".{output.name}.", suffix=".tmp", dir=output.parent)
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        writer(tmp_path)
        fsync_file(tmp_path)
        # Re-check right before replacing: another process may have created the
        # file while we were writing.
        ensure_output_available(output, overwrite=overwrite)
        os.replace(tmp_path, output)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise

    fsync_directory(output.parent)
    return output


def fsync_file(path: Path) -> None:
    """Flush one file to disk so a later rename is durable."""
    # Windows requires a writable descriptor for os.fsync().
    with Path(path).open("r+b") as handle:
        os.fsync(handle.fileno())


def fsync_directory(directory: Path) -> None:
    """Best-effort directory fsync so the rename survives a power loss."""
    if not hasattr(os, "O_DIRECTORY"):
        return
    try:
        fd = os.open(directory, os.O_DIRECTORY)
    except OSError:
        return
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
