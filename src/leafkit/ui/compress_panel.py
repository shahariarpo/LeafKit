"""Compress screen: pick a preset and write a smaller copy."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtGui import QDragEnterEvent, QDragMoveEvent, QDropEvent
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QMessageBox

from leafkit.core import engine
from leafkit.core.compress import CompressionPreset, CompressionResult, compress
from leafkit.core.errors import LeafKitError, OutputExistsError
from leafkit.ui.job_panel import JobPanel
from leafkit.ui.settings import Settings
from leafkit.ui.thumbnail_view import dropped_pdf
from leafkit.ui.widgets import PRESET_LABELS, PathPicker, format_size, preferred_output_folder


class CompressPanel(JobPanel):
    """Choose an input, a preset, and an output path."""

    def __init__(self, settings: Settings | None = None, parent=None) -> None:
        super().__init__(parent)
        self._settings = settings if settings is not None else Settings()
        self._page_count: int | None = None
        self._original_size: int | None = None
        self._auto_output: Path | None = None

        self.setAcceptDrops(True)

        input_row = QHBoxLayout()
        input_row.addWidget(QLabel("PDF to compress:"))
        self.input_picker = PathPicker("Compress input", mode="open")
        self.input_picker.changed.connect(self._input_changed)
        input_row.addWidget(self.input_picker, 1)
        self._layout.addLayout(input_row)

        preset_row = QHBoxLayout()
        preset_row.addWidget(QLabel("Preset:"))
        self.preset_combo = QComboBox()
        for preset in CompressionPreset:
            self.preset_combo.addItem(PRESET_LABELS[preset.value], preset.value)
        self.set_preset(self._settings.default_compression_preset)
        preset_row.addWidget(self.preset_combo)
        preset_row.addStretch(1)
        self._layout.addLayout(preset_row)

        self.sizes_label = QLabel("Original size: —")
        self._layout.addWidget(self.sizes_label)

        output_row = QHBoxLayout()
        output_row.addWidget(QLabel("Output file:"))
        self.output_picker = PathPicker("Compress output", mode="save")
        self.output_picker.changed.connect(self._refresh_run_enabled)
        output_row.addWidget(self.output_picker, 1)
        self._layout.addLayout(output_row)
        self._layout.addStretch(1)

        self.status_label.setText(
            "Choose a PDF and a preset, then choose where to save the smaller copy."
        )
        self.run_button.setText("Compress")
        self.add_job_row()
        self._refresh_run_enabled()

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
            if not self.is_busy:
                self.input_picker.set_path(pdf)
            return
        super().dropEvent(event)

    # -- inputs --------------------------------------------------------

    @property
    def preset(self) -> CompressionPreset:
        return CompressionPreset(str(self.preset_combo.currentData()))

    def set_preset(self, preset: CompressionPreset) -> None:
        index = self.preset_combo.findData(CompressionPreset(preset).value)
        if index >= 0:
            self.preset_combo.setCurrentIndex(index)

    def _input_changed(self) -> None:
        path = self.input_picker.path
        self._page_count = None
        self._original_size = None
        self.sizes_label.setText("Original size: —")
        if path is not None:
            try:
                self._page_count = engine.page_count(path)
            except LeafKitError as exc:
                self.status_label.setText(f"Cannot read this PDF: {exc}")
                self.sizes_label.setText("Original size: —")
                self.run_button.setEnabled(False)
                return
            self._original_size = path.stat().st_size
            self.sizes_label.setText(f"Original size: {format_size(self._original_size)}")
            auto = preferred_output_folder(self._settings, path) / f"{path.stem}_compressed.pdf"
            current = self.output_picker.path
            if current is None or current == self._auto_output:
                self._auto_output = auto
                self.output_picker.set_path(auto)
            self.status_label.setText(f"{path.name} has {self._page_count} pages.")
        self._refresh_run_enabled()

    # -- running -------------------------------------------------------

    def _run_clicked(self) -> None:
        self._start_compress()

    def _start_compress(self, *, overwrite: bool = False) -> None:
        path = self.input_picker.path
        target = self.output_picker.path
        if path is None or target is None:
            return
        if target.suffix.lower() != ".pdf":
            target = target.with_name(f"{target.name}.pdf")
            self.output_picker.set_path(target)
        preset = self.preset

        def job(progress, cancelled):
            return compress(
                path,
                target,
                preset,
                overwrite=overwrite,
                progress=progress,
                cancelled=cancelled,
            )

        self.start_job(job)

    def _handle_failure(self, error: object) -> None:
        if isinstance(error, OutputExistsError):
            if self._confirm_replace():
                self._start_compress(overwrite=True)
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
        if not isinstance(result, CompressionResult):
            return
        before = format_size(result.original_size)
        after = format_size(result.new_size)
        if result.kept_original:
            self.sizes_label.setText(f"{before} → {after} (no savings; original kept)")
            self.status_label.setText(
                "Compression would not have made the file smaller, so the original was copied."
            )
        else:
            self.sizes_label.setText(f"{before} → {after} ({result.savings_percent}% smaller)")
            self.status_label.setText(f"Saved a smaller copy to {result.output.name}.")
        self._show_result(self.status_label.text(), result.output.parent)

    # -- state ---------------------------------------------------------

    def _set_editing_enabled(self, enabled: bool) -> None:
        self.input_picker.setEnabled(enabled)
        self.preset_combo.setEnabled(enabled)
        self.output_picker.setEnabled(enabled)

    def _refresh_run_enabled(self) -> None:
        if self.is_busy:
            return
        ready = self._page_count is not None and self.output_picker.path is not None
        self.run_button.setEnabled(ready)

    def apply_settings(self) -> None:
        """Pick up a newly chosen default output folder and preset."""
        self.set_preset(self._settings.default_compression_preset)
        self._input_changed()
