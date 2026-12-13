"""Light and dark themes: palettes plus the shared QSS stylesheet.

The Light and Dark choices use curated palettes. The System choice derives its
colors from the desktop's own palette, so it follows the user's accent color and
accessibility settings. All colors live here and in ``styles.qss``; widgets never
hard-code them. The stylesheet uses ``%TOKEN%`` placeholders that are replaced
with the active palette, so adding a color is a one-line change.
"""

from __future__ import annotations

import contextlib
from collections.abc import Callable, Mapping
from pathlib import Path

from PySide6.QtCore import QObject, Qt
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

# The desktop palette captured before LeafKit ever overrides it. Switching back
# to the System theme restores this instead of keeping a curated palette.
_native_palette: QPalette | None = None
_current_theme: Theme | None = None


def capture_native_palette(palette: QPalette) -> None:
    """Remember the desktop palette so the System theme can be restored later."""
    global _native_palette
    _native_palette = QPalette(palette)


def reset_theme_state() -> None:
    """Forget cached palettes (used by embedding apps and by tests)."""
    global _native_palette, _current_theme
    _native_palette = None
    _current_theme = None


def resolve_theme(theme: Theme, app: QApplication | None = None) -> Theme:
    """Turn ``SYSTEM`` into the concrete light or dark theme."""
    theme = Theme(theme)
    if theme is not Theme.SYSTEM:
        return theme
    app = _application(app)
    if app is not None:
        scheme = app.styleHints().colorScheme()
        if scheme == Qt.ColorScheme.Dark:
            return Theme.DARK
        if scheme == Qt.ColorScheme.Light:
            return Theme.LIGHT
        window = _native(app).color(QPalette.ColorRole.Window)
        return Theme.DARK if _is_dark(window) else Theme.LIGHT
    return Theme.LIGHT


def system_colors(palette: QPalette) -> dict[str, str]:
    """Derive the stylesheet tokens from a desktop palette.

    Borders, muted text, and hover tones are computed by blending the palette's
    text and window colors, which keeps contrast sane on unfamiliar themes.
    Accent and selection colors come from the desktop's own accent color.
    """
    window = palette.color(QPalette.ColorRole.Window)
    base = palette.color(QPalette.ColorRole.Base)
    text = palette.color(QPalette.ColorRole.WindowText)
    base_text = palette.color(QPalette.ColorRole.Text)
    if contrast_ratio(base_text, base) > contrast_ratio(text, base):
        text = base_text

    dark = _is_dark(window)
    alternate = palette.color(QPalette.ColorRole.AlternateBase)
    if (
        not alternate.isValid()
        or alternate in (base, window)
        or contrast_ratio(alternate, base) < 1.05
    ):
        alternate = _blend(base, text, 0.06)

    muted = _blend(text, window, 0.45)
    border = _blend(text, window, 0.80)

    accent = _accent_color(palette)
    if contrast_ratio(accent, window) < 1.5:
        accent = _blend(accent, text, 0.35)
    accent_hover = _blend(accent, QColor("#ffffff") if dark else QColor("#000000"), 0.15)
    on_accent = _readable_on(accent)

    selection = _blend(base, accent, 0.30 if dark else 0.20)
    selection_text = text if contrast_ratio(text, selection) >= 4.5 else QColor(on_accent)

    return {
        "WINDOW": window.name(),
        "BASE": base.name(),
        "ALT": alternate.name(),
        "TEXT": text.name(),
        "MUTED": muted.name(),
        "BORDER": border.name(),
        "ACCENT": accent.name(),
        "ACCENT_HOVER": accent_hover.name(),
        "ON_ACCENT": on_accent,
        "SELECTION": selection.name(),
        "SELECTION_TEXT": selection_text.name(),
    }


def stylesheet(theme: Theme, app: QApplication | None = None) -> str:
    """Return the stylesheet for ``theme`` with its colors substituted."""
    theme = Theme(theme)
    if theme is not Theme.SYSTEM:
        return _render(_PALETTES[theme.value])
    app = _application(app)
    if app is None:
        return _render(_PALETTES[Theme.LIGHT.value])
    return _render(system_colors(_native(app)))


def apply_theme(app: QApplication, theme: Theme) -> Theme:
    """Apply ``theme`` to ``app`` and return the concrete theme that was used."""
    global _current_theme
    theme = Theme(theme)

    # Remember the desktop palette before it is first overridden. Re-capture it
    # when leaving the System theme, since it may have changed in the meantime.
    _native(app)
    if theme is not Theme.SYSTEM and _current_theme is Theme.SYSTEM:
        capture_native_palette(app.palette())

    if app.style().objectName().lower() != "fusion":
        app.setStyle("Fusion")

    if theme is Theme.SYSTEM:
        palette = _native(app)
        if app.palette() != palette:
            app.setPalette(palette)
        app.setStyleSheet(_render(system_colors(palette)))
        _current_theme = Theme.SYSTEM
        return Theme.DARK if _is_dark(palette.color(QPalette.ColorRole.Window)) else Theme.LIGHT

    app.setPalette(_palette(theme))
    app.setStyleSheet(_render(_PALETTES[theme.value]))
    _current_theme = theme
    return theme


class SystemThemeWatcher(QObject):
    """Re-apply the System theme when the desktop palette or scheme changes."""

    def __init__(
        self,
        app: QApplication,
        is_enabled: Callable[[], bool],
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent if parent is not None else app)
        self._app = app
        self._is_enabled = is_enabled
        self._applying = False
        self._hints = app.styleHints()
        self._hints.colorSchemeChanged.connect(self._on_change)
        app.paletteChanged.connect(self._on_change)

    def _on_change(self, *_args: object) -> None:
        if self._applying or not self._is_enabled():
            return
        capture_native_palette(self._app.palette())
        self._applying = True
        try:
            apply_theme(self._app, Theme.SYSTEM)
        finally:
            self._applying = False

    def stop(self) -> None:
        """Disconnect from the application's theme signals."""
        for signal in (self._hints.colorSchemeChanged, self._app.paletteChanged):
            with contextlib.suppress(RuntimeError, TypeError):
                signal.disconnect(self._on_change)


def watch_system_theme(app: QApplication, is_enabled: Callable[[], bool]) -> SystemThemeWatcher:
    """Follow live desktop theme changes while ``is_enabled()`` is true."""
    previous = getattr(app, "_leafkit_theme_watcher", None)
    if previous is not None:
        previous.stop()
    watcher = SystemThemeWatcher(app, is_enabled)
    app._leafkit_theme_watcher = watcher
    return watcher


def _application(app: QApplication | None) -> QApplication | None:
    return app if app is not None else QApplication.instance()


def _native(app: QApplication) -> QPalette:
    global _native_palette
    if _native_palette is None:
        _native_palette = QPalette(app.palette())
    return QPalette(_native_palette)


def _render(colors: Mapping[str, str]) -> str:
    css = _STYLESHEET_PATH.read_text(encoding="utf-8")
    for token, value in colors.items():
        css = css.replace(f"%{token}%", value)
    return css


def _accent_color(palette: QPalette) -> QColor:
    role = getattr(QPalette.ColorRole, "Accent", None)
    if role is not None:
        color = palette.color(role)
        if color.isValid():
            return color
    return palette.color(QPalette.ColorRole.Highlight)


def _blend(first: QColor, second: QColor, portion: float) -> QColor:
    """Mix two colors; ``portion`` is how much of ``second`` to use."""
    return QColor(
        round(first.red() + (second.red() - first.red()) * portion),
        round(first.green() + (second.green() - first.green()) * portion),
        round(first.blue() + (second.blue() - first.blue()) * portion),
    )


def _is_dark(color: QColor) -> bool:
    return _luminance(color) < 0.5


def _luminance(color: QColor) -> float:
    def linear(channel: int) -> float:
        value = channel / 255.0
        return value / 12.92 if value <= 0.03928 else ((value + 0.055) / 1.055) ** 2.4

    return (
        0.2126 * linear(color.red())
        + 0.7152 * linear(color.green())
        + 0.0722 * linear(color.blue())
    )


def contrast_ratio(first: QColor, second: QColor) -> float:
    high, low = sorted((_luminance(first), _luminance(second)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def _readable_on(background: QColor) -> str:
    black = QColor("#000000")
    white = QColor("#ffffff")
    return (
        "#000000"
        if contrast_ratio(black, background) >= contrast_ratio(white, background)
        else "#ffffff"
    )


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
    if hasattr(QPalette.ColorRole, "Accent"):
        palette.setColor(QPalette.ColorRole.Accent, accent)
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
