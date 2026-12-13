"""Phase 0 smoke test: the window opens and shows the expected text."""

from __future__ import annotations

from PySide6.QtWidgets import QLabel

from leafkit.ui.main_window import MainWindow


def test_main_window_shows_hello(qtbot) -> None:
    window = MainWindow()
    qtbot.addWidget(window)
    window.show()

    label = window.centralWidget()
    assert isinstance(label, QLabel)
    assert label.text() == "Hello"
    assert window.windowTitle() == "LeafKit"
