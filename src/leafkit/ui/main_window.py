"""Main application window.

Phase 0 placeholder: shows "Hello" so the packaging smoke test has something
visible to prove the app starts.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QMainWindow


class MainWindow(QMainWindow):
    """Top-level window. Replaced with the real page grid in Phase 4."""

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("LeafKit")
        self.resize(960, 640)

        hello = QLabel("Hello")
        hello.setObjectName("helloLabel")
        hello.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setCentralWidget(hello)
