"""Split screen: ranges, every N pages, or one file per page."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QSpinBox,
)

from leafkit.core import engine
from leafkit.core.errors import LeafKitError, OutputExistsError
from leafkit.core.ranges import parse_page_ranges
from leafkit.ui.job_panel import JobPanel
from leafkit.ui.settings import Settings
from leafkit.ui.widgets import PathPicker, preferred_output_folder

MODE_RANGES = "ranges"
MODE_EVERY_N = "every_n"
MODE_EACH = "each"


class SplitPanel(JobPanel):
    """Choose a PDF, a split mode, and an output folder."""

    def __init__(self, settings: Settings | None = None, parent=None) -> None:
        super().__init__(parent)
        self._settings = settings if settings is not None else Settings()
        self._page_count: int | None = None
        self._auto_folder: Path | None = None

        input_row = QHBoxLayout()
        input_row.addWidget(QLabel("PDF to split:"))
        self.input_picker = PathPicker("Split input", mode="open")
        self.input_picker.changed.connect(self._input_changed)
        input_row.addWidget(self.input_picker, 1)
        self._layout.addLayout(input_row)

        mode_row = QHBoxLayout()
        mode_row.addWidget(QLabel("Split by:"))
        self.mode_combo = QComboBox()
        self.mode_combo.addItem("Page ranges", MODE_RANGES)
        self.mode_combo.addItem("Every N pages", MODE_EVERY_N)
        self.mode_combo.addItem("One file per page", MODE_EACH)
        self.mode_combo.currentIndexChanged.connect(self._mode_changed)
        mode_row.addWidget(self.mode_combo)
        mode_row.addStretch(1)
        self._layout.addLayout(mode_row)

        self.ranges_row = QHBoxLayout()
        self.ranges_label = QLabel("Page ranges:")
        self.ranges_edit = QLineEdit()
        self.ranges_edit.setPlaceholderText("e.g. 1-3, 5, 8-end")
        self.ranges_edit.textChanged.connect(self._validate)
        self.ranges_row.addWidget(self.ranges_label)
        self.ranges_row.addWidget(self.ranges_edit, 1)
        self._layout.addLayout(self.ranges_row)

        self.every_row = QHBoxLayout()
        self.every_label = QLabel("Pages per file:")
        self.every_spin = QSpinBox()
        self.every_spin.setRange(1, 100_000)
        self.every_spin.setValue(2)
        self.every_spin.valueChanged.connect(self._validate)
        self.every_row.addWidget(self.every_label)
        self.every_row.addWidget(self.every_spin)
        self.every_row.addStretch(1)
        self._layout.addLayout(self.every_row)

        self.validation_label = QLabel("")
        self.validation_label.setWordWrap(True)
        self._layout.addWidget(self.validation_label)

        output_row = QHBoxLayout()
        output_row.addWidget(QLabel("Output folder:"))
        self.output_picker = PathPicker("Split output folder", mode="folder")
        self.output_picker.changed.connect(self._validate)
        output_row.addWidget(self.output_picker, 1)
        self._layout.addLayout(output_row)
        self._layout.addStretch(1)

        self.status_label.setText("Choose a PDF, then pick how it should be split.")
        self.run_button.setText("Split")
        self.add_job_row()
        self._mode_changed()

    # -- inputs --------------------------------------------------------

    def _input_changed(self) -> None:
        path = self.input_picker.path
        self._page_count = None
        if path is not None:
            try:
                self._page_count = engine.page_count(path)
            except LeafKitError as exc:
                self.validation_label.setText(f"Cannot read this PDF: {exc}")
                self.run_button.setEnabled(False)
                return
            auto = preferred_output_folder(self._settings, path) / f"{path.stem}_parts"
            current = self.output_picker.path
            if current is None or current == self._auto_folder:
                self._auto_folder = auto
                self.output_picker.set_path(auto)
            self.status_label.setText(f"{path.name} has {self._page_count} pages.")
        self._validate()

    def _mode_changed(self, *_args: object) -> None:
        mode = self.mode
        show_ranges = mode == MODE_RANGES
        show_every = mode == MODE_EVERY_N
        for widget in (self.ranges_label, self.ranges_edit):
            widget.setVisible(show_ranges)
        for widget in (self.every_label, self.every_spin):
            widget.setVisible(show_every)
        self._validate()

    @property
    def mode(self) -> str:
        return str(self.mode_combo.currentData())

    # -- validation ----------------------------------------------------

    def _parts(self) -> list[str]:
        """Return a short description of each output part, or raise a core error."""
        count = self._page_count
        if count is None:
            raise ValueError("Choose a PDF to split.")
        if self.mode == MODE_RANGES:
            ranges = parse_page_ranges(self.ranges_edit.text(), count)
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
        ranges_text = self.ranges_edit.text()
        step = self.every_spin.value()

        def job(progress, cancelled):
            if mode == MODE_RANGES:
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

    def _refresh_run_enabled(self) -> None:
        self._validate()

    def apply_settings(self) -> None:
        """Pick up a newly chosen default output folder."""
        self._input_changed()
