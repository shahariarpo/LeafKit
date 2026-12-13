"""Light and dark themes: palettes plus the shared QSS stylesheet.

All colors live here and in ``styles.qss``; widgets never hard-code them. The
stylesheet uses ``%TOKEN%`` placeholders that are replaced with the active
palette, so adding a color is a one-line change.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication

from leafkit.ui.settings import Theme

_STYLESHEET_PATH = Path(__file__).with_name("styles.qss")

_PALETTES: dict[str, dict[str, str]] = {
    Theme.LIGHT.value: {
        "WINDOW": "#f5f7f9",
        "BASE": "#ffffff",
        "ALT": "#eef1f4",
        "TEXT": "#1d2733",
        "MUTED": "#64748b",
        "BORDER": "#d6dde5",
        "ACCENT": "#2e7d5b",
        "ACCENT_HOVER": "#256b4d",
        "ON_ACCENT": "#ffffff",
        "SELECTION": "#d9f2e6",
        "SELECTION_TEXT": "#14532d",
    },
    Theme.DARK.value: {
        "WINDOW": "#14181d",
        "BASE": "#1c2229",
        "ALT": "#242c35",
        "TEXT": "#e7ecf1",
        "MUTED": "#98a4b3",
        "BORDER": "#333d48",
        "ACCENT": "#3fa877",
        "ACCENT_HOVER": "#4fbd8a",
        "ON_ACCENT": "#0b1a13",
        "SELECTION": "#234536",
        "SELECTION_TEXT": "#d6f5e6",
    },
}


def resolve_theme(theme: Theme, app: QApplication | None = None) -> Theme:
    """Turn ``SYSTEM`` into the concrete light or dark theme."""
    theme = Theme(theme)
    if theme is not Theme.SYSTEM:
        return theme
    app = app if app is not None else QApplication.instance()
    if app is not None:
        scheme = app.styleHints().colorScheme()
        if scheme == Qt.ColorScheme.Dark:
            return Theme.DARK
    return Theme.LIGHT


def stylesheet(theme: Theme, app: QApplication | None = None) -> str:
    """Return the stylesheet for ``theme`` with its colors substituted."""
    colors = _PALETTES[resolve_theme(theme, app).value]
    css = _STYLESHEET_PATH.read_text(encoding="utf-8")
    for token, value in colors.items():
        css = css.replace(f"%{token}%", value)
    return css


def apply_theme(app: QApplication, theme: Theme) -> Theme:
    """Apply ``theme`` to ``app`` and return the concrete theme that was used."""
    actual = resolve_theme(theme, app)
    app.setStyle("Fusion")
    app.setPalette(_palette(actual))
    app.setStyleSheet(stylesheet(actual, app))
    return actual


def _palette(theme: Theme) -> QPalette:
    colors = _PALETTES[theme.value]
    window = QColor(colors["WINDOW"])
    base = QColor(colors["BASE"])
    text = QColor(colors["TEXT"])
    muted = QColor(colors["MUTED"])
    accent = QColor(colors["ACCENT"])

    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Window, window)
    palette.setColor(QPalette.ColorRole.WindowText, text)
    palette.setColor(QPalette.ColorRole.Base, base)
    palette.setColor(QPalette.ColorRole.AlternateBase, QColor(colors["ALT"]))
    palette.setColor(QPalette.ColorRole.Text, text)
    palette.setColor(QPalette.ColorRole.Button, base)
    palette.setColor(QPalette.ColorRole.ButtonText, text)
    palette.setColor(QPalette.ColorRole.BrightText, accent)
    palette.setColor(QPalette.ColorRole.Highlight, accent)
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor(colors["ON_ACCENT"]))
    palette.setColor(QPalette.ColorRole.Link, accent)
    palette.setColor(QPalette.ColorRole.PlaceholderText, muted)
    palette.setColor(QPalette.ColorRole.ToolTipBase, base)
    palette.setColor(QPalette.ColorRole.ToolTipText, text)
    for role in (
        QPalette.ColorRole.WindowText,
        QPalette.ColorRole.Text,
        QPalette.ColorRole.ButtonText,
        QPalette.ColorRole.PlaceholderText,
    ):
        palette.setColor(QPalette.ColorGroup.Disabled, role, muted)
    return palette
