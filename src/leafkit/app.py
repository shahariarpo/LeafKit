"""LeafKit entry point."""

from __future__ import annotations

import sys

from PySide6.QtWidgets import QApplication

from leafkit.ui.main_window import MainWindow


def main() -> int:
    """Create the application, show the main window, and run the event loop."""
    app = QApplication(sys.argv)
    app.setApplicationName("LeafKit")
    app.setOrganizationName("LeafKit")

    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
