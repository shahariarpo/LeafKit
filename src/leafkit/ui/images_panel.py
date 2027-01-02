"""Images-to-PDF screen: add pictures, set options, and run one background job."""

from __future__ import annotations

import io
import threading
from collections import deque
from collections.abc import Sequence
from pathlib import Path

from PIL import Image, ImageOps
from PySide6.QtCore import QSize, Qt, QThread, Signal
from PySide6.QtGui import QColor, QDragEnterEvent, QDragMoveEvent, QDropEvent, QIcon, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
)

from leafkit.core.errors import OutputExistsError
from leafkit.core.images import (
    SUPPORTED_SUFFIXES,
    FitMode,
    ImageConversionResult,
    ImageOptions,
    PageOrientation,
    PageSize,
    images_to_pdf,
    sorted_images,
)
from leafkit.ui.job_panel import JobPanel
from leafkit.ui.settings import Settings
from leafkit.ui.widgets import PathPicker, paint_empty_list_hint, preferred_output_folder

IMAGE_FILTER = "Images (*.jpg *.jpeg *.png *.webp *.bmp *.tif *.tiff);;All files (*)"
# Generate previews larger than they are displayed so scaling stays sharp.
_PREVIEW_SIZE = 300
# Qt fits each icon inside this box without changing its aspect ratio, so a
# 4:3 image is drawn at 200x150 and a square one fills the whole box.
_ICON_SIZE = QSize(200, 200)
_COMBINED = "combined"
_PER_IMAGE = "per_image"


def _preview_png(path: Path) -> bytes:
    """Decode one image into a small PNG without using Qt's image plugins."""
    with Image.open(path) as image:
        fixed = ImageOps.exif_transpose(image)
        fixed.thumbnail((_PREVIEW_SIZE, _PREVIEW_SIZE))
        if fixed.mode not in ("RGB", "RGBA"):
            fixed = fixed.convert("RGBA" if "A" in fixed.getbands() else "RGB")
        buffer = io.BytesIO()
        fixed.save(buffer, format="PNG")
        return buffer.getvalue()


class _PreviewLoader(QThread):
    """Generate thumbnails off the GUI thread, one image at a time."""

    preview = Signal(str, bytes)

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

    def add(self, paths: Sequence[Path]) -> None:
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
                png = _preview_png(path)
            except Exception:  # a bad image simply gets no preview
                continue
            self.preview.emit(str(path), png)
        # Stopped via stop(): release the flag so a later add can restart us.
        with self._lock:
            self._running = False


class _ImageList(QListWidget):
    """Image list that reports drag reordering and accepts dropped files.

    ``QListWidget``'s ``InternalMove`` does not consistently emit the model's
    ``rowsMoved`` signal, so mark the order as manual from the drop itself.
    """

    order_changed = Signal()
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
                Path(url.toLocalFile()) for url in event.mimeData().urls() if url.isLocalFile()
            ]
            event.acceptProposedAction()
            if paths:
                self.files_dropped.emit(paths)
            return
        super().dropEvent(event)
        self.order_changed.emit()

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        if self.count() == 0:
            paint_empty_list_hint(self.viewport(), "Drop images here or click Add images… to begin")


class ImagesPanel(JobPanel):
    """List of images plus page/output options and one cancellable job."""

    def __init__(self, settings: Settings | None = None, parent=None) -> None:
        super().__init__(parent)
        self._settings = settings if settings is not None else Settings()
        self._manual_order = False
        self._items: dict[str, QListWidgetItem] = {}
        self._placeholder = QPixmap(_ICON_SIZE)
        self._placeholder.fill(QColor("#dfe5ec"))

        self._layout.addWidget(QLabel("Images to convert, in page order (drag to reorder):"))
        self.file_list = _ImageList()
        self.file_list.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.file_list.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.file_list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.file_list.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.file_list.setIconSize(_ICON_SIZE)
        self.file_list.setMinimumHeight(_ICON_SIZE.height() + 60)
        self.file_list.order_changed.connect(self._on_rows_moved)
        self.file_list.files_dropped.connect(self._add_dropped)
        self.file_list.model().rowsMoved.connect(lambda *args: self._on_rows_moved())
        self._layout.addWidget(self.file_list, 1)

        buttons = QHBoxLayout()
        self.add_button = QPushButton("Add images…")
        self.add_button.clicked.connect(self._add_files)
        self.folder_button = QPushButton("Add folder…")
        self.folder_button.clicked.connect(self._add_folder)
        self.remove_button = QPushButton("Remove")
        self.remove_button.clicked.connect(self._remove_selected)
        self.clear_button = QPushButton("Clear")
        self.clear_button.clicked.connect(self._clear)
        for button in (
            self.add_button,
            self.folder_button,
            self.remove_button,
            self.clear_button,
        ):
            buttons.addWidget(button)
        buttons.addStretch(1)
        self._layout.addLayout(buttons)

        options = QHBoxLayout()
        self.page_size_combo = QComboBox()
        for label, value in (
            ("Fit to image", PageSize.FIT),
            ("A4", PageSize.A4),
            ("Letter", PageSize.LETTER),
        ):
            self.page_size_combo.addItem(label, value.value)
        self.page_size_combo.currentIndexChanged.connect(self._page_size_changed)
        self.orientation_combo = QComboBox()
        for label, value in (
            ("Auto", PageOrientation.AUTO),
            ("Portrait", PageOrientation.PORTRAIT),
            ("Landscape", PageOrientation.LANDSCAPE),
        ):
            self.orientation_combo.addItem(label, value.value)
        self.fit_combo = QComboBox()
        for label, value in (
            ("Fit", FitMode.FIT),
            ("Fill", FitMode.FILL),
            ("Stretch", FitMode.STRETCH),
        ):
            self.fit_combo.addItem(label, value.value)
        self.margin_spin = QDoubleSpinBox()
        self.margin_spin.setRange(0, 50)
        self.margin_spin.setDecimals(1)
        self.margin_spin.setSuffix(" mm")
        for label, widget in (
            ("Page size", self.page_size_combo),
            ("Orientation", self.orientation_combo),
            ("Fit mode", self.fit_combo),
            ("Margin", self.margin_spin),
        ):
            column = QVBoxLayout()
            column.addWidget(QLabel(label))
            column.addWidget(widget)
            options.addLayout(column)
        self._layout.addLayout(options)

        output_row = QHBoxLayout()
        self.output_mode_combo = QComboBox()
        self.output_mode_combo.addItem("One combined PDF", _COMBINED)
        self.output_mode_combo.addItem("One PDF per image", _PER_IMAGE)
        self.output_mode_combo.currentIndexChanged.connect(self._output_mode_changed)
        output_row.addWidget(QLabel("Output:"))
        output_row.addWidget(self.output_mode_combo)
        self.combined_picker = PathPicker("Images PDF output", mode="save")
        self.folder_picker = PathPicker("Images output folder", mode="folder")
        self.combined_picker.changed.connect(self._refresh_run_enabled)
        self.folder_picker.changed.connect(self._refresh_run_enabled)
        output_row.addWidget(self.combined_picker, 2)
        output_row.addWidget(self.folder_picker, 2)
        self._layout.addLayout(output_row)

        self.status_label.setText("Add images, then choose where to save the PDF.")
        self.run_button.setText("Convert")
        self.add_job_row()
        self._preview_loader = _PreviewLoader(self)
        self._preview_loader.preview.connect(self._on_preview)
        self._page_size_changed()
        self._output_mode_changed()
        self._refresh_run_enabled()

    # -- file list -----------------------------------------------------

    def add_files(self, paths: Sequence[Path]) -> int:
        """Append supported images in natural order unless the user reordered."""
        supported = [
            Path(path) for path in paths if Path(path).suffix.lower() in SUPPORTED_SUFFIXES
        ]
        ordered = supported if self._manual_order else sorted_images(supported)
        for path in ordered:
            item = QListWidgetItem(path.name)
            item.setIcon(QIcon(self._placeholder))
            item.setToolTip(str(path))
            item.setData(Qt.ItemDataRole.UserRole, str(path))
            self.file_list.addItem(item)
            self._items[str(path)] = item
        if ordered:
            self._preview_loader.add(ordered)
            self._set_default_output(ordered[0])
            noun = "image" if len(ordered) == 1 else "images"
            self.status_label.setText(f"Added {len(ordered)} {noun}.")
        self._refresh_run_enabled()
        return len(ordered)

    def add_folder(self, folder: Path) -> int:
        """Add every supported image directly inside ``folder``."""
        paths = [
            path
            for path in Path(folder).iterdir()
            if path.is_file() and path.suffix.lower() in SUPPORTED_SUFFIXES
        ]
        return self.add_files(paths)

    def _add_dropped(self, paths: list[Path]) -> None:
        """Handle image files or folders dropped from the file manager."""
        files: list[Path] = []
        for path in paths:
            if path.is_dir():
                self.add_folder(path)
            elif path.is_file():
                files.append(path)
        if files:
            self.add_files(files)

    def ordered_paths(self) -> list[Path]:
        return [
            Path(self.file_list.item(row).data(Qt.ItemDataRole.UserRole))
            for row in range(self.file_list.count())
        ]

    def _add_files(self) -> None:
        filenames, _ = QFileDialog.getOpenFileNames(self, "Add images", "", IMAGE_FILTER)
        if filenames:
            self.add_files([Path(name) for name in filenames])

    def _add_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Add a folder of images")
        if folder:
            self.add_folder(Path(folder))

    def _remove_selected(self) -> None:
        for item in self.file_list.selectedItems():
            self._items.pop(str(item.data(Qt.ItemDataRole.UserRole)), None)
            self.file_list.takeItem(self.file_list.row(item))
        self._refresh_run_enabled()

    def _clear(self) -> None:
        self.file_list.clear()
        self._items.clear()
        self._manual_order = False
        self._refresh_run_enabled()

    def _on_rows_moved(self) -> None:
        self._manual_order = True
        self._refresh_run_enabled()

    def _on_preview(self, path: str, png: bytes) -> None:
        item = self._items.get(path)
        if item is None:
            return
        pixmap = QPixmap()
        if pixmap.loadFromData(png, "PNG"):
            item.setIcon(QIcon(pixmap))

    def _set_default_output(self, source: Path) -> None:
        folder = preferred_output_folder(self._settings, source)
        if not self.combined_picker.path:
            self.combined_picker.set_path(folder / "images.pdf")
        if not self.folder_picker.path:
            self.folder_picker.set_path(folder)

    # -- options -------------------------------------------------------

    def _page_size_changed(self) -> None:
        fixed = self.page_size_combo.currentData() != PageSize.FIT.value
        self.orientation_combo.setEnabled(fixed)
        self.fit_combo.setEnabled(fixed)
        self.margin_spin.setEnabled(fixed)

    def _output_mode_changed(self) -> None:
        per_image = self.output_mode_combo.currentData() == _PER_IMAGE
        self.combined_picker.setVisible(not per_image)
        self.folder_picker.setVisible(per_image)
        self._refresh_run_enabled()

    def _options(self) -> ImageOptions:
        per_image = self.output_mode_combo.currentData() == _PER_IMAGE
        return ImageOptions(
            page_size=PageSize(self.page_size_combo.currentData()),
            orientation=PageOrientation(self.orientation_combo.currentData()),
            margin_mm=self.margin_spin.value(),
            fit_mode=FitMode(self.fit_combo.currentData()),
            one_pdf_per_image=per_image,
            output_dir=self.folder_picker.path if per_image else None,
        )

    # -- running -------------------------------------------------------

    def _run_clicked(self) -> None:
        self._start(overwrite=False)

    def _start(self, *, overwrite: bool) -> None:
        paths = self.ordered_paths()
        if not paths:
            QMessageBox.information(self, "Nothing to convert", "Add at least one image first.")
            return
        options = self._options()
        target = self.folder_picker.path if options.one_pdf_per_image else self.combined_picker.path
        if target is None:
            QMessageBox.information(self, "Choose an output", "Choose where to save the PDF.")
            return
        if not options.one_pdf_per_image and target.suffix.lower() != ".pdf":
            target = target.with_name(f"{target.name}.pdf")
            self.combined_picker.set_path(target)

        def job(progress, cancelled):
            return images_to_pdf(
                paths,
                None if options.one_pdf_per_image else target,
                options,
                overwrite=overwrite,
                progress=progress,
                cancelled=cancelled,
            )

        self.start_job(job)

    def _handle_failure(self, error: object) -> None:
        if isinstance(error, OutputExistsError):
            if self._confirm_replace():
                self._start(overwrite=True)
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
        assert isinstance(result, ImageConversionResult)
        if result.outputs and self._options().one_pdf_per_image:
            text = f"Wrote {result.converted} PDFs."
        elif result.outputs:
            text = f"Wrote {result.outputs[0].name} from {result.converted} images."
        else:
            text = "Nothing was written."
        if result.failed:
            names = ", ".join(item.path.name for item in result.failed)
            text += f" Skipped {result.skipped}: {names}"
        folder = result.outputs[0].parent if result.outputs else Path.cwd()
        self._show_result(text, folder)

    # -- state and shutdown --------------------------------------------

    def _set_editing_enabled(self, enabled: bool) -> None:
        for widget in (
            self.file_list,
            self.add_button,
            self.folder_button,
            self.remove_button,
            self.clear_button,
            self.page_size_combo,
            self.orientation_combo,
            self.fit_combo,
            self.margin_spin,
            self.output_mode_combo,
            self.combined_picker,
            self.folder_picker,
        ):
            widget.setEnabled(enabled)
        if enabled:
            self._page_size_changed()

    def _refresh_run_enabled(self) -> None:
        if self.is_busy:
            return
        per_image = self._options().one_pdf_per_image
        target = self.folder_picker.path if per_image else self.combined_picker.path
        self.run_button.setEnabled(self.file_list.count() > 0 and target is not None)

    def shutdown(self) -> None:
        self._preview_loader.stop()
        super().shutdown()
