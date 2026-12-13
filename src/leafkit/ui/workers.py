"""Background jobs for the merge, split, compress, and save screens.

The UI never blocks (AGENT.md section 3): each job runs in a ``QThread`` and
reports progress through signals. The job callable receives the two core hooks
it needs, ``progress(done, total)`` and ``cancelled()``.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QThread, Signal

from leafkit.core.errors import LeafKitError, OperationCancelled
from leafkit.core.progress import ProgressCallback

Job = Callable[[ProgressCallback, Callable[[], bool]], Any]


class JobWorker(QThread):
    """Run ``job`` off the GUI thread and report its outcome through signals."""

    progress = Signal(int, int)
    succeeded = Signal(object)
    failed = Signal(object)  # the exception, so panels can react to typed errors
    cancelled = Signal()

    def __init__(self, job: Job, parent=None) -> None:
        super().__init__(parent)
        self._job = job
        self._stop = threading.Event()

    def cancel(self) -> None:
        """Ask the job to stop at its next safe point."""
        self._stop.set()

    @property
    def cancel_requested(self) -> bool:
        return self._stop.is_set()

    def run(self) -> None:
        try:
            result = self._job(self.progress.emit, self._stop.is_set)
        except OperationCancelled:
            self.cancelled.emit()
        except LeafKitError as exc:
            self.failed.emit(exc)
        except OSError as exc:
            self.failed.emit(OutputWriteError(str(exc)))
        except Exception as exc:  # never let a worker kill the application
            self.failed.emit(exc)
        else:
            self.succeeded.emit(result)


class OutputWriteError(LeafKitError):
    """An unexpected filesystem error while writing a job's output."""

    def __init__(self, message: str) -> None:
        super().__init__(f"Could not write the output: {message}")
