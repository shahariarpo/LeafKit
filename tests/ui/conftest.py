"""PDF fixtures for UI tests."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pikepdf
import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QFileDialog, QMessageBox

from leafkit.ui import theme
from leafkit.ui.settings import Settings


@pytest.fixture(scope="session", autouse=True)
def _isolated_qsettings(tmp_path_factory: pytest.TempPathFactory) -> None:
    """Never read or write the developer's real LeafKit settings."""
    QSettings.setDefaultFormat(QSettings.Format.IniFormat)
    QSettings.setPath(
        QSettings.Format.IniFormat,
        QSettings.Scope.UserScope,
        str(tmp_path_factory.mktemp("qsettings")),
    )


@pytest.fixture(autouse=True)
def _clean_qsettings(_isolated_qsettings: None) -> None:
    backend = QSettings("LeafKit", "LeafKit")
    backend.clear()
    backend.sync()


@pytest.fixture(autouse=True)
def _reset_theme_state() -> Iterator[None]:
    """Isolate cached desktop palettes between tests."""
    theme.reset_theme_state()
    yield
    theme.reset_theme_state()


@pytest.fixture
def settings_backend_path(tmp_path: Path) -> Path:
    return tmp_path / "settings.ini"


@pytest.fixture
def settings(settings_backend_path: Path) -> Settings:
    return Settings(QSettings(str(settings_backend_path), QSettings.Format.IniFormat))


@pytest.fixture(autouse=True)
def _no_modal_dialogs(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep Qt dialogs from blocking: tests that care re-patch these."""
    monkeypatch.setattr(
        QMessageBox,
        "warning",
        staticmethod(lambda *a, **k: QMessageBox.StandardButton.Discard),
    )
    monkeypatch.setattr(
        QMessageBox,
        "question",
        staticmethod(lambda *a, **k: QMessageBox.StandardButton.No),
    )
    monkeypatch.setattr(
        QMessageBox,
        "critical",
        staticmethod(lambda *a, **k: QMessageBox.StandardButton.Ok),
    )
    monkeypatch.setattr(
        QMessageBox,
        "information",
        staticmethod(lambda *a, **k: QMessageBox.StandardButton.Ok),
    )
    monkeypatch.setattr(
        QFileDialog,
        "getSaveFileName",
        staticmethod(lambda *a, **k: ("", "")),
    )
    monkeypatch.setattr(
        QFileDialog,
        "getOpenFileName",
        staticmethod(lambda *a, **k: ("", "")),
    )
    monkeypatch.setattr(
        QFileDialog,
        "getOpenFileNames",
        staticmethod(lambda *a, **k: ([], "")),
    )
    monkeypatch.setattr(
        QFileDialog,
        "getExistingDirectory",
        staticmethod(lambda *a, **k: ""),
    )


def _make_pdf(path: Path, pages: int) -> Path:
    pdf = pikepdf.new()
    for _ in range(pages):
        pdf.add_blank_page(page_size=(612, 792))
    pdf.save(path)
    return path


@pytest.fixture(scope="session")
def small_pdf(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return _make_pdf(tmp_path_factory.mktemp("ui-pdfs") / "small.pdf", 5)


@pytest.fixture(scope="session")
def large_pdf(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return _make_pdf(tmp_path_factory.mktemp("ui-pdfs") / "large.pdf", 500)


@pytest.fixture(scope="session")
def varied_pdf(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Three pages with distinct widths so order is observable in the output."""
    path = tmp_path_factory.mktemp("ui-pdfs") / "varied.pdf"
    pdf = pikepdf.new()
    for width in (612, 792, 400):
        pdf.add_blank_page(page_size=(width, 500))
    pdf.save(path)
    return path
