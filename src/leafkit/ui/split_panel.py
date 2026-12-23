"""Split screen: PDF preview in the center, options sidebar on the right."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from PySide6.QtGui import QDragEnterEvent, QDragMoveEvent, QDropEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from leafkit.core import engine
from leafkit.core.errors import LeafKitError, OutputExistsError
from leafkit.core.pagedoc import PagePlan
from leafkit.core.ranges import parse_page_ranges
from leafkit.ui.job_panel import JobPanel
from leafkit.ui.settings import Settings
from leafkit.ui.thumbnail_view import ThumbnailView, dropped_pdf
from leafkit.ui.widgets import PathPicker, preferred_output_folder

MODE_RANGES = "ranges"
MODE_EVERY_N = "every_n"
MODE_SELECTION = "selection"
MODE_EACH = "each"

OPTIONS_BAR_WIDTH = 280
SPLIT_PREVIEW_WIDTH = 150


def format_page_selection(pages: Sequence[int]) -> str:
    """Format 1-based page numbers into compact range syntax, e.g. ``1-3, 5``."""
    ordered = sorted({int(page) for page in pages if int(page) >= 1})
    if not ordered:
        return ""
    parts: list[str] = []
    start = end = ordered[0]
    for page in ordered[1:]:
        if page == end + 1:
            end = page
        else:
            parts.append(str(start) if start == end else f"{start}-{end}")
            start = end = page
    parts.append(str(start) if start == end else f"{start}-{end}")
    return ", ".join(parts)


class SplitPanel(JobPanel):
    """Preview a PDF, choose a split mode in the right bar, and write parts."""

    def __init__(self, settings: Settings | None = None, parent=None) -> None:
        super().__init__(parent)
        self._settings = settings if settings is not None else Settings()
        self._page_count: int | None = None
        self._loaded_path: Path | None = None
        self._auto_folder: Path | None = None

        self.setAcceptDrops(True)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(0)

        # Center area: lazy page preview with single-click toggle selection.
        self.preview = ThumbnailView(self)
        self.preview.setSelectionMode(QAbstractItemView.SelectionMode.MultiSelection)
        self.preview.setDragEnabled(False)
        self.preview.setDragDropMode(QAbstractItemView.DragDropMode.DropOnly)
        self.preview.setAcceptDrops(True)
        self.preview.viewport().setAcceptDrops(True)
        self.preview.set_thumbnail_width(SPLIT_PREVIEW_WIDTH)
        self.preview.files_dropped.connect(self._on_file_dropped)
        self.preview.selectionModel().selectionChanged.connect(self._selection_changed)

        # Right sidebar: vertically stacked options for the narrower width.
        self.options_bar = QFrame(self)
        self.options_bar.setObjectName("splitOptionsBar")
        self.options_bar.setFixedWidth(OPTIONS_BAR_WIDTH)
        bar_layout = QVBoxLayout(self.options_bar)
        bar_layout.setContentsMargins(14, 14, 14, 14)
        bar_layout.setSpacing(8)

        heading = QLabel("Split options")
        heading.setProperty("role", "heading")
        bar_layout.addWidget(heading)

        bar_layout.addWidget(QLabel("PDF to split:"))
        self.input_picker = PathPicker("Split input", mode="open")
        self.input_picker.changed.connect(self._input_changed)
        bar_layout.addWidget(self.input_picker)

        bar_layout.addWidget(QLabel("Split by:"))
        self.mode_combo = QComboBox()
        self.mode_combo.addItem("Page ranges", MODE_RANGES)
        self.mode_combo.addItem("Every N pages", MODE_EVERY_N)
        self.mode_combo.addItem("Selection", MODE_SELECTION)
        self.mode_combo.addItem("One file per page", MODE_EACH)
        self.mode_combo.currentIndexChanged.connect(self._mode_changed)
        bar_layout.addWidget(self.mode_combo)

        # Page ranges controls.
        self.ranges_widget = QWidget(self.options_bar)
        ranges_layout = QVBoxLayout(self.ranges_widget)
        ranges_layout.setContentsMargins(0, 0, 0, 0)
        ranges_layout.setSpacing(4)
        self.ranges_label = QLabel("Page ranges:")
        self.ranges_edit = QLineEdit()
        self.ranges_edit.setPlaceholderText("e.g. 1-3, 5, 8-end")
        self.ranges_edit.textChanged.connect(self._validate)
        ranges_layout.addWidget(self.ranges_label)
        ranges_layout.addWidget(self.ranges_edit)
        bar_layout.addWidget(self.ranges_widget)

        # Every N pages controls.
        self.every_widget = QWidget(self.options_bar)
        every_layout = QVBoxLayout(self.every_widget)
        every_layout.setContentsMargins(0, 0, 0, 0)
        every_layout.setSpacing(4)
        self.every_label = QLabel("Pages per file:")
        self.every_spin = QSpinBox()
        self.every_spin.setRange(1, 100_000)
        self.every_spin.setValue(2)
        self.every_spin.valueChanged.connect(self._validate)
        every_layout.addWidget(self.every_label)
        every_layout.addWidget(self.every_spin)
        bar_layout.addWidget(self.every_widget)

        # Selection controls.
        self.selection_widget = QWidget(self.options_bar)
        selection_layout = QVBoxLayout(self.selection_widget)
        selection_layout.setContentsMargins(0, 0, 0, 0)
        selection_layout.setSpacing(6)
        self.selection_label = QLabel("Selected pages:")
        self.selection_summary_label = QLabel("Click pages in the preview to select them.")
        self.selection_summary_label.setWordWrap(True)
        self.selection_summary_label.setProperty("muted", "true")
        selection_buttons = QHBoxLayout()
        selection_buttons.setSpacing(6)
        self.select_all_button = QPushButton("Select all")
        self.select_all_button.clicked.connect(self.preview.selectAll)
        self.clear_selection_button = QPushButton("Clear")
        self.clear_selection_button.clicked.connect(self._clear_selection)
        selection_buttons.addWidget(self.select_all_button, 1)
        selection_buttons.addWidget(self.clear_selection_button, 1)
        selection_layout.addWidget(self.selection_label)
        selection_layout.addWidget(self.selection_summary_label)
        selection_layout.addLayout(selection_buttons)
        bar_layout.addWidget(self.selection_widget)

        self.validation_label = QLabel("")
        self.validation_label.setWordWrap(True)
        bar_layout.addWidget(self.validation_label)

        bar_layout.addWidget(QLabel("Output folder:"))
        self.output_picker = PathPicker("Split output folder", mode="folder", stacked=True)
        self.output_picker.changed.connect(self._validate)
        bar_layout.addWidget(self.output_picker)

        bar_layout.addStretch(1)

        # Job controls anchored at the bottom of the right bar.
        self.status_label.setText("Choose a PDF, then pick how it should be split.")
        self.run_button.setText("Split")
        bar_layout.addWidget(self.progress_bar)
        bar_layout.addWidget(self.status_label)
        bar_layout.addWidget(self.open_folder_button)
        action_row = QHBoxLayout()
        action_row.setSpacing(6)
        action_row.addWidget(self.run_button, 1)
        action_row.addWidget(self.cancel_button)
        bar_layout.addLayout(action_row)

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        body.addWidget(self.preview, 1)
        body.addWidget(self.options_bar)
        self._layout.addLayout(body)

        self._mode_changed()

    # -- drag and drop -------------------------------------------------

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if dropped_pdf(event) is not None:
            event.acceptProposedAction()
            return
        super().dragEnterEvent(event)

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:
        if dropped_pdf(event) is not None:
            event.acceptProposedAction()
            return
        super().dragMoveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:
        pdf = dropped_pdf(event)
        if pdf is not None:
            event.acceptProposedAction()
            self.input_picker.set_path(pdf)
            return
        super().dropEvent(event)

    def _on_file_dropped(self, path: str) -> None:
        if not self.is_busy:
            self.input_picker.set_path(path)

    # -- inputs --------------------------------------------------------

    def _input_changed(self) -> None:
        path = self.input_picker.path
        if path is None:
            self._page_count = None
            self._loaded_path = None
            self.preview.clear()
            self._update_selection_summary()
            self._validate()
            return

        if path != self._loaded_path:
            self._page_count = None
            try:
                plan = PagePlan.from_pdf(path)
            except LeafKitError as exc:
                self._loaded_path = None
                self.preview.clear()
                self._update_selection_summary()
                self.validation_label.setText(f"Cannot read this PDF: {exc}")
                self.run_button.setEnabled(False)
                return
            self._loaded_path = path
            self._page_count = plan.page_count
            self.preview.set_plan(plan)
            self._update_selection_summary()

        auto = preferred_output_folder(self._settings, path) / f"{path.stem}_parts"
        current = self.output_picker.path
        if current is None or current == self._auto_folder:
            self._auto_folder = auto
            self.output_picker.set_path(auto)
        if self._page_count is not None:
            self.status_label.setText(f"{path.name} has {self._page_count} pages.")
        self._validate()

    def _mode_changed(self, *_args: object) -> None:
        mode = self.mode
        self.ranges_widget.setVisible(mode == MODE_RANGES)
        self.every_widget.setVisible(mode == MODE_EVERY_N)
        self.selection_widget.setVisible(mode == MODE_SELECTION)
        self._update_selection_summary()
        self._validate()

    @property
    def mode(self) -> str:
        return str(self.mode_combo.currentData())

    def selected_pages(self) -> list[int]:
        """Return the selected 1-based page numbers in ascending order."""
        return [row + 1 for row in self.preview.selected_rows()]

    def _selection_spec(self) -> str:
        return format_page_selection(self.selected_pages())

    def _clear_selection(self) -> None:
        self.preview.selectionModel().clearSelection()

    def _selection_changed(self, *_args: object) -> None:
        if self.selected_pages() and self.mode != MODE_SELECTION:
            index = self.mode_combo.findData(MODE_SELECTION)
            if index >= 0:
                self.mode_combo.setCurrentIndex(index)
                return
        self._update_selection_summary()
        self._validate()

    def _update_selection_summary(self) -> None:
        pages = self.selected_pages()
        if not pages:
            self.selection_summary_label.setText("Click pages in the preview to select them.")
        else:
            plural = "" if len(pages) == 1 else "s"
            spec = format_page_selection(pages)
            self.selection_summary_label.setText(f"{len(pages)} page{plural}: {spec}")
        has_pages = self._page_count is not None and self._page_count > 0
        self.select_all_button.setEnabled(not self.is_busy and has_pages)
        self.clear_selection_button.setEnabled(not self.is_busy and bool(pages))

    # -- validation ----------------------------------------------------

    def _parts(self) -> list[str]:
        """Return a short description of each output part, or raise a core error."""
        count = self._page_count
        if count is None:
            raise ValueError("Choose a PDF to split.")
        if self.mode == MODE_RANGES:
            ranges = parse_page_ranges(self.ranges_edit.text(), count)
            return [page_range.label for page_range in ranges]
        if self.mode == MODE_SELECTION:
            spec = self._selection_spec()
            if not spec:
                raise ValueError("Select at least one page from the preview.")
            ranges = parse_page_ranges(spec, count)
            return [page_range.label for page_range in ranges]
        if self.mode == MODE_EVERY_N:
            step = self.every_spin.value()
            labels: list[str] = []
            for start in range(1, count + 1, step):
                stop = min(start + step - 1, count)
                labels.append(str(start) if stop == start else f"{start}-{stop}")
            return labels
        return [str(number) for number in range(1, count + 1)]

    def _validate(self, *_args: object) -> None:
        if self.is_busy:
            return
        if self._page_count is None:
            self.validation_label.setText("Choose a PDF to split.")
            self.run_button.setEnabled(False)
            return
        try:
            parts = self._parts()
        except LeafKitError as exc:
            self.validation_label.setText(str(exc))
            self.run_button.setEnabled(False)
            return
        except ValueError as exc:
            self.validation_label.setText(str(exc))
            self.run_button.setEnabled(False)
            return
        folder = self.output_picker.path
        if folder is None:
            self.validation_label.setText("Choose an output folder.")
            self.run_button.setEnabled(False)
            return
        plural = "" if len(parts) == 1 else "s"
        self.validation_label.setText(
            f"{len(parts)} file{plural} will be written to {folder.name or folder}."
        )
        self.run_button.setEnabled(True)

    # -- running -------------------------------------------------------

    def _run_clicked(self) -> None:
        self._start_split()

    def _start_split(self, *, overwrite: bool = False) -> None:
        path = self.input_picker.path
        folder = self.output_picker.path
        if path is None or folder is None or self._page_count is None:
            return
        mode = self.mode
        ranges_text = self._selection_spec() if mode == MODE_SELECTION else self.ranges_edit.text()
        step = self.every_spin.value()

        def job(progress, cancelled):
            if mode in (MODE_RANGES, MODE_SELECTION):
                return engine.split(
                    path,
                    folder,
                    ranges_text,
                    overwrite=overwrite,
                    progress=progress,
                    cancelled=cancelled,
                )
            if mode == MODE_EVERY_N:
                return engine.split_every_n_pages(
                    path,
                    folder,
                    step,
                    overwrite=overwrite,
                    progress=progress,
                    cancelled=cancelled,
                )
            return engine.split_every_page(
                path,
                folder,
                overwrite=overwrite,
                progress=progress,
                cancelled=cancelled,
            )

        self.start_job(job)

    def _handle_failure(self, error: object) -> None:
        if isinstance(error, OutputExistsError):
            if self._confirm_replace():
                self._start_split(overwrite=True)
            else:
                self.status_label.setText("Kept the existing files.")
            return
        super()._handle_failure(error)

    def _confirm_replace(self) -> bool:
        answer = QMessageBox.question(
            self,
            "Replace files?",
            "Some split files already exist. Replace them?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return answer == QMessageBox.StandardButton.Yes

    def _handle_success(self, result: object) -> None:
        results = result if isinstance(result, list) else []
        folder = results[0].parent if results else self.output_picker.path
        if folder is None:
            return
        count = len(results)
        self._show_result(
            f"Wrote {count} file{'s' if count != 1 else ''} to {folder.name}.", folder
        )

    # -- state ---------------------------------------------------------

    def _set_editing_enabled(self, enabled: bool) -> None:
        self.input_picker.setEnabled(enabled)
        self.mode_combo.setEnabled(enabled)
        self.ranges_edit.setEnabled(enabled)
        self.every_spin.setEnabled(enabled)
        self.output_picker.setEnabled(enabled)
        self.preview.setEnabled(enabled)
        self._update_selection_summary()

    def _refresh_run_enabled(self) -> None:
        self._validate()

    def apply_settings(self) -> None:
        """Pick up a newly chosen default output folder."""
        self._input_changed()

    def shutdown(self) -> None:
        """Stop the preview render thread and any running split job."""
        self.preview.shutdown()
        super().shutdown()

    def closeEvent(self, event) -> None:
        self.shutdown()
        super().closeEvent(event)
