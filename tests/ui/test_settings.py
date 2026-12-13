"""Tests for local settings and the light/dark theme."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSettings
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QApplication

from leafkit.core.compress import CompressionPreset
from leafkit.ui.settings import MAX_RECENT_FILES, Settings, Theme
from leafkit.ui.theme import apply_theme, resolve_theme, stylesheet

# -- settings ---------------------------------------------------------------


def test_defaults_are_sensible(settings: Settings) -> None:
    assert settings.theme is Theme.SYSTEM
    assert settings.default_output_folder is None
    assert settings.default_compression_preset is CompressionPreset.BALANCED
    assert settings.recent_files == []


def test_values_survive_a_reload(tmp_path: Path) -> None:
    path = tmp_path / "prefs.ini"
    folder = tmp_path / "output"
    folder.mkdir()

    settings = Settings(QSettings(str(path), QSettings.Format.IniFormat))
    settings.theme = Theme.DARK
    settings.default_output_folder = folder
    settings.default_compression_preset = CompressionPreset.STRONG
    settings.sync()

    reloaded = Settings(QSettings(str(path), QSettings.Format.IniFormat))
    assert reloaded.theme is Theme.DARK
    assert reloaded.default_output_folder == folder
    assert reloaded.default_compression_preset is CompressionPreset.STRONG


def test_unknown_stored_theme_falls_back_to_system(tmp_path: Path) -> None:
    backend = QSettings(str(tmp_path / "prefs.ini"), QSettings.Format.IniFormat)
    backend.setValue("appearance/theme", "neon")
    assert Settings(backend).theme is Theme.SYSTEM


def test_recent_files_are_newest_first_unique_and_capped(
    settings: Settings, tmp_path: Path
) -> None:
    pdfs = [tmp_path / f"file-{index}.pdf" for index in range(MAX_RECENT_FILES + 3)]

    for pdf in pdfs:
        settings.add_recent_file(pdf)

    recent = settings.recent_files
    assert len(recent) == MAX_RECENT_FILES
    assert recent[0] == pdfs[-1].resolve()

    settings.add_recent_file(pdfs[-2])
    assert settings.recent_files[0] == pdfs[-2].resolve()
    assert settings.recent_files.count(pdfs[-2].resolve()) == 1


def test_recent_files_can_be_removed_and_cleared(settings: Settings, tmp_path: Path) -> None:
    first = tmp_path / "first.pdf"
    second = tmp_path / "second.pdf"
    settings.add_recent_file(first)
    settings.add_recent_file(second)

    settings.remove_recent_file(first)
    assert settings.recent_files == [second.resolve()]

    settings.clear_recent_files()
    assert settings.recent_files == []


# -- theme ------------------------------------------------------------------


def test_stylesheet_replaces_every_color_token() -> None:
    for theme in (Theme.LIGHT, Theme.DARK):
        css = stylesheet(theme)
        assert len(css) > 1000
        assert "%WINDOW%" not in css
        assert "%BORDER%" not in css
        assert "#" in css


def test_light_and_dark_stylesheets_differ() -> None:
    assert stylesheet(Theme.LIGHT) != stylesheet(Theme.DARK)


def test_system_theme_resolves_to_light_or_dark(qtbot) -> None:
    assert resolve_theme(Theme.SYSTEM) in (Theme.LIGHT, Theme.DARK)


def test_apply_theme_sets_palette_and_stylesheet(qtbot) -> None:
    app = QApplication.instance()
    old_style = app.styleSheet()
    old_palette = app.palette()
    try:
        actual = apply_theme(app, Theme.DARK)

        assert actual is Theme.DARK
        assert app.styleSheet() == stylesheet(Theme.DARK)
        assert app.palette().color(QPalette.ColorRole.Window).name() == "#14181d"
    finally:
        app.setStyleSheet(old_style)
        app.setPalette(old_palette)
