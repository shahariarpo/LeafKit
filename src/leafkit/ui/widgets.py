"""Small reusable widgets and helpers for the tool screens."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QFileDialog,
    QHBoxLayout,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from leafkit.core.compress import CompressionPreset
from leafkit.ui.settings import Settings

PDF_FILTER = "PDF files (*.pdf);;All files (*)"

PRESET_LABELS = {
    CompressionPreset.LIGHT.value: "Light — best quality, smaller saving",
    CompressionPreset.BALANCED.value: "Balanced — recommended",
    CompressionPreset.STRONG.value: "Strong — smallest file",
}


def format_size(size: int) -> str:
    """Format a byte count for display, e.g. ``1.4 MB``."""
    value = float(max(0, size))
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            if unit == "B":
                return f"{int(value)} B"
            return f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} GB"


def preferred_output_folder(settings: Settings, source: Path) -> Path:
    """The configured default output folder, or the input file's folder."""
    folder = settings.default_output_folder
    return folder if folder is not None else Path(source).parent


class PathPicker(QWidget):
    """A read/write path field with a Browse button.

    ``mode`` selects the dialog: ``"open"`` for input PDFs, ``"save"`` for an
    output file, and ``"folder"`` for an output directory.
    """

    changed = Signal()

    def __init__(
        self,
        title: str,
        *,
        mode: str = "open",
        placeholder: str = "",
        stacked: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._title = title
        self._mode = mode
        self.line_edit = QLineEdit()
        self.line_edit.setClearButtonEnabled(True)
        self.line_edit.setPlaceholderText(placeholder)
        self.line_edit.textChanged.connect(self.changed)
        self.browse_button = QPushButton("Browse…")
        self.browse_button.clicked.connect(self._browse)
        layout: QHBoxLayout | QVBoxLayout = QVBoxLayout(self) if stacked else QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        if stacked:
            layout.setSpacing(6)
            layout.addWidget(self.line_edit)
            layout.addWidget(self.browse_button)
        else:
            layout.addWidget(self.line_edit, 1)
            layout.addWidget(self.browse_button)

    @property
    def path(self) -> Path | None:
        text = self.line_edit.text().strip()
        return Path(text) if text else None

    def set_path(self, path: Path | str | None) -> None:
        self.line_edit.setText("" if path is None else str(path))

    def _browse(self) -> None:
        start = str(self.path) if self.path is not None else ""
        if self._mode == "folder":
            chosen = QFileDialog.getExistingDirectory(self, self._title, start)
        elif self._mode == "save":
            chosen, _ = QFileDialog.getSaveFileName(self, self._title, start, PDF_FILTER)
        else:
            chosen, _ = QFileDialog.getOpenFileName(self, self._title, start, PDF_FILTER)
        if chosen:
            self.set_path(chosen)
