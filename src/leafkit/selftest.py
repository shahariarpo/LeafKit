"""Headless end-to-end check for packaged builds.

Run ``LeafKit --self-test`` (with ``QT_QPA_PLATFORM=offscreen`` when there is
no display). The check builds temporary PDFs, drives the real main window
through open, rotate, delete, reorder, undo/redo, and save, then merges,
splits, and compresses. It exits non-zero on the first failure and prints one
line per step, so a release script can tell whether the *bundle* works --
including the stylesheet and icon that live in the package data -- not just
whether the interpreter starts.
"""

from __future__ import annotations

import tempfile
import traceback
from pathlib import Path

import pikepdf
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QMessageBox

from leafkit.core.compress import CompressionPreset, compress
from leafkit.core.engine import merge, page_count, split
from leafkit.core.images import images_to_pdf
from leafkit.ui.icon import app_icon
from leafkit.ui.main_window import MainWindow
from leafkit.ui.settings import Settings, Theme
from leafkit.ui.theme import apply_theme


class SelfTestFailure(RuntimeError):
    """A self-test expectation was not met."""


def _check(condition: bool, message: str) -> None:
    if not condition:
        raise SelfTestFailure(message)


def _make_pdf(path: Path, pages: int) -> Path:
    with pikepdf.new() as pdf:
        for _ in range(pages):
            pdf.add_blank_page(page_size=(612, 792))
        pdf.save(path)
    return path


def _rotation(path: Path, index: int = 0) -> int:
    with pikepdf.open(path) as pdf:
        return int(pdf.pages[index].get("/Rotate", 0))


class _Dialogs:
    """Record message boxes instead of showing (and blocking on) them."""

    def __init__(self) -> None:
        self.shown: list[tuple[str, str]] = []

    def _record(
        self, kind: str, parent: object, title: str, text: str
    ) -> QMessageBox.StandardButton:
        self.shown.append((kind, f"{title}: {text}"))
        return QMessageBox.StandardButton.Ok

    def critical(
        self, parent: object, title: str, text: str, *args: object
    ) -> QMessageBox.StandardButton:
        return self._record("critical", parent, title, text)

    def warning(
        self, parent: object, title: str, text: str, *args: object
    ) -> QMessageBox.StandardButton:
        return self._record("warning", parent, title, text)

    def information(
        self, parent: object, title: str, text: str, *args: object
    ) -> QMessageBox.StandardButton:
        return self._record("information", parent, title, text)

    def question(
        self, parent: object, title: str, text: str, *args: object, **kwargs: object
    ) -> QMessageBox.StandardButton:
        return self._record("question", parent, title, text)


def _exercise_window(app: QApplication, work: Path, dialogs: _Dialogs) -> None:
    source = _make_pdf(work / "source.pdf", 5)
    settings = Settings(QSettings(str(work / "settings.ini"), QSettings.Format.IniFormat))
    window = MainWindow(settings)
    try:
        window.open_pdf(source)
        _check(window.plan is not None, "opening a PDF produced no plan")
        _check(window.view.page_count == 5, "the thumbnail grid did not show five pages")

        window.view.select_rows([0])
        window.rotate_selected(90)
        _check(window.plan is not None and window.plan.rotation_for(0) == 90, "rotate failed")

        window.undo_stack.undo()
        _check(window.plan is not None and window.plan.rotation_for(0) == 0, "undo failed")
        window.undo_stack.redo()
        _check(window.plan is not None and window.plan.rotation_for(0) == 90, "redo failed")

        window.view.select_rows([1])
        window.delete_selected()
        _check(window.plan is not None and window.plan.page_count == 4, "delete failed")
        window.undo_stack.undo()
        _check(window.plan is not None and window.plan.page_count == 5, "undoing a delete failed")

        window.view.select_rows([0])
        window.move_selected_to(3)
        _check(window.plan is not None and window.plan.page_count == 5, "reorder failed")

        target = work / "edited.pdf"
        window._last_saved = target
        _check(window.save(), "saving from the window failed")
        _check(target.is_file(), "saving produced no file")
        plan = window.plan
        _check(plan is not None, "the plan disappeared while saving")
        rotated = next(index for index, entry in enumerate(plan.entries) if entry.rotation == 90)
        _check(_rotation(target, rotated) == 90, "the saved file lost the rotation")
        _check(not window.is_dirty, "the window is still dirty after saving")
    finally:
        window.view.shutdown()
        window.close()

    _check(dialogs.shown == [], f"unexpected dialogs: {dialogs.shown}")
    print("window: open, rotate, delete, reorder, undo/redo, save  ok")


def _exercise_tools(work: Path) -> None:
    first = _make_pdf(work / "first.pdf", 3)
    second = _make_pdf(work / "second.pdf", 2)

    merged = merge([first, second], work / "merged.pdf")
    _check(page_count(merged) == 5, "merge produced the wrong page count")

    parts = split(merged, work / "parts", "1-2, 4-5")
    _check(len(parts) == 2, "split produced the wrong number of files")
    _check([page_count(part) for part in parts] == [2, 2], "split page counts are wrong")

    result = compress(merged, work / "compressed.pdf", CompressionPreset.LIGHT)
    _check(result.output.is_file(), "compress produced no file")
    _check(page_count(result.output) == 5, "compress changed the page count")

    from PIL import Image

    first_image = work / "color.jpg"
    second_image = work / "alpha.png"
    bad_image = work / "broken.jpg"
    Image.new("RGB", (40, 20), "red").save(first_image)
    Image.new("RGBA", (40, 20), (0, 255, 0, 128)).save(second_image)
    bad_image.write_bytes(b"not an image")
    converted = images_to_pdf([first_image, second_image, bad_image], work / "images.pdf")
    _check(page_count(converted.outputs[0]) == 2, "image conversion produced the wrong page count")
    _check(len(converted.failed) == 1, "a corrupt image did not get reported")
    print("tools: merge, split, compress, images to PDF               ok")


def run_self_test(app: QApplication) -> int:
    """Run the checks and return a process exit code."""
    dialogs = _Dialogs()
    original = {
        name: getattr(QMessageBox, name)
        for name in ("critical", "warning", "information", "question")
    }
    for name in original:
        setattr(QMessageBox, name, staticmethod(getattr(dialogs, name)))

    try:
        _check(not app_icon().isNull(), "the application icon did not load")
        apply_theme(app, Theme.DARK)
        _check(bool(app.styleSheet()), "the dark stylesheet did not load")
        apply_theme(app, Theme.LIGHT)
        _check(bool(app.styleSheet()), "the light stylesheet did not load")
        apply_theme(app, Theme.SYSTEM)
        print("theme: icon and stylesheets                               ok")

        with tempfile.TemporaryDirectory(prefix="leafkit-selftest-") as temp:
            work = Path(temp)
            _exercise_window(app, work, dialogs)
            _exercise_tools(work)
            app.processEvents()
    except Exception:
        traceback.print_exc()
        print("self-test: FAILED")
        return 1
    finally:
        for name, value in original.items():
            setattr(QMessageBox, name, value)

    print("self-test: OK")
    return 0
