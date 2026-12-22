"""Application and navigation icons, loaded from the bundled SVG assets."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QByteArray, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

_ASSETS = Path(__file__).with_name("assets")

# Navigation icons are drawn once and tinted per theme; the SVG sources use
# this placeholder instead of a hard-coded color.
_TINT_TOKEN = "%COLOR%"

# Pixel sizes rendered for each navigation icon. Every size is also drawn at
# double resolution so icons stay crisp on high-DPI screens.
_ICON_SIZES = (16, 24, 32)


def app_icon() -> QIcon:
    """Return the LeafKit icon (null if the asset is missing)."""
    return QIcon(str(_ASSETS / "leafkit.svg"))


def themed_icon(name: str, color: str) -> QIcon:
    """Return the navigation icon ``name`` tinted with ``color``.

    Reads ``assets/nav-<name>.svg``, replaces its ``%COLOR%`` placeholder,
    and rasterizes the drawing, so one file follows the Light, Dark, and
    System palettes. Returns a null icon when the asset is missing or the
    SVG is invalid.
    """
    path = _ASSETS / f"nav-{name}.svg"
    if not path.is_file():
        return QIcon()
    source = path.read_text(encoding="utf-8").replace(_TINT_TOKEN, color)
    renderer = QSvgRenderer(QByteArray(source.encode("utf-8")))
    if not renderer.isValid():
        return QIcon()
    icon = QIcon()
    for base in _ICON_SIZES:
        for scale in (1, 2):
            pixmap = QPixmap(base * scale, base * scale)
            pixmap.fill(Qt.GlobalColor.transparent)
            painter = QPainter(pixmap)
            renderer.render(painter)
            painter.end()
            pixmap.setDevicePixelRatio(scale)
            icon.addPixmap(pixmap)
    return icon
