"""Safe file handling: input checks, atomic writes, and multi-output commits.

Rule (AGENT.md section 3): never write the destination directly. Write a
temporary file in the destination folder, flush it to disk, then rename it
into place. A crash or exception therefore never leaves a half-written file
and never touches the original document.

Multi-output operations reuse the same primitive through
:func:`commit_staged_outputs`, which backs up existing destinations before
replacing them so a failed commit can restore them.
"""

from __future__ import annotations

import errno
import os
import shutil
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from leafkit.core.errors import (
    CommitRollbackError,
    InputFileError,
    OutputExistsError,
    SameFileError,
)

#: Errors that mean hard links are unavailable on this filesystem. The caller
#: falls back to an exclusive-create copy, which still refuses to clobber.
_UNSUPPORTED_LINK_ERRNOS = frozenset(
    {
        errno.EPERM,
        errno.EOPNOTSUPP,
        getattr(errno, "ENOTSUP", errno.EOPNOTSUPP),
        errno.ENOSYS,
        errno.EMLINK,
        errno.EXDEV,
        errno.EINVAL,
    }
)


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
        raise _exists_error(output)


def atomic_write(
    output: Path,
    writer: Callable[[Path], None],
    *,
    overwrite: bool = False,
) -> Path:
    """Write ``output`` atomically using ``writer``.

    ``writer`` receives the path of a temporary file in the same directory and
    must write the complete result there. On success the temporary file is
    flushed and published at ``output``. With ``overwrite=False`` the publish
    itself refuses to replace an existing file, closing the check-then-replace
    race. On any exception the temporary file is removed and ``output`` is left
    untouched.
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
        _publish(tmp_path, output, overwrite=overwrite)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise

    fsync_directory(output.parent)
    return output


@dataclass
class _CommitEntry:
    source: Path
    target: Path
    backup: Path | None = None
    existed: bool = False
    committed: bool = False
    committed_id: tuple[int, int] | None = None


def commit_staged_outputs(
    staged: Sequence[tuple[Path, Path]], *, overwrite: bool = False
) -> list[Path]:
    """Publish staged ``(temporary, target)`` pairs as one reversible operation.

    Existing targets are copied to secure backups in the same directory before
    replacement. If any publish fails, already-committed targets are restored
    from their backups (or removed when they did not exist before), and the
    original failure is re-raised. Backups are deleted only after every target
    commits successfully.

    This protects against ordinary exceptions and cancellations, not crashes or
    power loss: a crash between two publishes can still leave a partial set of
    outputs. Temporary files and backups are always cleaned up best-effort.
    """
    entries: list[_CommitEntry] = []
    error: BaseException | None = None
    try:
        for source, target in staged:
            entry = _CommitEntry(source=Path(source), target=Path(target))
            entries.append(entry)
            entry.existed = entry.target.exists() or entry.target.is_symlink()
            if entry.existed:
                if not overwrite:
                    raise _exists_error(entry.target)
                entry.backup = _make_backup(entry.target)
            _publish(entry.source, entry.target, overwrite=overwrite)
            entry.committed = True
            entry.committed_id = _identity(entry.target)
    except BaseException as exc:
        error = exc

    rollback_errors: list[BaseException] = []
    if error is not None:
        for entry in reversed(entries):
            if not entry.committed:
                continue
            try:
                # Never remove or replace a file another process put there
                # after our commit.
                if _identity(entry.target) != entry.committed_id:
                    raise OSError(
                        f"Output changed after commit; refusing to roll it back: {entry.target}"
                    )
                if entry.existed and entry.backup is not None:
                    os.replace(entry.backup, entry.target)
                else:
                    entry.target.unlink(missing_ok=True)
            except BaseException as exc:
                rollback_errors.append(exc)

    for entry in entries:
        if entry.backup is not None:
            try:
                entry.backup.unlink(missing_ok=True)
            except OSError as exc:
                rollback_errors.append(exc)
        if error is not None and not entry.committed:
            try:
                entry.source.unlink(missing_ok=True)
            except OSError as exc:
                rollback_errors.append(exc)

    if rollback_errors:
        raise CommitRollbackError(error, rollback_errors) from error
    if error is not None:
        raise error

    for parent in {entry.target.parent for entry in entries}:
        fsync_directory(parent)
    return [entry.target for entry in entries]


def _publish(source: Path, target: Path, *, overwrite: bool) -> None:
    """Move ``source`` onto ``target`` without clobbering when overwrite is off."""
    if overwrite:
        os.replace(source, target)
        return
    try:
        # A hard link is an atomic exclusive publish: it fails if the name is
        # taken, and the file is complete before it becomes visible.
        os.link(source, target)
    except FileExistsError as exc:
        raise _exists_error(target) from exc
    except OSError as exc:
        if exc.errno not in _UNSUPPORTED_LINK_ERRNOS:
            raise
        _exclusive_copy(source, target)
    source.unlink(missing_ok=True)


def _exclusive_copy(source: Path, target: Path) -> None:
    """Create ``target`` with O_EXCL and copy ``source`` into it."""
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    if hasattr(os, "O_BINARY"):
        flags |= os.O_BINARY
    try:
        descriptor = os.open(target, flags, 0o600)
    except FileExistsError as exc:
        raise _exists_error(target) from exc

    created = os.fstat(descriptor)
    try:
        with source.open("rb") as reader, os.fdopen(descriptor, "wb", closefd=False) as writer:
            shutil.copyfileobj(reader, writer)
            writer.flush()
        os.fsync(descriptor)
    except BaseException:
        _remove_if_unchanged(target, created)
        raise
    finally:
        os.close(descriptor)


def _make_backup(target: Path) -> Path:
    """Copy an existing target to a secure same-directory backup."""
    fd, name = tempfile.mkstemp(prefix=f".{target.name}.backup.", suffix=".tmp", dir=target.parent)
    os.close(fd)
    backup = Path(name)
    try:
        shutil.copy2(target, backup)
        fsync_file(backup)
    except BaseException:
        backup.unlink(missing_ok=True)
        raise
    return backup


def _identity(path: Path) -> tuple[int, int] | None:
    """Return a filesystem identity for ``path``, or None if it is missing."""
    try:
        stat = path.stat()
    except OSError:
        return None
    return (stat.st_dev, stat.st_ino)


def _remove_if_unchanged(target: Path, created: os.stat_result) -> None:
    """Remove ``target`` only if it is still the file we created."""
    try:
        current = target.stat()
    except OSError:
        return
    if (current.st_dev, current.st_ino) == (created.st_dev, created.st_ino):
        target.unlink(missing_ok=True)


def _exists_error(target: Path) -> OutputExistsError:
    return OutputExistsError(
        f"Output file already exists: {target}. Choose another name or allow overwriting."
    )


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
