"""Merge screen: choose PDFs, order them, and write one combined file."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QDragEnterEvent, QDragMoveEvent, QDropEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
)

from leafkit.core import engine
from leafkit.core.errors import LeafKitError, OutputExistsError
from leafkit.ui.job_panel import JobPanel
from leafkit.ui.settings import Settings
from leafkit.ui.widgets import PDF_FILTER, PathPicker, preferred_output_folder


class _FileList(QListWidget):
    """PDF list that accepts external file drops and reports dropped paths."""

    files_dropped = Signal(list)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragMoveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:
        if event.mimeData().hasUrls():
            paths = [
                Path(url.toLocalFile())
                for url in event.mimeData().urls()
                if url.isLocalFile()
                and Path(url.toLocalFile()).suffix.lower() == ".pdf"
            ]
            event.acceptProposedAction()
            if paths:
                self.files_dropped.emit(paths)
            return
        super().dropEvent(event)


class MergePanel(JobPanel):
    """List of input PDFs (drag to reorder) plus an output path."""

    def __init__(self, settings: Settings | None = None, parent=None) -> None:
        super().__init__(parent)
        self._settings = settings if settings is not None else Settings()
        self._layout.addWidget(QLabel("PDFs to merge, in order (drag to reorder):"))
        self.file_list = _FileList()
        self.file_list.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.file_list.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.file_list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.file_list.setMinimumHeight(180)
        self.file_list.model().rowsMoved.connect(lambda *args: self._refresh_run_enabled())
        self.file_list.files_dropped.connect(self.add_files)
        self._layout.addWidget(self.file_list, 1)

        buttons = QHBoxLayout()
        self.add_button = QPushButton("Add PDFs…")
        self.add_button.clicked.connect(self._add_files)
        self.remove_button = QPushButton("Remove")
        self.remove_button.clicked.connect(self._remove_selected)
        self.clear_button = QPushButton("Clear")
        self.clear_button.clicked.connect(self._clear)
        buttons.addWidget(self.add_button)
        buttons.addWidget(self.remove_button)
        buttons.addWidget(self.clear_button)
        buttons.addStretch(1)
        self._layout.addLayout(buttons)

        output_row = QHBoxLayout()
        output_row.addWidget(QLabel("Output file:"))
        self.output_picker = PathPicker("Merge output", mode="save")
        self.output_picker.changed.connect(self._refresh_run_enabled)
        output_row.addWidget(self.output_picker, 1)
        self._layout.addLayout(output_row)

        self.status_label.setText(
            "Add at least one PDF, then choose where to save the merged file."
        )
        self.run_button.setText("Merge")
        self.add_job_row()
        self._refresh_run_enabled()

    # -- file list -----------------------------------------------------

    def add_files(self, paths: list[Path]) -> None:
        """Add every readable PDF in ``paths``; bad files are reported and skipped."""
        added = 0
        for raw in paths:
            path = Path(raw)
            try:
                pages = engine.page_count(path)
            except LeafKitError as exc:
                QMessageBox.critical(self, "Cannot add PDF", str(exc))
                continue
            item = QListWidgetItem(f"{path.name}  ·  {pages} pages")
            item.setToolTip(str(path))
            item.setData(Qt.ItemDataRole.UserRole, str(path))
            self.file_list.addItem(item)
            added += 1
            if not self.output_picker.line_edit.text().strip():
                folder = preferred_output_folder(self._settings, path)
                self.output_picker.set_path(folder / "merged.pdf")
        if added:
            self.status_label.setText(f"Added {added} file{'s' if added != 1 else ''}.")
        self._refresh_run_enabled()

    def ordered_paths(self) -> list[Path]:
        return [
            Path(self.file_list.item(row).data(Qt.ItemDataRole.UserRole))
            for row in range(self.file_list.count())
        ]

    def _add_files(self) -> None:
        filenames, _ = QFileDialog.getOpenFileNames(self, "Add PDFs", "", PDF_FILTER)
        if filenames:
            self.add_files([Path(name) for name in filenames])

    def _remove_selected(self) -> None:
        for item in self.file_list.selectedItems():
            self.file_list.takeItem(self.file_list.row(item))
        self._refresh_run_enabled()

    def _clear(self) -> None:
        self.file_list.clear()
        self._refresh_run_enabled()

    # -- running -------------------------------------------------------

    def _run_clicked(self) -> None:
        self._start_merge()

    def _start_merge(self, *, overwrite: bool = False) -> None:
        paths = self.ordered_paths()
        if not paths:
            QMessageBox.information(self, "Nothing to merge", "Add at least one PDF first.")
            return
        target = self.output_picker.path
        if target is None:
            QMessageBox.information(
                self, "Choose an output", "Choose where to save the merged PDF."
            )
            return
        if target.suffix.lower() != ".pdf":
            target = target.with_name(f"{target.name}.pdf")
            self.output_picker.set_path(target)

        def job(progress, cancelled):
            return engine.merge(
                paths, target, overwrite=overwrite, progress=progress, cancelled=cancelled
            )

        self.start_job(job)

    def _handle_failure(self, error: object) -> None:
        if isinstance(error, OutputExistsError):
            if self._confirm_replace():
                self._start_merge(overwrite=True)
            else:
                self.status_label.setText("Kept the existing file.")
            return
        super()._handle_failure(error)

    def _confirm_replace(self) -> bool:
        answer = QMessageBox.question(
            self,
            "Replace file?",
            "The output file already exists. Replace it?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return answer == QMessageBox.StandardButton.Yes

    def _handle_success(self, result: object) -> None:
        output = Path(result)
        self._show_result(
            f"Merged {self.file_list.count()} files into {output.name}.", output.parent
        )

    # -- state ---------------------------------------------------------

    def _set_editing_enabled(self, enabled: bool) -> None:
        self.file_list.setEnabled(enabled)
        self.add_button.setEnabled(enabled)
        self.remove_button.setEnabled(enabled)
        self.clear_button.setEnabled(enabled)
        self.output_picker.setEnabled(enabled)

    def _refresh_run_enabled(self) -> None:
        if self.is_busy:
            return
        ready = self.file_list.count() > 0 and self.output_picker.path is not None
        self.run_button.setEnabled(ready)
