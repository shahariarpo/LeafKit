"""Shared plumbing for the tool screens: progress, cancel, and result display."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QEasingCurve, QPropertyAnimation, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from leafkit.ui.workers import Job, JobWorker


class JobPanel(QWidget):
    """A form that runs one background job at a time.

    Subclasses fill in the top part of the layout, call :meth:`add_job_row`,
    and implement :meth:`_set_editing_enabled` plus :meth:`_handle_success`.
    """

    job_succeeded = Signal(object)
    job_failed = Signal(object)
    job_cancelled = Signal()
    busy_changed = Signal(bool)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._worker: JobWorker | None = None
        self._outcome: tuple[str, object] | None = None
        self._result_folder: Path | None = None

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 1)
        self.progress_bar.setValue(0)
        self._progress_anim = QPropertyAnimation(self.progress_bar, b"value", self)
        self._progress_anim.setDuration(140)
        self._progress_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._folder_fade_anim: QPropertyAnimation | None = None
        self.status_label = QLabel("")
        self.status_label.setWordWrap(True)
        self.open_folder_button = QPushButton("Open folder")
        self.open_folder_button.setVisible(False)
        self.open_folder_button.clicked.connect(self._open_result_folder)
        self.run_button = QPushButton("Start")
        self.run_button.setProperty("accent", "true")
        self.run_button.clicked.connect(self._run_clicked)
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.setEnabled(False)
        self.cancel_button.clicked.connect(self.cancel_job)

        self._layout = QVBoxLayout(self)

    # -- layout helpers -----------------------------------------------

    def add_job_row(self) -> None:
        """Append the progress bar, status text, and action buttons."""
        self._layout.addWidget(self.progress_bar)
        self._layout.addWidget(self.status_label)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(self.open_folder_button)
        row.addWidget(self.run_button)
        row.addWidget(self.cancel_button)
        self._layout.addLayout(row)

    # -- job lifecycle ------------------------------------------------

    @property
    def is_busy(self) -> bool:
        return self._worker is not None

    def start_job(self, job: Job) -> bool:
        """Run ``job`` in the background; return False if one is already running."""
        if self._worker is not None:
            return False
        worker = JobWorker(job, self)
        self._worker = worker
        self._outcome = None
        self._result_folder = None
        self.open_folder_button.setVisible(False)
        self.status_label.setText("Working…")
        self._progress_anim.stop()
        self.progress_bar.setRange(0, 0)
        self.progress_bar.setValue(0)
        self.run_button.setEnabled(False)
        self.cancel_button.setEnabled(True)
        self._set_editing_enabled(False)
        worker.progress.connect(self._on_progress)
        worker.succeeded.connect(lambda result: self._remember("success", result))
        worker.failed.connect(lambda error: self._remember("failure", error))
        worker.cancelled.connect(lambda: self._remember("cancelled", None))
        worker.finished.connect(self._complete)
        self.busy_changed.emit(True)
        worker.start()
        return True

    def cancel_job(self) -> None:
        if self._worker is None:
            return
        self.cancel_button.setEnabled(False)
        self.status_label.setText("Cancelling…")
        self._worker.cancel()

    def _release_worker(self) -> bool:
        """Join the active worker and schedule its deletion off-parent."""
        worker = self._worker
        if worker is None:
            return False
        worker.wait()
        # Detach from the panel before deleteLater(): if the panel is destroyed
        # before the event loop processes DeferredDelete, QObject::~QObject
        # would otherwise delete a worker that already has a pending deleteLater.
        worker.setParent(None)
        worker.deleteLater()
        self._worker = None
        return True

    def shutdown(self) -> None:
        """Stop and join a running job so the window can close safely."""
        if self._worker is None:
            return
        self._worker.cancel()
        # Wait without a timeout: destroying a running QThread aborts the app.
        # Cancellation is checked between units of work, so this normally ends
        # quickly; a save already in progress is allowed to finish atomically.
        self._release_worker()

    def _remember(self, kind: str, value: object) -> None:
        self._outcome = (kind, value)

    def _complete(self) -> None:
        if not self._release_worker():
            return

        outcome = self._outcome
        self._outcome = None
        self.cancel_button.setEnabled(False)
        self.run_button.setEnabled(True)
        self._set_editing_enabled(True)
        self._refresh_run_enabled()
        self._progress_anim.stop()
        self.progress_bar.setRange(0, 1)
        self.progress_bar.setValue(1 if outcome is not None and outcome[0] == "success" else 0)
        self.busy_changed.emit(False)

        if outcome is None:
            return
        kind, value = outcome
        if kind == "success":
            self._handle_success(value)
            self.job_succeeded.emit(value)
        elif kind == "cancelled":
            self.status_label.setText("Cancelled. No partial files were left behind.")
            self.job_cancelled.emit()
        else:
            self._handle_failure(value)
            self.job_failed.emit(value)

    def _on_progress(self, done: int, total: int) -> None:
        if total <= 0:
            self._progress_anim.stop()
            self.progress_bar.setRange(0, 0)
            return
        target = min(done, total)
        if self.progress_bar.maximum() != total:
            self.progress_bar.setRange(0, total)
        if not self.isVisible():
            self.progress_bar.setValue(target)
            return
        self._progress_anim.stop()
        self._progress_anim.setStartValue(self.progress_bar.value())
        self._progress_anim.setEndValue(target)
        self._progress_anim.start()

    def _handle_success(self, result: object) -> None:
        self.status_label.setText("Done.")

    def _handle_failure(self, error: object) -> None:
        self.status_label.setText("Failed.")
        message = str(error) or type(error).__name__
        QMessageBox.critical(self, "Operation failed", message)

    # -- result display ------------------------------------------------

    def _show_result(self, text: str, folder: Path) -> None:
        self.status_label.setText(text)
        self._result_folder = folder
        self.open_folder_button.setVisible(True)
        if self.isVisible():
            if self._folder_fade_anim is not None:
                self._folder_fade_anim.stop()
                self._folder_fade_anim.deleteLater()
            effect = QGraphicsOpacityEffect(self.open_folder_button)
            effect.setOpacity(0.0)
            self.open_folder_button.setGraphicsEffect(effect)
            anim = QPropertyAnimation(effect, b"opacity", self)
            anim.setDuration(180)
            anim.setStartValue(0.0)
            anim.setEndValue(1.0)
            anim.setEasingCurve(QEasingCurve.Type.OutCubic)
            anim.finished.connect(lambda: self.open_folder_button.setGraphicsEffect(None))
            self._folder_fade_anim = anim
            anim.start()

    def _open_result_folder(self) -> None:
        if self._result_folder is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._result_folder)))

    # -- hooks ---------------------------------------------------------

    def _run_clicked(self) -> None:
        raise NotImplementedError

    def _set_editing_enabled(self, enabled: bool) -> None:
        raise NotImplementedError

    def _refresh_run_enabled(self) -> None:
        """Re-apply the form's validation after a job finishes."""
