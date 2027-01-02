"""Merge screen: choose PDFs, order them, and write one combined file."""

from __future__ import annotations

import threading
from collections import deque
from pathlib import Path

from PySide6.QtCore import QPoint, QRect, QRectF, QSize, Qt, QThread, Signal
from PySide6.QtGui import (
    QColor,
    QDragEnterEvent,
    QDragLeaveEvent,
    QDragMoveEvent,
    QDropEvent,
    QIcon,
    QPainter,
    QPalette,
    QPen,
    QPixmap,
)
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
from leafkit.core.render import render_page_png
from leafkit.ui.job_panel import JobPanel
from leafkit.ui.settings import Settings
from leafkit.ui.widgets import (
    PDF_FILTER,
    PathPicker,
    paint_empty_list_hint,
    preferred_output_folder,
)

# First-page thumbnail shown beside every merged PDF. Kept small so list rows
# stay compact while the page content is still recognizable.
_THUMB_SIZE = QSize(96, 124)
# Height of the insertion bar painted while dragging a PDF to a new position.
_INDICATOR_HEIGHT = 10


def _placeholder_pixmap(size: QSize) -> QPixmap:
    """Neutral card shown until the first-page thumbnail finishes rendering."""
    pixmap = QPixmap(size)
    pixmap.fill(QColor("#dfe5ec"))
    painter = QPainter(pixmap)
    try:
        painter.setPen(QColor("#b9c2cc"))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(QRectF(0.5, 0.5, size.width() - 1, size.height() - 1), 6, 6)
    finally:
        painter.end()
    return pixmap


class _ThumbnailLoader(QThread):
    """Render the first page of every queued PDF off the GUI thread."""

    preview = Signal(str, bytes)  # source path, PNG bytes

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._queue: deque[Path] = deque()
        self._lock = threading.Lock()
        self._stop = threading.Event()
        # Guarded by ``_lock``: True while the worker may still pick up queued
        # work. ``isRunning()`` alone races -- the worker can still report
        # "running" a moment after it has seen an empty queue and decided to
        # stop -- so ``add`` and the worker coordinate through this flag.
        self._running = False

    def add(self, paths: list[Path]) -> None:
        with self._lock:
            self._queue.extend(paths)
            if self._running:
                return
            self._running = True
        self.start()

    def stop(self) -> None:
        self._stop.set()
        self.wait()

    def run(self) -> None:
        while not self._stop.is_set():
            with self._lock:
                if not self._queue:
                    self._running = False
                    return
                path = self._queue.popleft()
            try:
                png = render_page_png(path, 0, _THUMB_SIZE.width())
            except Exception:  # a bad page simply keeps its placeholder
                continue
            self.preview.emit(str(path), png)
        # Stopped via stop(): release the flag so a later add can restart us.
        with self._lock:
            self._running = False


class _FileList(QListWidget):
    """PDF list that accepts external file drops, reports dropped paths, and
    paints a clear drop outline while items are dragged to a new position."""

    files_dropped = Signal(list)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._drop_indicator_rect: QRect | None = None
        # Qt's built-in indicator is a faint hairline; paint our own instead.
        self.setDropIndicatorShown(False)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
            return
        # Internal reorder drag: show where the item will land.
        event.acceptProposedAction()
        self._update_drop_indicator(event.position().toPoint())

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
            return
        self._update_drop_indicator(event.position().toPoint())
        event.acceptProposedAction()

    def dragLeaveEvent(self, event: QDragLeaveEvent) -> None:
        self._drop_indicator_rect = None
        self.viewport().update()
        super().dragLeaveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:
        if event.mimeData().hasUrls():
            paths = [
                Path(url.toLocalFile())
                for url in event.mimeData().urls()
                if url.isLocalFile() and Path(url.toLocalFile()).suffix.lower() == ".pdf"
            ]
            event.acceptProposedAction()
            if paths:
                self.files_dropped.emit(paths)
            return
        self._drop_indicator_rect = None
        self.viewport().update()
        super().dropEvent(event)

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        if self.count() == 0:
            paint_empty_list_hint(
                self.viewport(), "Drop PDF files here or click Add PDFs… to begin"
            )
        elif self._drop_indicator_rect is not None:
            self._paint_drop_indicator()

    # -- drag feedback ---------------------------------------------------

    def _update_drop_indicator(self, position: QPoint) -> None:
        rect = self._drop_indicator_rect_at(position)
        if rect != self._drop_indicator_rect:
            self._drop_indicator_rect = rect
            self.viewport().update()

    def _drop_indicator_rect_at(self, position: QPoint) -> QRect | None:
        """Insertion bar for a drop at ``position`` (reorder drag only)."""
        count = self.count()
        if count == 0:
            return None

        def bar(boundary_y: int, width_rect: QRect) -> QRect:
            return QRect(
                width_rect.left(),
                boundary_y - _INDICATOR_HEIGHT // 2,
                width_rect.width(),
                _INDICATOR_HEIGHT,
            )

        index = self.indexAt(position)
        if index.isValid():
            rect = self.visualRect(index)
            boundary = rect.top() if position.y() < rect.center().y() else rect.bottom()
            return bar(boundary, rect)

        # Cursor is in a gap between rows, or above/below the whole list.
        above_rect: QRect | None = None
        below_rect: QRect | None = None
        for row in range(count):
            rect = self.visualRect(self.model().index(row))
            if rect.isEmpty():
                continue
            if rect.bottom() <= position.y():
                above_rect = rect
            elif rect.top() > position.y():
                below_rect = rect
                break

        if above_rect is None:
            first = self.visualRect(self.model().index(0))
            return bar(first.top(), first)
        if below_rect is None:
            last = self.visualRect(self.model().index(count - 1))
            return bar(last.bottom(), last)
        boundary = (above_rect.bottom() + below_rect.top()) // 2
        return bar(boundary, below_rect)

    def _paint_drop_indicator(self) -> None:
        bar_rect = self._drop_indicator_rect
        if bar_rect is None:
            return
        painter = QPainter(self.viewport())
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            palette = self.viewport().palette()
            accent = palette.color(QPalette.ColorRole.Highlight)
            stroke = palette.color(QPalette.ColorRole.Text)
            stroke.setAlpha(130)

            # Contrasting outline (a proper rim around the bar).
            outer = bar_rect.adjusted(-1, -1, 1, 1)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(stroke, 1.8))
            painter.drawRoundedRect(QRectF(outer), 6, 6)

            # Accent fill.
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(accent)
            painter.drawRoundedRect(QRectF(bar_rect), 5, 5)
        finally:
            painter.end()


class MergePanel(JobPanel):
    """List of input PDFs (drag to reorder) plus an output path."""

    def __init__(self, settings: Settings | None = None, parent=None) -> None:
        super().__init__(parent)
        self._settings = settings if settings is not None else Settings()
        self._items: dict[str, QListWidgetItem] = {}
        self._placeholder = _placeholder_pixmap(_THUMB_SIZE)
        self._thumb_loader = _ThumbnailLoader(self)
        self._thumb_loader.preview.connect(self._on_thumbnail)

        self._layout.addWidget(QLabel("PDFs to merge, in order (drag to reorder):"))
        self.file_list = _FileList()
        self.file_list.setIconSize(_THUMB_SIZE)
        self.file_list.setUniformItemSizes(True)
        self.file_list.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.file_list.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.file_list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.file_list.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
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

    def shutdown(self) -> None:
        self._thumb_loader.stop()
        super().shutdown()

    # -- file list -----------------------------------------------------

    def add_files(self, paths: list[Path]) -> None:
        """Add every readable PDF in ``paths``; bad files are reported and skipped."""
        added = 0
        added_paths: list[Path] = []
        placeholder = QIcon(self._placeholder)
        for raw in paths:
            path = Path(raw)
            try:
                pages = engine.page_count(path)
            except LeafKitError as exc:
                QMessageBox.critical(self, "Cannot add PDF", str(exc))
                continue
            item = QListWidgetItem(f"{path.name}  ·  {pages} pages")
            item.setIcon(placeholder)
            item.setToolTip(str(path))
            item.setData(Qt.ItemDataRole.UserRole, str(path))
            self.file_list.addItem(item)
            self._items[str(path)] = item
            added_paths.append(path)
            added += 1
            if not self.output_picker.line_edit.text().strip():
                folder = preferred_output_folder(self._settings, path)
                self.output_picker.set_path(folder / "merged.pdf")
        if added_paths:
            self._thumb_loader.add(added_paths)
        if added:
            self.status_label.setText(f"Added {added} file{'s' if added != 1 else ''}.")
        self._refresh_run_enabled()

    def _on_thumbnail(self, path: str, png: bytes) -> None:
        item = self._items.get(path)
        if item is None:
            return
        pixmap = QPixmap()
        if pixmap.loadFromData(png, "PNG"):
            item.setIcon(QIcon(pixmap))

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
        self._items.clear()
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
