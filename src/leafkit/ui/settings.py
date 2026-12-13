"""Local application settings, stored with :class:`QSettings`.

Everything here stays on the user's computer. There is no network code and no
telemetry (AGENT.md section 3). Tests inject their own ``QSettings`` backend so
they never touch the real configuration.
"""

from __future__ import annotations

from enum import StrEnum
from pathlib import Path

from PySide6.QtCore import QSettings

from leafkit.core.compress import CompressionPreset

ORGANIZATION = "LeafKit"
APPLICATION = "LeafKit"
MAX_RECENT_FILES = 10

_KEY_THEME = "appearance/theme"
_KEY_OUTPUT_FOLDER = "output/default_folder"
_KEY_PRESET = "compression/preset"
_KEY_RECENT = "files/recent"


class Theme(StrEnum):
    """Appearance choices offered in the settings dialog."""

    SYSTEM = "system"
    LIGHT = "light"
    DARK = "dark"


class Settings:
    """Typed access to LeafKit's persisted preferences."""

    def __init__(self, backend: QSettings | None = None) -> None:
        self._backend = backend if backend is not None else QSettings(ORGANIZATION, APPLICATION)

    # -- appearance ----------------------------------------------------

    @property
    def theme(self) -> Theme:
        raw = self._text(_KEY_THEME)
        try:
            return Theme(raw)
        except ValueError:
            return Theme.SYSTEM

    @theme.setter
    def theme(self, value: Theme) -> None:
        self._backend.setValue(_KEY_THEME, Theme(value).value)

    # -- outputs -------------------------------------------------------

    @property
    def default_output_folder(self) -> Path | None:
        raw = self._text(_KEY_OUTPUT_FOLDER)
        return Path(raw).expanduser() if raw else None

    @default_output_folder.setter
    def default_output_folder(self, value: Path | None) -> None:
        if value is None:
            self._backend.remove(_KEY_OUTPUT_FOLDER)
        else:
            self._backend.setValue(_KEY_OUTPUT_FOLDER, str(Path(value).expanduser()))

    @property
    def default_compression_preset(self) -> CompressionPreset:
        raw = self._text(_KEY_PRESET)
        try:
            return CompressionPreset(raw)
        except ValueError:
            return CompressionPreset.BALANCED

    @default_compression_preset.setter
    def default_compression_preset(self, value: CompressionPreset) -> None:
        self._backend.setValue(_KEY_PRESET, CompressionPreset(value).value)

    # -- recent files --------------------------------------------------

    @property
    def recent_files(self) -> list[Path]:
        raw = self._backend.value(_KEY_RECENT, [])
        if isinstance(raw, str):
            raw = [raw]
        entries: list[Path] = []
        for item in raw or []:
            text = str(item).strip()
            if text:
                entries.append(Path(text))
        return entries[:MAX_RECENT_FILES]

    def add_recent_file(self, path: Path) -> None:
        entry = Path(path).expanduser().resolve()
        entries = [item for item in self.recent_files if item != entry]
        entries.insert(0, entry)
        self._set_recent_files(entries[:MAX_RECENT_FILES])

    def remove_recent_file(self, path: Path) -> None:
        entry = Path(path).expanduser().resolve()
        self._set_recent_files([item for item in self.recent_files if item != entry])

    def clear_recent_files(self) -> None:
        self._set_recent_files([])

    def _set_recent_files(self, entries: list[Path]) -> None:
        self._backend.setValue(_KEY_RECENT, [str(entry) for entry in entries])

    # -- persistence ---------------------------------------------------

    def sync(self) -> None:
        """Flush pending changes to disk."""
        self._backend.sync()

    def _text(self, key: str) -> str:
        raw = self._backend.value(key, "")
        return str(raw).strip() if raw is not None else ""
