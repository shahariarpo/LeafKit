"""UI tests for the images-to-PDF screen."""

from __future__ import annotations

import io
import time
from pathlib import Path

import pikepdf
import pytest
from PIL import Image
from PySide6.QtCore import QMimeData, QModelIndex, QPoint, QSize, Qt, QUrl
from PySide6.QtGui import QDropEvent
from PySide6.QtWidgets import QMessageBox

from leafkit.core.errors import OperationCancelled
from leafkit.ui.images_panel import ImagesPanel
from leafkit.ui.main_window import MainWindow


def _wait_idle(qtbot, panel, timeout: int = 10_000) -> None:
    qtbot.waitUntil(lambda: not panel.is_busy, timeout=timeout)


def _image(path: Path, color=(255, 0, 0)) -> Path:
    Image.new("RGB", (40, 20), color).save(path)
    return path


def _page_count(path: Path) -> int:
    with pikepdf.open(path) as pdf:
        return len(pdf.pages)


# -- file list ---------------------------------------------------------------


def test_add_files_sorts_naturally_and_filters_unsupported(qtbot, tmp_path: Path) -> None:
    first = _image(tmp_path / "img2.jpg")
    second = _image(tmp_path / "img10.png")
    other = tmp_path / "notes.txt"
    other.write_text("ignore me")
    panel = ImagesPanel()
    qtbot.addWidget(panel)
    panel.show()

    added = panel.add_files([second, other, first])

    assert added == 2
    assert panel.ordered_paths() == [first, second]
    assert panel.combined_picker.path == tmp_path / "images.pdf"
    assert panel.run_button.isEnabled()
    panel.shutdown()


def test_add_folder_and_remove_and_clear(qtbot, tmp_path: Path) -> None:
    source = tmp_path / "photos"
    source.mkdir()
    first = _image(source / "b.jpg")
    second = _image(source / "a.png")
    (source / "readme.txt").write_text("ignored")
    panel = ImagesPanel()
    qtbot.addWidget(panel)
    panel.show()

    assert panel.add_folder(source) == 2
    assert panel.ordered_paths() == [second, first]
    panel.file_list.setCurrentRow(0)
    panel.remove_button.click()
    assert panel.ordered_paths() == [first]
    panel.clear_button.click()
    assert panel.ordered_paths() == []
    assert not panel.run_button.isEnabled()
    panel.shutdown()


def test_manual_order_is_kept_when_more_files_are_added(qtbot, tmp_path: Path) -> None:
    first = _image(tmp_path / "a.jpg")
    second = _image(tmp_path / "b.png")
    third = _image(tmp_path / "c.png")
    panel = ImagesPanel()
    qtbot.addWidget(panel)
    panel.show()
    panel.add_files([first, second, third])

    panel.file_list.model().moveRow(QModelIndex(), 0, QModelIndex(), 2)
    assert panel.ordered_paths() == [second, first, third]

    panel.add_files([first])

    assert panel.ordered_paths() == [second, first, third, first]
    panel.shutdown()


def test_drop_marks_the_order_as_manual(qtbot, tmp_path: Path) -> None:
    first = _image(tmp_path / "a.jpg")
    second = _image(tmp_path / "b.png")
    panel = ImagesPanel()
    qtbot.addWidget(panel)
    panel.show()
    panel.add_files([first, second])
    assert not panel._manual_order

    model = panel.file_list.model()
    mime = model.mimeData([model.index(0, 0)])
    event = QDropEvent(
        QPoint(10, 10),
        Qt.DropAction.MoveAction,
        mime,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )

    with qtbot.waitSignal(panel.file_list.order_changed):
        panel.file_list.dropEvent(event)

    assert panel._manual_order
    panel.shutdown()


def test_files_dropped_from_file_manager_are_added(qtbot, tmp_path: Path) -> None:
    first = _image(tmp_path / "b.jpg")
    second = _image(tmp_path / "a.png")
    panel = ImagesPanel()
    qtbot.addWidget(panel)
    panel.show()

    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(first)), QUrl.fromLocalFile(str(second))])
    event = QDropEvent(
        QPoint(10, 10),
        Qt.DropAction.CopyAction,
        mime,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    panel.file_list.dropEvent(event)

    assert panel.file_list.count() == 2
    assert panel.ordered_paths() == [second, first]
    panel.shutdown()


def test_preview_is_generated_off_the_gui_thread(qtbot, tmp_path: Path) -> None:
    source = _image(tmp_path / "preview.jpg", color=(0, 128, 255))
    panel = ImagesPanel()
    qtbot.addWidget(panel)
    panel.show()

    with qtbot.waitSignal(panel._preview_loader.preview, timeout=10_000) as signal:
        panel.add_files([source])

    icon = panel.file_list.item(0).icon()
    assert not icon.isNull()
    assert icon.pixmap(200, 200).cacheKey() != panel._placeholder.cacheKey()
    assert panel.file_list.iconSize() == QSize(200, 200)
    # Qt fits the preview inside that box without stretching it: the 40x20
    # source keeps its 2:1 aspect ratio in the generated PNG as well.
    with Image.open(io.BytesIO(signal.args[1])) as preview:
        assert preview.width / preview.height == pytest.approx(2.0)
    panel.shutdown()


# -- running -----------------------------------------------------------------


def test_combined_job_skips_corrupt_images(qtbot, tmp_path: Path) -> None:
    first = _image(tmp_path / "one.jpg", color=(255, 0, 0))
    second = _image(tmp_path / "two.png", color=(0, 255, 0))
    bad = tmp_path / "broken.jpg"
    bad.write_bytes(b"not an image")
    target = tmp_path / "combined.pdf"
    panel = ImagesPanel()
    qtbot.addWidget(panel)
    panel.show()
    panel.add_files([first, second, bad])
    panel.combined_picker.set_path(target)

    panel.run_button.click()
    _wait_idle(qtbot, panel)

    assert _page_count(target) == 2
    assert "Wrote combined.pdf from 2 images" in panel.status_label.text()
    assert "Skipped 1" in panel.status_label.text()
    assert "broken.jpg" in panel.status_label.text()
    assert panel.open_folder_button.isVisible()
    panel.shutdown()


def test_one_pdf_per_image_writes_every_file(qtbot, tmp_path: Path) -> None:
    first = _image(tmp_path / "a.jpg")
    second = _image(tmp_path / "b.png")
    folder = tmp_path / "parts"
    panel = ImagesPanel()
    qtbot.addWidget(panel)
    panel.show()
    panel.add_files([first, second])
    panel.output_mode_combo.setCurrentIndex(panel.output_mode_combo.findData("per_image"))
    panel.folder_picker.set_path(folder)

    panel.run_button.click()
    _wait_idle(qtbot, panel)

    assert sorted(path.name for path in folder.glob("*.pdf")) == ["a.pdf", "b.pdf"]
    assert all(_page_count(path) == 1 for path in folder.glob("*.pdf"))
    assert "Wrote 2 PDFs" in panel.status_label.text()
    panel.shutdown()


def test_confirms_before_replacing_existing_output(
    qtbot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _image(tmp_path / "one.jpg")
    target = tmp_path / "existing.pdf"
    target.write_bytes(b"old")
    prompts: list[str] = []

    def fake(*args: object, **kwargs: object) -> QMessageBox.StandardButton:
        prompts.append(str(args[2]))
        return QMessageBox.StandardButton.Yes

    monkeypatch.setattr(QMessageBox, "question", staticmethod(fake))
    panel = ImagesPanel()
    qtbot.addWidget(panel)
    panel.show()
    panel.add_files([source])
    panel.combined_picker.set_path(target)

    panel.run_button.click()
    _wait_idle(qtbot, panel)

    assert prompts and "Replace" in prompts[0]
    assert _page_count(target) == 1
    panel.shutdown()


def test_cancel_stops_the_batch_and_reenables_the_form(
    qtbot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _image(tmp_path / "one.jpg")

    def slow_images(inputs, output, options, **kwargs) -> object:
        progress = kwargs["progress"]
        cancelled = kwargs["cancelled"]
        progress(0, len(inputs))
        for step in range(1, len(inputs) + 1):
            if cancelled():
                raise OperationCancelled("Stopped.")
            time.sleep(0.05)
            # Re-check after the sleep: cancel may have been clicked while
            # sleeping, so catch it before reporting progress for this step.
            if cancelled():
                raise OperationCancelled("Stopped.")
            progress(step, len(inputs))
        raise AssertionError("the batch was not cancelled")

    monkeypatch.setattr("leafkit.ui.images_panel.images_to_pdf", slow_images)
    panel = ImagesPanel()
    qtbot.addWidget(panel)
    panel.show()
    panel.add_files([source])
    panel.combined_picker.set_path(tmp_path / "ignored.pdf")

    with qtbot.waitSignal(panel.job_cancelled, timeout=5_000):
        panel.run_button.click()
        panel.cancel_button.click()
    _wait_idle(qtbot, panel)

    assert not panel.is_busy
    assert panel.run_button.isEnabled()
    assert panel.add_button.isEnabled()
    assert not (tmp_path / "ignored.pdf").exists()
    panel.shutdown()


def test_main_window_exposes_the_images_tab(qtbot) -> None:
    window = MainWindow()
    qtbot.addWidget(window)
    window.show()

    labels = [window.sidebar.item(index).text() for index in range(window.sidebar.count())]
    assert "Images to PDF" in labels
    assert window.images_panel in window.tools
    window.close()
