"""Tests for the settings dialog."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import QDialogButtonBox

from leafkit.core.compress import CompressionPreset
from leafkit.ui.dialogs import SettingsDialog
from leafkit.ui.settings import Settings, Theme


def test_dialog_shows_the_current_values(qtbot, settings: Settings, tmp_path: Path) -> None:
    folder = tmp_path / "output"
    folder.mkdir()
    settings.theme = Theme.DARK
    settings.default_output_folder = folder
    settings.default_compression_preset = CompressionPreset.STRONG

    dialog = SettingsDialog(settings)
    qtbot.addWidget(dialog)
    dialog.show()

    assert dialog.theme_combo.currentData() == Theme.DARK.value
    assert dialog.output_folder_picker.path == folder
    assert dialog.preset_combo.currentData() == CompressionPreset.STRONG.value


def test_ok_saves_every_choice(qtbot, settings: Settings, tmp_path: Path) -> None:
    folder = tmp_path / "chosen"
    folder.mkdir()
    dialog = SettingsDialog(settings)
    qtbot.addWidget(dialog)
    dialog.show()

    dialog.theme_combo.setCurrentIndex(dialog.theme_combo.findData(Theme.LIGHT.value))
    dialog.output_folder_picker.set_path(folder)
    dialog.preset_combo.setCurrentIndex(dialog.preset_combo.findData("light"))
    ok = dialog.buttons.button(QDialogButtonBox.StandardButton.Ok)
    ok.click()

    assert settings.theme is Theme.LIGHT
    assert settings.default_output_folder == folder
    assert settings.default_compression_preset is CompressionPreset.LIGHT


def test_cancel_leaves_settings_untouched(qtbot, settings: Settings, tmp_path: Path) -> None:
    folder = tmp_path / "chosen"
    folder.mkdir()
    dialog = SettingsDialog(settings)
    qtbot.addWidget(dialog)
    dialog.show()

    dialog.theme_combo.setCurrentIndex(dialog.theme_combo.findData(Theme.DARK.value))
    dialog.output_folder_picker.set_path(folder)
    dialog.preset_combo.setCurrentIndex(dialog.preset_combo.findData("strong"))
    dialog.reject()

    assert settings.theme is Theme.SYSTEM
    assert settings.default_output_folder is None
    assert settings.default_compression_preset is CompressionPreset.BALANCED


def test_clear_button_empties_the_default_folder(qtbot, settings: Settings, tmp_path: Path) -> None:
    folder = tmp_path / "output"
    folder.mkdir()
    settings.default_output_folder = folder
    dialog = SettingsDialog(settings)
    qtbot.addWidget(dialog)
    dialog.show()

    assert dialog.output_folder_picker.path == folder
    dialog.clear_folder_button.click()
    assert dialog.output_folder_picker.path is None
    dialog.accept()
    assert settings.default_output_folder is None
