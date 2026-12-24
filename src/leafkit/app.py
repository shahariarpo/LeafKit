"""LeafKit entry point."""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtWidgets import QApplication

from leafkit import __version__
from leafkit.ui.icon import app_icon
from leafkit.ui.main_window import MainWindow
from leafkit.ui.settings import Settings, Theme
from leafkit.ui.theme import apply_theme, watch_system_theme


def main(argv: list[str] | None = None) -> int:
    """Create the application, show the main window, and run the event loop."""
    arguments = list(sys.argv if argv is None else argv)
    app = QApplication(arguments)
    app.setApplicationName("LeafKit")
    app.setApplicationDisplayName("LeafKit")
    app.setApplicationVersion(__version__)
    app.setOrganizationName("LeafKit")
    app.setWindowIcon(app_icon())

    settings = Settings()
    apply_theme(app, settings.theme)
    watch_system_theme(app, lambda: settings.theme is Theme.SYSTEM)

    if "--self-test" in arguments[1:]:
        from leafkit.selftest import run_self_test

        return run_self_test(app)

    window = MainWindow(settings)
    window.show()
    if len(arguments) > 1:
        window.open_pdf(Path(arguments[1]))
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
