"""UI tests for the merge, split, and compress screens."""

from __future__ import annotations

import time
from pathlib import Path

import pikepdf
import pytest
from PySide6.QtCore import QMimeData, QPointF, QSize, Qt, QUrl
from PySide6.QtGui import (
    QDesktopServices,
    QDragEnterEvent,
    QDragLeaveEvent,
    QDragMoveEvent,
    QDropEvent,
)
from PySide6.QtWidgets import QAbstractItemView, QFileDialog, QMessageBox

from leafkit.core.errors import OperationCancelled
from leafkit.ui.compress_panel import CompressPanel
from leafkit.ui.main_window import MainWindow
from leafkit.ui.merge_panel import MergePanel
from leafkit.ui.split_panel import (
    MODE_EACH,
    MODE_EVERY_N,
    MODE_RANGES,
    MODE_SELECTION,
    SplitPanel,
    format_page_selection,
)


def _wait_idle(qtbot, panel, timeout: int = 10_000) -> None:
    qtbot.waitUntil(lambda: not panel.is_busy, timeout=timeout)


def _answer_question(
    monkeypatch: pytest.MonkeyPatch, answer: QMessageBox.StandardButton
) -> list[str]:
    prompts: list[str] = []

    def fake(*args: object, **kwargs: object) -> QMessageBox.StandardButton:
        prompts.append(str(args[2]))
        return answer

    monkeypatch.setattr(QMessageBox, "question", staticmethod(fake))
    return prompts


def _capture_open_url(monkeypatch: pytest.MonkeyPatch) -> list[QUrl]:
    urls: list[QUrl] = []
    monkeypatch.setattr(
        QDesktopServices, "openUrl", staticmethod(lambda url: urls.append(url) or True)
    )
    return urls


def _page_count(path: Path) -> int:
    with pikepdf.open(path) as pdf:
        return len(pdf.pages)


# -- merge ------------------------------------------------------------------


def test_merge_adds_files_with_page_counts(qtbot, small_pdf: Path, varied_pdf: Path) -> None:
    panel = MergePanel()
    qtbot.addWidget(panel)
    panel.show()

    panel.add_files([small_pdf, varied_pdf])

    assert panel.file_list.count() == 2
    assert "5 pages" in panel.file_list.item(0).text()
    assert "3 pages" in panel.file_list.item(1).text()
    assert panel.output_picker.path == small_pdf.parent / "merged.pdf"
    assert panel.run_button.isEnabled()
    panel.shutdown()


def test_merge_add_button_uses_multi_file_dialog(
    qtbot, small_pdf: Path, varied_pdf: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        QFileDialog,
        "getOpenFileNames",
        staticmethod(lambda *a, **k: ([str(small_pdf), str(varied_pdf)], "PDF files (*.pdf)")),
    )
    panel = MergePanel()
    qtbot.addWidget(panel)
    panel.show()

    panel.add_button.click()

    assert panel.file_list.count() == 2
    panel.shutdown()


def test_merge_skips_unreadable_files(
    qtbot, small_pdf: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    warnings: list[str] = []

    def fake(*args: object, **kwargs: object) -> QMessageBox.StandardButton:
        warnings.append(str(args[2]))
        return QMessageBox.StandardButton.Ok

    monkeypatch.setattr(QMessageBox, "critical", staticmethod(fake))
    bad = tmp_path / "bad.pdf"
    bad.write_bytes(b"not a pdf")
    panel = MergePanel()
    qtbot.addWidget(panel)
    panel.show()

    panel.add_files([small_pdf, bad])

    assert panel.file_list.count() == 1
    assert warnings and "readable PDF" in warnings[0]
    panel.shutdown()


def test_merge_remove_and_reorder(qtbot, small_pdf: Path, varied_pdf: Path) -> None:
    panel = MergePanel()
    qtbot.addWidget(panel)
    panel.show()
    panel.add_files([small_pdf, varied_pdf])

    item = panel.file_list.takeItem(0)
    panel.file_list.insertItem(1, item)

    assert panel.ordered_paths() == [varied_pdf, small_pdf]
    panel.file_list.setCurrentRow(0)
    panel.remove_button.click()
    assert panel.ordered_paths() == [small_pdf]
    panel.clear_button.click()
    assert panel.ordered_paths() == []
    assert not panel.run_button.isEnabled()
    panel.shutdown()


def test_merge_writes_the_combined_pdf(
    qtbot, small_pdf: Path, varied_pdf: Path, tmp_path: Path
) -> None:
    target = tmp_path / "combined.pdf"
    panel = MergePanel()
    qtbot.addWidget(panel)
    panel.show()
    panel.add_files([varied_pdf, small_pdf])
    panel.output_picker.set_path(target)

    panel.run_button.click()
    _wait_idle(qtbot, panel)

    assert _page_count(target) == 8
    assert "Merged 2 files" in panel.status_label.text()
    assert panel.open_folder_button.isVisible()
    panel.shutdown()


def test_merge_confirms_before_replacing(
    qtbot, small_pdf: Path, varied_pdf: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "existing.pdf"
    target.write_bytes(b"old")
    prompts = _answer_question(monkeypatch, QMessageBox.StandardButton.Yes)
    panel = MergePanel()
    qtbot.addWidget(panel)
    panel.show()
    panel.add_files([small_pdf, varied_pdf])
    panel.output_picker.set_path(target)

    panel.run_button.click()
    _wait_idle(qtbot, panel)

    assert prompts
    assert _page_count(target) == 8
    panel.shutdown()


def test_merge_keeps_old_file_when_replace_is_declined(
    qtbot, small_pdf: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "keep.pdf"
    target.write_bytes(b"old")
    _answer_question(monkeypatch, QMessageBox.StandardButton.No)
    panel = MergePanel()
    qtbot.addWidget(panel)
    panel.show()
    panel.add_files([small_pdf])
    panel.output_picker.set_path(target)

    panel.run_button.click()
    _wait_idle(qtbot, panel)

    assert target.read_bytes() == b"old"
    panel.shutdown()


def test_merge_items_get_first_page_thumbnails(qtbot, small_pdf: Path, varied_pdf: Path) -> None:
    panel = MergePanel()
    qtbot.addWidget(panel)
    panel.show()

    file_list = panel.file_list

    blocker = qtbot.waitSignal(panel._thumb_loader.preview, timeout=10_000)
    panel.add_files([small_pdf, varied_pdf])

    assert file_list.count() == 2
    assert file_list.iconSize() == QSize(96, 124)
    # Placeholders are in place immediately, before any background render completes.
    before = [file_list.item(row).icon().cacheKey() for row in range(2)]
    assert before[0] == before[1]
    # Real first-page thumbnails arrive from the background loader.
    blocker.wait()
    qtbot.waitUntil(
        lambda: all(file_list.item(row).icon().cacheKey() != before[row] for row in range(2)),
        timeout=10_000,
    )
    assert file_list.item(0).text().endswith("5 pages")
    assert file_list.item(1).text().endswith("3 pages")
    panel.shutdown()


def test_merge_does_not_crash_thumbnail_loader_on_bad_pdf(
    qtbot, small_pdf: Path, tmp_path: Path
) -> None:
    bad = tmp_path / "bad.pdf"
    bad.write_bytes(b"not a pdf")

    panel = MergePanel()
    qtbot.addWidget(panel)
    panel.show()

    panel.add_files([small_pdf, bad])

    file_list = panel.file_list
    assert file_list.count() == 1
    before = file_list.item(0).icon().cacheKey()
    qtbot.waitUntil(lambda: file_list.item(0).icon().cacheKey() != before, timeout=10_000)
    assert not panel._thumb_loader.isRunning()
    panel.shutdown()


def test_merge_drag_shows_drop_position(qtbot, small_pdf: Path, varied_pdf: Path) -> None:
    panel = MergePanel()
    qtbot.addWidget(panel)
    panel.show()

    panel.add_files([small_pdf, varied_pdf])
    file_list = panel.file_list
    file_list.doItemsLayout()

    rect_first = file_list.visualRect(file_list.model().index(0))
    rect_second = file_list.visualRect(file_list.model().index(1))

    mime = QMimeData()
    mime.setData("application/x-qabstractitemmodeldatalist", b"0")

    # Drop between the two rows: bar must sit in the gap.
    gap_y = (rect_first.bottom() + rect_second.top()) // 2
    pos = QPointF(rect_first.center().x(), gap_y)
    file_list.dragEnterEvent(
        QDragEnterEvent(
            pos,
            Qt.DropAction.MoveAction,
            mime,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
    )
    file_list.dragMoveEvent(
        QDragMoveEvent(
            pos,
            Qt.DropAction.MoveAction,
            mime,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
    )

    assert file_list._drop_indicator_rect is not None
    bar = file_list._drop_indicator_rect
    # The bar straddles the gap between the two rows.
    assert bar.top() <= gap_y <= bar.bottom()
    assert bar.left() == rect_first.left()
    assert bar.width() == rect_first.width()

    # Dragging over the top half of the first row marks insertion above it.
    pos = QPointF(rect_first.center().x(), rect_first.top() + rect_first.height() / 4)
    file_list.dragMoveEvent(
        QDragMoveEvent(
            pos,
            Qt.DropAction.MoveAction,
            mime,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
    )
    assert file_list._drop_indicator_rect is not None
    bar = file_list._drop_indicator_rect
    assert bar.top() <= rect_first.top() <= bar.bottom()

    file_list.dragLeaveEvent(QDragLeaveEvent())
    assert file_list._drop_indicator_rect is None
    panel.shutdown()


# -- split ------------------------------------------------------------------


def test_split_validates_ranges_live(qtbot, small_pdf: Path) -> None:
    panel = SplitPanel()
    qtbot.addWidget(panel)
    panel.show()
    panel.input_picker.set_path(small_pdf)
    panel.mode_combo.setCurrentIndex(panel.mode_combo.findData(MODE_RANGES))

    panel.ranges_edit.setText("2-4")
    assert "1 file" in panel.validation_label.text()
    assert panel.run_button.isEnabled()

    panel.ranges_edit.setText("9")
    assert "out of range" in panel.validation_label.text()
    assert not panel.run_button.isEnabled()

    panel.ranges_edit.setText("1-2, 4")
    assert "2 files" in panel.validation_label.text()
    assert panel.run_button.isEnabled()
    panel.close()


def test_split_writes_ranges_and_opens_folder(
    qtbot, small_pdf: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "parts"
    urls = _capture_open_url(monkeypatch)
    panel = SplitPanel()
    qtbot.addWidget(panel)
    panel.show()
    panel.input_picker.set_path(small_pdf)
    panel.output_picker.set_path(folder)
    panel.mode_combo.setCurrentIndex(panel.mode_combo.findData(MODE_RANGES))
    panel.ranges_edit.setText("1-2, 4-5")

    panel.run_button.click()
    _wait_idle(qtbot, panel)

    assert [path.name for path in sorted(folder.iterdir())] == [
        "small_p1-2.pdf",
        "small_p4-5.pdf",
    ]
    assert "Wrote 2 files" in panel.status_label.text()
    panel.open_folder_button.click()
    # QUrl normalises Windows separators to '/', while str(Path) uses '\\'.
    # Compare Path objects so both platforms assert the same destination.
    assert urls and Path(urls[0].toLocalFile()) == folder
    panel.close()


def test_split_every_n_pages_mode(qtbot, small_pdf: Path, tmp_path: Path) -> None:
    folder = tmp_path / "by-two"
    panel = SplitPanel()
    qtbot.addWidget(panel)
    panel.show()
    panel.input_picker.set_path(small_pdf)
    panel.output_picker.set_path(folder)
    panel.mode_combo.setCurrentIndex(panel.mode_combo.findData(MODE_EVERY_N))
    panel.every_spin.setValue(2)

    panel.run_button.click()
    _wait_idle(qtbot, panel)

    assert [path.name for path in sorted(folder.iterdir())] == [
        "small_p1-2.pdf",
        "small_p3-4.pdf",
        "small_p5.pdf",
    ]
    panel.close()


def test_split_one_file_per_page_mode(qtbot, small_pdf: Path, tmp_path: Path) -> None:
    folder = tmp_path / "each"
    panel = SplitPanel()
    qtbot.addWidget(panel)
    panel.show()
    panel.input_picker.set_path(small_pdf)
    panel.output_picker.set_path(folder)
    panel.mode_combo.setCurrentIndex(panel.mode_combo.findData(MODE_EACH))

    panel.run_button.click()
    _wait_idle(qtbot, panel)

    assert len(list(folder.iterdir())) == 5
    panel.close()


def test_split_can_replace_existing_parts(
    qtbot, small_pdf: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "parts"
    prompts = _answer_question(monkeypatch, QMessageBox.StandardButton.Yes)
    panel = SplitPanel()
    qtbot.addWidget(panel)
    panel.show()
    panel.input_picker.set_path(small_pdf)
    panel.output_picker.set_path(folder)
    panel.mode_combo.setCurrentIndex(panel.mode_combo.findData(MODE_RANGES))
    panel.ranges_edit.setText("1")
    panel.run_button.click()
    _wait_idle(qtbot, panel)

    panel.run_button.click()
    _wait_idle(qtbot, panel)

    assert prompts
    assert (folder / "small_p1.pdf").exists()
    panel.close()


def test_format_page_selection() -> None:
    assert format_page_selection([]) == ""
    assert format_page_selection([3]) == "3"
    assert format_page_selection([1, 2, 3]) == "1-3"
    assert format_page_selection([5, 1, 3, 2, 5, 8, 9]) == "1-3, 5, 8-9"


def test_split_layout_has_preview_and_right_options_bar(qtbot, small_pdf: Path) -> None:
    panel = SplitPanel()
    qtbot.addWidget(panel)
    panel.resize(900, 600)
    panel.show()
    qtbot.waitExposed(panel)

    # Preview sits in the main/middle area; options bar sits on the right.
    assert panel.preview.geometry().right() <= panel.options_bar.geometry().left()
    assert panel.options_bar.width() < panel.preview.width()
    assert panel.preview.selectionMode() == QAbstractItemView.SelectionMode.MultiSelection
    assert panel.mode_combo.findData(MODE_SELECTION) >= 0
    # Output folder Browse button sits below the address bar.
    assert (
        panel.output_picker.browse_button.geometry().top()
        >= panel.output_picker.line_edit.geometry().bottom()
    )

    panel.input_picker.set_path(small_pdf)
    assert panel.preview.page_count == 5
    qtbot.waitUntil(
        lambda: panel.preview._thumbnails.loaded_count == 5,
        timeout=10_000,
    )
    # Clearing and reloading keeps loader and model generations in sync.
    panel.input_picker.set_path(None)
    assert panel.preview.page_count == 0
    panel.input_picker.set_path(small_pdf)
    qtbot.waitUntil(
        lambda: panel.preview._thumbnails.loaded_count == 5,
        timeout=10_000,
    )
    panel.shutdown()


def test_split_selection_mode_single_click_and_split(
    qtbot, small_pdf: Path, tmp_path: Path
) -> None:
    folder = tmp_path / "selected"
    panel = SplitPanel()
    qtbot.addWidget(panel)
    panel.resize(900, 650)
    panel.show()
    qtbot.waitExposed(panel)

    panel.input_picker.set_path(small_pdf)
    panel.output_picker.set_path(folder)
    assert panel.mode == MODE_RANGES

    # Selecting a page automatically switches Split by to Selection.
    panel.preview.doItemsLayout()
    model = panel.preview.model()
    first_rect = panel.preview.visualRect(model.index(0, 0))
    qtbot.mouseClick(panel.preview.viewport(), Qt.MouseButton.LeftButton, pos=first_rect.center())
    assert panel.mode == MODE_SELECTION
    assert panel.selected_pages() == [1]

    panel.clear_selection_button.click()
    assert not panel.run_button.isEnabled()
    assert "Select at least one page" in panel.validation_label.text()

    for row in (0, 1, 3):
        rect = panel.preview.visualRect(model.index(row, 0))
        qtbot.mouseClick(panel.preview.viewport(), Qt.MouseButton.LeftButton, pos=rect.center())

    assert panel.selected_pages() == [1, 2, 4]
    assert "1-2, 4" in panel.selection_summary_label.text()
    assert "2 files" in panel.validation_label.text()
    assert panel.run_button.isEnabled()

    # Clicking a selected page again deselects it without holding Ctrl.
    rect_first = panel.preview.visualRect(model.index(0, 0))
    qtbot.mouseClick(panel.preview.viewport(), Qt.MouseButton.LeftButton, pos=rect_first.center())
    assert panel.selected_pages() == [2, 4]

    panel.run_button.click()
    _wait_idle(qtbot, panel)

    assert [path.name for path in sorted(folder.iterdir())] == [
        "small_p2.pdf",
        "small_p4.pdf",
    ]

    # Select all / Clear buttons work and apply_settings keeps the selection.
    panel.select_all_button.click()
    assert panel.selected_pages() == [1, 2, 3, 4, 5]
    panel.apply_settings()
    assert panel.selected_pages() == [1, 2, 3, 4, 5]
    panel.clear_selection_button.click()
    assert panel.selected_pages() == []
    assert not panel.run_button.isEnabled()
    panel.shutdown()


def test_split_accepts_dropped_pdf(qtbot, small_pdf: Path) -> None:
    panel = SplitPanel()
    qtbot.addWidget(panel)
    panel.resize(900, 600)
    panel.show()

    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(small_pdf))])
    drop = QDropEvent(
        QPointF(20, 20),
        Qt.DropAction.CopyAction,
        mime,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    panel.dropEvent(drop)

    assert panel.input_picker.path == small_pdf
    assert panel.preview.page_count == 5
    panel.shutdown()


# -- compress ---------------------------------------------------------------


def test_compress_writes_output_and_shows_sizes(qtbot, small_pdf: Path, tmp_path: Path) -> None:
    target = tmp_path / "smaller.pdf"
    panel = CompressPanel()
    qtbot.addWidget(panel)
    panel.show()
    panel.input_picker.set_path(small_pdf)
    panel.output_picker.set_path(target)

    assert panel.sizes_label.text().startswith("Original size:")

    panel.run_button.click()
    _wait_idle(qtbot, panel)

    assert target.exists()
    assert "→" in panel.sizes_label.text()
    assert panel.open_folder_button.isVisible()
    panel.shutdown()


def test_compress_confirms_before_replacing(
    qtbot, small_pdf: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "existing.pdf"
    target.write_bytes(b"old")
    prompts = _answer_question(monkeypatch, QMessageBox.StandardButton.Yes)
    panel = CompressPanel()
    qtbot.addWidget(panel)
    panel.show()
    panel.input_picker.set_path(small_pdf)
    panel.output_picker.set_path(target)

    panel.run_button.click()
    _wait_idle(qtbot, panel)

    assert prompts
    assert _page_count(target) == 5
    panel.shutdown()


def test_compress_accepts_dropped_pdf(qtbot, small_pdf: Path) -> None:
    panel = CompressPanel()
    qtbot.addWidget(panel)
    panel.resize(900, 600)
    panel.show()

    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(small_pdf))])
    drop = QDropEvent(
        QPointF(20, 20),
        Qt.DropAction.CopyAction,
        mime,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    panel.dropEvent(drop)

    assert panel.input_picker.path == small_pdf
    assert panel.output_picker.path == small_pdf.parent / f"{small_pdf.stem}_compressed.pdf"
    assert panel.run_button.isEnabled()
    panel.shutdown()


# -- shared job plumbing ----------------------------------------------------


def _slow_job(progress, cancelled) -> None:
    progress(0, 10)
    for step in range(1, 101):
        if cancelled():
            raise OperationCancelled("Cancelled.")
        time.sleep(0.01)
        progress(step, 100)


def test_job_panel_blocks_double_submit(qtbot) -> None:
    panel = MergePanel()
    qtbot.addWidget(panel)
    panel.show()

    assert panel.start_job(_slow_job) is True
    assert panel.is_busy
    assert panel.start_job(_slow_job) is False
    assert not panel.run_button.isEnabled()

    panel.cancel_button.click()
    _wait_idle(qtbot, panel)
    assert panel.status_label.text().startswith("Cancelled")
    panel.shutdown()


def test_cancel_emits_signal_and_reenables_form(qtbot) -> None:
    panel = MergePanel()
    qtbot.addWidget(panel)
    panel.show()

    with qtbot.waitSignal(panel.job_cancelled, timeout=5000):
        panel.start_job(_slow_job)
        panel.cancel_button.click()
    _wait_idle(qtbot, panel)

    assert not panel.is_busy
    assert panel.add_button.isEnabled()
    panel.shutdown()


def test_main_window_cancels_running_jobs_on_close(qtbot) -> None:
    window = MainWindow()
    qtbot.addWidget(window)
    window.show()
    window.merge_panel.start_job(_slow_job)
    assert window.merge_panel.is_busy

    window.close()

    assert not window.merge_panel.is_busy


def test_tool_tabs_disable_editor_actions(qtbot, small_pdf: Path) -> None:
    window = MainWindow()
    qtbot.addWidget(window)
    window.show()
    window.open_pdf(small_pdf)
    window.view.select_rows([0])
    assert window.rotate_right_action.isEnabled()
    assert window._page_label.isVisible()

    window.sidebar.setCurrentRow(1)

    assert not window._page_label.isVisible()
    assert not window.rotate_right_action.isEnabled()
    assert not window.delete_action.isEnabled()

    window.sidebar.setCurrentRow(0)

    assert window._page_label.isVisible()
    assert window.rotate_right_action.isEnabled()
    window.close()
