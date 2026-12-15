"""Smoke tests for the main window."""

from __future__ import annotations

from pathlib import Path

from leafkit.ui.main_window import MainWindow


def test_main_window_has_thumbnail_view(qtbot) -> None:
    window = MainWindow()
    qtbot.addWidget(window)
    window.show()

    assert window.windowTitle() == "LeafKit"
    assert window.tabs.count() == 5
    assert window.tabs.widget(0) is window.view
    assert [window.tabs.tabText(i) for i in range(5)] == [
        "Edit pages",
        "Merge",
        "Split",
        "Compress",
        "Images to PDF",
    ]
    window.close()


def test_open_pdf_updates_title_and_page_count(qtbot, small_pdf: Path) -> None:
    window = MainWindow()
    qtbot.addWidget(window)
    window.show()

    window.open_pdf(small_pdf)

    assert window.view.page_count == 5
    assert small_pdf.name in window.windowTitle()
    window.close()
