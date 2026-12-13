"""Progress reporting and cancellation hooks for long-running core work.

The core stays UI-free (AGENT.md section 3), so instead of touching widgets it
accepts two small callbacks:

``progress(done, total)``
    Called as work advances. ``total`` is a stable upper bound for the job.

``cancelled()``
    Polled between units of work. When it returns true the operation stops and
    raises :class:`~leafkit.core.errors.OperationCancelled` after cleaning up.

Both are optional; callers that do not pass them get the original behaviour.
"""

from __future__ import annotations

from collections.abc import Callable

from leafkit.core.errors import OperationCancelled

ProgressCallback = Callable[[int, int], None]
CancelCheck = Callable[[], bool]


def report(progress: ProgressCallback | None, done: int, total: int) -> None:
    """Send one progress update if a callback was supplied."""
    if progress is not None:
        progress(done, total)


def check_cancelled(cancelled: CancelCheck | None) -> None:
    """Raise :class:`OperationCancelled` when the caller asked to stop."""
    if cancelled is not None and cancelled():
        raise OperationCancelled("Cancelled.")
