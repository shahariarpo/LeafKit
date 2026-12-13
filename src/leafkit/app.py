"""LeafKit entry point."""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtWidgets import QApplication

from leafkit.ui.main_window import MainWindow


def main(argv: list[str] | None = None) -> int:
    """Create the application, show the main window, and run the event loop."""
    arguments = list(sys.argv if argv is None else argv)
    app = QApplication(arguments)
    app.setApplicationName("LeafKit")
    app.setOrganizationName("LeafKit")

    window = MainWindow()
    window.show()
    if len(arguments) > 1:
        window.open_pdf(Path(arguments[1]))
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
