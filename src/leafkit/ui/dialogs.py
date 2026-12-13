"""Settings dialog: theme, default output folder, and default preset."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from leafkit.core.compress import CompressionPreset
from leafkit.ui.settings import Settings, Theme
from leafkit.ui.widgets import PRESET_LABELS, PathPicker

_THEME_LABELS = {
    Theme.SYSTEM.value: "Follow system",
    Theme.LIGHT.value: "Light",
    Theme.DARK.value: "Dark",
}


class SettingsDialog(QDialog):
    """Edit the preferences persisted by :class:`~leafkit.ui.settings.Settings`.

    The dialog only writes to the settings when accepted, so Cancel always
    leaves the current configuration untouched.
    """

    def __init__(self, settings: Settings, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.settings = settings
        self.setWindowTitle("Settings")
        self.setModal(True)
        self.setMinimumWidth(520)

        layout = QVBoxLayout(self)
        layout.setSpacing(12)

        heading = QLabel("Settings")
        heading.setProperty("role", "heading")
        layout.addWidget(heading)
        privacy = QLabel(
            "These settings stay on this computer. LeafKit never connects to the internet."
        )
        privacy.setProperty("muted", "true")
        privacy.setWordWrap(True)
        layout.addWidget(privacy)

        form = QFormLayout()
        form.setSpacing(10)

        self.theme_combo = QComboBox()
        for theme in Theme:
            self.theme_combo.addItem(_THEME_LABELS[theme.value], theme.value)
        form.addRow("Theme:", self.theme_combo)

        folder_widget = QWidget()
        folder_row = QHBoxLayout(folder_widget)
        folder_row.setContentsMargins(0, 0, 0, 0)
        self.output_folder_picker = PathPicker(
            "Default output folder",
            mode="folder",
            placeholder="Leave empty to save next to the input file",
        )
        self.clear_folder_button = QPushButton("Clear")
        self.clear_folder_button.clicked.connect(lambda: self.output_folder_picker.set_path(None))
        folder_row.addWidget(self.output_folder_picker, 1)
        folder_row.addWidget(self.clear_folder_button)
        form.addRow("Default output folder:", folder_widget)

        self.preset_combo = QComboBox()
        for preset in CompressionPreset:
            self.preset_combo.addItem(PRESET_LABELS[preset.value], preset.value)
        form.addRow("Default compression preset:", self.preset_combo)
        layout.addLayout(form)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.buttons = buttons

        self._load()

    # -- state ---------------------------------------------------------

    def _load(self) -> None:
        self._select(self.theme_combo, self.settings.theme.value)
        self._select(self.preset_combo, self.settings.default_compression_preset.value)
        self.output_folder_picker.set_path(self.settings.default_output_folder)

    @staticmethod
    def _select(combo: QComboBox, value: str) -> None:
        index = combo.findData(value)
        combo.setCurrentIndex(index if index >= 0 else 0)

    def accept(self) -> None:
        self.settings.theme = Theme(str(self.theme_combo.currentData()))
        self.settings.default_output_folder = self.output_folder_picker.path
        self.settings.default_compression_preset = CompressionPreset(
            str(self.preset_combo.currentData())
        )
        self.settings.sync()
        super().accept()
