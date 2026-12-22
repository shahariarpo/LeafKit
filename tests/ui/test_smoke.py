"""Smoke tests for the main window."""

from __future__ import annotations

from pathlib import Path

from leafkit.ui.main_window import MainWindow


def test_main_window_has_thumbnail_view(qtbot) -> None:
    window = MainWindow()
    qtbot.addWidget(window)
    window.show()

    assert window.windowTitle() == "LeafKit"
    assert window.sidebar.count() == 5
    assert window.pages.widget(0) is window.view
    assert [window.sidebar.item(i).text() for i in range(5)] == [
        "Edit pages",
        "Merge",
        "Split",
        "Compress",
        "Images to PDF",
    ]
    window.close()


def test_sidebar_navigation_switches_pages(qtbot) -> None:
    window = MainWindow()
    qtbot.addWidget(window)
    window.show()

    assert window.pages.currentWidget() is window.view

    window.sidebar.setCurrentRow(1)
    assert window.pages.currentWidget() is window.merge_panel

    window.sidebar.setCurrentRow(4)
    assert window.pages.currentWidget() is window.images_panel

    window.pages.setCurrentWidget(window.view)
    assert window.sidebar.currentRow() == 0
    window.close()


def test_sidebar_items_have_icons(qtbot) -> None:
    window = MainWindow()
    qtbot.addWidget(window)
    window.show()

    for row in range(window.sidebar.count()):
        assert not window.sidebar.item(row).icon().isNull(), f"row {row} has no icon"
    window.close()


def test_open_pdf_updates_title_and_page_count(qtbot, small_pdf: Path) -> None:
    window = MainWindow()
    qtbot.addWidget(window)
    window.show()

    window.open_pdf(small_pdf)

    assert window.view.page_count == 5
    assert small_pdf.name in window.windowTitle()
    window.close()
