"""Tests for icons, empty states, defaults, recent files, and settings wiring."""

from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QMessageBox

from leafkit.core.compress import CompressionPreset
from leafkit.ui.compress_panel import CompressPanel
from leafkit.ui.dialogs import SettingsDialog
from leafkit.ui.main_window import MainWindow
from leafkit.ui.merge_panel import MergePanel
from leafkit.ui.settings import Settings, Theme
from leafkit.ui.split_panel import SplitPanel
from leafkit.ui.theme import stylesheet
from leafkit.ui.thumbnail_view import EMPTY_STATE_TITLE


def _menu_texts(window: MainWindow) -> list[str]:
    return [action.text().replace("&&", "&") for action in window.recent_menu.actions()]


def test_window_has_the_application_icon(qtbot) -> None:
    window = MainWindow()
    qtbot.addWidget(window)
    assert not window.windowIcon().isNull()
    window.close()


def test_empty_state_invites_a_drop_or_open(qtbot) -> None:
    window = MainWindow()
    qtbot.addWidget(window)
    window.show()

    assert window.view.empty_state_text == EMPTY_STATE_TITLE
    assert window.statusBar().currentMessage() == EMPTY_STATE_TITLE
    window.close()


def test_opening_a_pdf_fills_the_recent_menu(qtbot, settings: Settings, small_pdf: Path) -> None:
    window = MainWindow(settings)
    qtbot.addWidget(window)
    window.show()

    window.open_pdf(small_pdf)

    assert settings.recent_files[0] == small_pdf.resolve()
    assert small_pdf.name in _menu_texts(window)
    window.close()


def test_recent_files_survive_a_restart(qtbot, settings: Settings, small_pdf: Path) -> None:
    first = MainWindow(settings)
    qtbot.addWidget(first)
    first.open_pdf(small_pdf)
    first.close()

    second = MainWindow(settings)
    qtbot.addWidget(second)
    assert small_pdf.name in _menu_texts(second)
    second.close()


def test_missing_recent_file_is_removed(
    qtbot, settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    missing = tmp_path / "gone.pdf"
    settings.add_recent_file(missing)
    messages: list[str] = []

    def fake_information(*args: object, **kwargs: object) -> QMessageBox.StandardButton:
        messages.append(str(args[2]))
        return QMessageBox.StandardButton.Ok

    monkeypatch.setattr(QMessageBox, "information", staticmethod(fake_information))
    window = MainWindow(settings)
    qtbot.addWidget(window)

    window.open_recent(missing)

    assert settings.recent_files == []
    assert messages and "no longer available" in messages[0]
    assert "No recent files" in _menu_texts(window)
    window.close()


def test_clear_recent_files_from_the_menu(qtbot, settings: Settings, small_pdf: Path) -> None:
    window = MainWindow(settings)
    qtbot.addWidget(window)
    window.open_pdf(small_pdf)

    clear = next(
        action for action in window.recent_menu.actions() if action.text() == "Clear Recent Files"
    )
    clear.trigger()

    assert settings.recent_files == []
    assert _menu_texts(window) == ["No recent files"]
    assert not window.recent_menu.actions()[0].isEnabled()
    window.close()


def test_default_output_folder_and_preset_are_used(
    qtbot, settings: Settings, small_pdf: Path, tmp_path: Path
) -> None:
    folder = tmp_path / "output"
    folder.mkdir()
    settings.default_output_folder = folder
    settings.default_compression_preset = CompressionPreset.STRONG

    merge = MergePanel(settings)
    qtbot.addWidget(merge)
    merge.add_files([small_pdf])
    assert merge.output_picker.path == folder / "merged.pdf"
    merge.shutdown()

    split = SplitPanel(settings)
    qtbot.addWidget(split)
    split.input_picker.set_path(small_pdf)
    assert split.output_picker.path == folder / f"{small_pdf.stem}_parts"
    split.shutdown()

    compress = CompressPanel(settings)
    qtbot.addWidget(compress)
    compress.input_picker.set_path(small_pdf)
    assert compress.output_picker.path == folder / f"{small_pdf.stem}_compressed.pdf"
    assert compress.preset is CompressionPreset.STRONG
    compress.shutdown()


def test_save_as_suggests_the_default_output_folder(
    qtbot, settings: Settings, small_pdf: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "output"
    folder.mkdir()
    settings.default_output_folder = folder
    starts: list[str] = []

    def fake_save(*args: object, **kwargs: object) -> tuple[str, str]:
        starts.append(str(args[2]))
        return ("", "")

    monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(fake_save))
    window = MainWindow(settings)
    qtbot.addWidget(window)
    window.open_pdf(small_pdf)

    window.save_as()

    assert starts and starts[0].startswith(str(folder))
    window.close()


def test_accepting_settings_applies_the_theme(
    qtbot, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = QApplication.instance()
    old_style = app.styleSheet()
    old_palette = app.palette()

    def fake_exec(dialog: SettingsDialog) -> QDialog.DialogCode:
        dialog.theme_combo.setCurrentIndex(dialog.theme_combo.findData(Theme.DARK.value))
        dialog.accept()
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(SettingsDialog, "exec", fake_exec)
    window = MainWindow(settings)
    qtbot.addWidget(window)
    try:
        window.open_settings()

        assert settings.theme is Theme.DARK
        assert app.styleSheet() == stylesheet(Theme.DARK)
    finally:
        window.close()
        app.setStyleSheet(old_style)
        app.setPalette(old_palette)


def test_version_is_1_0_0() -> None:
    from leafkit import __version__

    assert __version__ == "1.0.0"


def test_about_dialog_shows_version(qtbot, monkeypatch: pytest.MonkeyPatch) -> None:
    shown: list[tuple[str, str]] = []

    def fake_about(_parent, title: str, text: str) -> None:
        shown.append((title, text))

    monkeypatch.setattr(QMessageBox, "about", staticmethod(fake_about))
    window = MainWindow()
    qtbot.addWidget(window)
    window.open_about()
    window.close()

    assert shown == [
        (shown[0][0], shown[0][1]),
    ]
    assert "LeafKit" in shown[0][0]
    assert "1.0.0" in shown[0][1]


def test_page_switch_fades_and_clears_effect(qtbot) -> None:
    window = MainWindow()
    qtbot.addWidget(window)
    window.show()

    window.sidebar.setCurrentRow(1)
    assert window.pages.currentWidget() is window.merge_panel
    qtbot.waitUntil(lambda: window.merge_panel.graphicsEffect() is None, timeout=1000)
    window.close()


def test_thumbnail_fade_in_completes(qtbot, small_pdf: Path) -> None:
    window = MainWindow()
    qtbot.addWidget(window)
    window.show()
    window.open_pdf(small_pdf)

    qtbot.waitUntil(lambda: window.view._thumbnails.loaded_count > 0, timeout=3000)
    qtbot.waitUntil(lambda: window.view.thumbnail_opacity(0) == 1.0, timeout=1000)
    window.close()
