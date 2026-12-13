"""Smoke tests for the main window."""

from __future__ import annotations

from pathlib import Path

from leafkit.ui.main_window import MainWindow
from leafkit.ui.thumbnail_view import ThumbnailView


def test_main_window_has_thumbnail_view(qtbot) -> None:
    window = MainWindow()
    qtbot.addWidget(window)
    window.show()

    assert window.windowTitle() == "LeafKit"
    assert isinstance(window.centralWidget(), ThumbnailView)
    window.close()


def test_open_pdf_updates_title_and_page_count(qtbot, small_pdf: Path) -> None:
    window = MainWindow()
    qtbot.addWidget(window)
    window.show()

    window.open_pdf(small_pdf)

    assert window.view.page_count == 5
    assert small_pdf.name in window.windowTitle()
    window.close()
