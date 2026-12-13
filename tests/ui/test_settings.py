"""Tests for local settings and the light/dark/system themes."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSettings
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication

from leafkit.core.compress import CompressionPreset
from leafkit.ui.settings import MAX_RECENT_FILES, Settings, Theme
from leafkit.ui.theme import (
    apply_theme,
    capture_native_palette,
    contrast_ratio,
    resolve_theme,
    stylesheet,
    system_colors,
    watch_system_theme,
)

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


# -- system theme -----------------------------------------------------------


def _desktop_palette() -> QPalette:
    """A dark Catppuccin-like desktop palette, including a distinct accent."""
    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Window, QColor("#181825"))
    palette.setColor(QPalette.ColorRole.WindowText, QColor("#cdd6f4"))
    palette.setColor(QPalette.ColorRole.Text, QColor("#cdd6f4"))
    palette.setColor(QPalette.ColorRole.Base, QColor("#1e1e2e"))
    palette.setColor(QPalette.ColorRole.AlternateBase, QColor("#11111b"))
    palette.setColor(QPalette.ColorRole.Highlight, QColor("#f5e0dc"))
    if hasattr(QPalette.ColorRole, "Accent"):
        palette.setColor(QPalette.ColorRole.Accent, QColor("#308cc6"))
    return palette


def test_system_colors_follow_the_desktop_palette() -> None:
    tokens = system_colors(_desktop_palette())

    assert tokens["WINDOW"] == "#181825"
    assert tokens["BASE"] == "#1e1e2e"
    assert tokens["TEXT"] == "#cdd6f4"
    assert tokens["ALT"] == "#11111b"
    assert tokens["ACCENT"] == "#308cc6"


def test_system_colors_keep_text_readable() -> None:
    tokens = system_colors(_desktop_palette())

    text = QColor(tokens["TEXT"])
    for background in ("WINDOW", "BASE"):
        assert contrast_ratio(text, QColor(tokens[background])) >= 4.5
    assert contrast_ratio(QColor(tokens["MUTED"]), QColor(tokens["WINDOW"])) >= 3.0
    assert contrast_ratio(QColor(tokens["ON_ACCENT"]), QColor(tokens["ACCENT"])) >= 4.5
    assert contrast_ratio(QColor(tokens["SELECTION_TEXT"]), QColor(tokens["SELECTION"])) >= 4.5


def test_system_borders_are_subtle() -> None:
    tokens = system_colors(_desktop_palette())
    border = QColor(tokens["BORDER"])
    window = QColor(tokens["WINDOW"])
    text = QColor(tokens["TEXT"])

    assert contrast_ratio(border, window) < 2.0
    assert contrast_ratio(border, window) < contrast_ratio(text, window)


def test_system_uses_the_desktop_accent_not_highlight() -> None:
    palette = _desktop_palette()
    tokens = system_colors(palette)

    assert tokens["ACCENT"] != palette.color(QPalette.ColorRole.Highlight).name()


def test_system_stylesheet_uses_the_desktop_palette(qtbot) -> None:
    app = QApplication.instance()
    old_style = app.styleSheet()
    old_palette = app.palette()
    try:
        capture_native_palette(_desktop_palette())
        apply_theme(app, Theme.SYSTEM)

        css = app.styleSheet()
        assert "#181825" in css
        assert "#308cc6" in css
        assert "%WINDOW%" not in css
        assert app.palette().color(QPalette.ColorRole.Window).name() == "#181825"
    finally:
        app.setStyleSheet(old_style)
        app.setPalette(old_palette)


def test_switching_back_to_system_restores_desktop_colors(qtbot) -> None:
    app = QApplication.instance()
    old_style = app.styleSheet()
    old_palette = app.palette()
    try:
        capture_native_palette(_desktop_palette())
        apply_theme(app, Theme.DARK)
        assert app.palette().color(QPalette.ColorRole.Window).name() == "#14181d"

        apply_theme(app, Theme.SYSTEM)
        assert app.palette().color(QPalette.ColorRole.Window).name() == "#181825"
    finally:
        app.setStyleSheet(old_style)
        app.setPalette(old_palette)


def test_watcher_reapplies_theme_when_the_desktop_palette_changes(qtbot) -> None:
    app = QApplication.instance()
    old_style = app.styleSheet()
    old_palette = app.palette()
    watcher = None
    try:
        apply_theme(app, Theme.SYSTEM)
        watcher = watch_system_theme(app, lambda: True)

        changed = QPalette(app.palette())
        changed.setColor(QPalette.ColorRole.Window, QColor("#101418"))
        changed.setColor(QPalette.ColorRole.Base, QColor("#161b21"))
        app.setPalette(changed)

        assert "#101418" in app.styleSheet()
    finally:
        if watcher is not None:
            watcher.stop()
        app.setStyleSheet(old_style)
        app.setPalette(old_palette)
