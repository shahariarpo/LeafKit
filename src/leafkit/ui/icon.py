"""Application icon, loaded from the bundled SVG asset."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtGui import QIcon

_ICON_PATH = Path(__file__).with_name("assets") / "leafkit.svg"


def app_icon() -> QIcon:
    """Return the LeafKit icon (null if the asset is missing)."""
    return QIcon(str(_ICON_PATH))
