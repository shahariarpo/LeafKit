"""Small reusable widgets and helpers for the tool screens."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QEasingCurve, QPropertyAnimation, Qt, Signal
from PySide6.QtGui import QPainter, QPalette
from PySide6.QtWidgets import (
    QFileDialog,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLineEdit,
    QPushButton,
    QStackedWidget,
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


def paint_empty_list_hint(viewport: QWidget, text: str) -> None:
    """Paint a centered muted hint inside an empty list viewport."""
    painter = QPainter(viewport)
    try:
        painter.setPen(viewport.palette().color(QPalette.ColorRole.PlaceholderText))
        painter.drawText(
            viewport.rect().adjusted(16, 0, -16, 0),
            Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
            text,
        )
    finally:
        painter.end()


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


class FadeStackedWidget(QStackedWidget):
    """A ``QStackedWidget`` that smoothly fades in newly selected pages."""

    FADE_DURATION_MS = 150

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._fade_anim: QPropertyAnimation | None = None
        self._fade_target: QWidget | None = None
        self.currentChanged.connect(self._animate_current)

    def _animate_current(self, index: int) -> None:
        widget = self.widget(index)
        if widget is None or not self.isVisible():
            return
        self._stop_fade()

        effect = QGraphicsOpacityEffect(widget)
        effect.setOpacity(0.0)
        widget.setGraphicsEffect(effect)

        anim = QPropertyAnimation(effect, b"opacity", self)
        anim.setDuration(self.FADE_DURATION_MS)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        anim.finished.connect(lambda: self._clear_effect(widget))

        self._fade_target = widget
        self._fade_anim = anim
        anim.start()

    def _clear_effect(self, widget: QWidget) -> None:
        if widget.graphicsEffect() is not None:
            widget.setGraphicsEffect(None)
        if self._fade_target is widget:
            self._fade_target = None
            self._fade_anim = None

    def _stop_fade(self) -> None:
        if self._fade_anim is not None:
            self._fade_anim.stop()
            self._fade_anim.deleteLater()
            self._fade_anim = None
        if self._fade_target is not None:
            if self._fade_target.graphicsEffect() is not None:
                self._fade_target.setGraphicsEffect(None)
            self._fade_target = None
