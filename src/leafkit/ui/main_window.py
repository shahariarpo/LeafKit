"""Main application window: thumbnail grid, open action, and zoom slider."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import (
    QFileDialog,
    QLabel,
    QMainWindow,
    QMessageBox,
    QSlider,
)

from leafkit.core.errors import LeafKitError
from leafkit.ui.thumbnail_view import (
    DEFAULT_THUMBNAIL_WIDTH,
    MAX_THUMBNAIL_WIDTH,
    MIN_THUMBNAIL_WIDTH,
    ThumbnailView,
)


class MainWindow(QMainWindow):
    """Top-level window. Page editing actions arrive in Phase 4."""

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("LeafKit")
        self.resize(1100, 760)

        self.view = ThumbnailView(self)
        self.setCentralWidget(self.view)

        toolbar = self.addToolBar("Main")
        toolbar.setMovable(False)

        open_action = QAction("Open…", self)
        open_action.setShortcut(QKeySequence.StandardKey.Open)
        open_action.triggered.connect(self._choose_file)
        toolbar.addAction(open_action)
        toolbar.addSeparator()

        toolbar.addWidget(QLabel("Thumbnail size"))
        self.zoom_slider = QSlider(Qt.Orientation.Horizontal, self)
        self.zoom_slider.setRange(MIN_THUMBNAIL_WIDTH, MAX_THUMBNAIL_WIDTH)
        self.zoom_slider.setValue(DEFAULT_THUMBNAIL_WIDTH)
        self.zoom_slider.setFixedWidth(180)
        self.zoom_slider.valueChanged.connect(self.view.set_thumbnail_width)
        toolbar.addWidget(self.zoom_slider)

        self.statusBar().showMessage("Open a PDF to start")

    def open_pdf(self, path: Path) -> None:
        """Open ``path`` and show its thumbnails."""
        try:
            self.view.open_pdf(Path(path))
        except LeafKitError as exc:
            QMessageBox.critical(self, "Cannot open PDF", str(exc))
            return
        self.setWindowTitle(f"LeafKit — {Path(path).name}")
        self.statusBar().showMessage(f"{self.view.page_count} pages")

    def _choose_file(self) -> None:
        filename, _ = QFileDialog.getOpenFileName(
            self,
            "Open PDF",
            "",
            "PDF files (*.pdf);;All files (*)",
        )
        if filename:
            self.open_pdf(Path(filename))

    def closeEvent(self, event) -> None:
        self.view.shutdown()
        super().closeEvent(event)
