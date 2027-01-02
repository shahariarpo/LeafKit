"""Tests for page editing, undo/redo, saving, prompts, and drag/drop."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pikepdf
import pytest
from PySide6.QtCore import QMimeData, QPoint, QPointF, Qt, QUrl
from PySide6.QtGui import QDragEnterEvent, QDragLeaveEvent, QDragMoveEvent, QDropEvent, QKeySequence
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

from leafkit.core.pagedoc import PagePlan
from leafkit.ui.main_window import MainWindow
from leafkit.ui.thumbnail_view import PAGE_MIME_TYPE, PageThumbnailDelegate


def _layout(path: Path) -> list[tuple[float, int]]:
    with pikepdf.open(path) as pdf:
        return [(float(page.MediaBox[2]), int(page.get("/Rotate", 0))) for page in pdf.pages]


def _sha(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _open(qtbot, pdf: Path) -> MainWindow:
    window = MainWindow()
    qtbot.addWidget(window)
    window.show()
    window.open_pdf(pdf)
    return window


def _save_dialog(monkeypatch: pytest.MonkeyPatch, target: Path) -> None:
    monkeypatch.setattr(
        QFileDialog,
        "getSaveFileName",
        staticmethod(lambda *args, **kwargs: (str(target), "PDF files (*.pdf)")),
    )


def _answer_question(monkeypatch: pytest.MonkeyPatch, answer: QMessageBox.StandardButton) -> None:
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *args, **kwargs: answer))


def _answer_warning(monkeypatch: pytest.MonkeyPatch, answer: QMessageBox.StandardButton) -> None:
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda *args, **kwargs: answer))


def _capture_critical(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    messages: list[str] = []

    def fake(*args: object, **kwargs: object) -> QMessageBox.StandardButton:
        messages.append(str(args[2]))
        return QMessageBox.StandardButton.Ok

    monkeypatch.setattr(QMessageBox, "critical", staticmethod(fake))
    return messages


def _capture_information(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    messages: list[str] = []

    def fake(*args: object, **kwargs: object) -> QMessageBox.StandardButton:
        messages.append(str(args[2]))
        return QMessageBox.StandardButton.Ok

    monkeypatch.setattr(QMessageBox, "information", staticmethod(fake))
    return messages


def _drop_event(position: QPoint, mime: QMimeData) -> QDropEvent:
    return QDropEvent(
        QPointF(position),
        Qt.DropAction.MoveAction,
        mime,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )


def _drag_enter(position: QPoint, mime: QMimeData) -> QDragEnterEvent:
    return QDragEnterEvent(
        QPointF(position),
        Qt.DropAction.CopyAction,
        mime,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )


# -- open ------------------------------------------------------------------


def test_opening_a_pdf_shows_pages(qtbot, small_pdf: Path) -> None:
    window = _open(qtbot, small_pdf)

    assert window.plan is not None
    assert window.view.page_count == 5
    assert not window.is_dirty
    assert small_pdf.name in window.windowTitle()
    assert "5 pages" in window._page_label.text()


def test_corrupt_pdf_shows_error_and_keeps_window_empty(
    qtbot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    messages = _capture_critical(monkeypatch)
    bad = tmp_path / "bad.pdf"
    bad.write_bytes(b"not a pdf at all")
    window = MainWindow()
    qtbot.addWidget(window)
    window.show()

    window.open_pdf(bad)

    assert window.plan is None
    assert messages and "readable PDF" in messages[0]
    assert window.windowTitle() == "LeafKit"


def test_encrypted_pdf_shows_error(qtbot, small_pdf: Path, monkeypatch) -> None:
    messages = _capture_critical(monkeypatch)
    window = MainWindow()
    qtbot.addWidget(window)
    window.show()
    encrypted = small_pdf.with_name("locked.pdf")
    pdf = pikepdf.new()
    pdf.add_blank_page()
    pdf.save(encrypted, encryption=pikepdf.Encryption(owner="o", user="u"))
    try:
        window.open_pdf(encrypted)

        assert window.plan is None
        assert messages and "password-protected" in messages[0]
    finally:
        encrypted.unlink(missing_ok=True)
        window.view.shutdown()


# -- rotate ----------------------------------------------------------------


def test_rotate_right_marks_dirty_and_updates_plan(qtbot, small_pdf: Path) -> None:
    window = _open(qtbot, small_pdf)
    window.view.select_rows([0])

    window.rotate_selected(90)

    assert window.plan is not None
    assert window.plan.rotation_for(0) == 90
    assert window.is_dirty
    assert "•" in window.windowTitle()
    assert window.undo_stack.count() == 1
    assert window.undo_stack.undoText() == "Rotate right"


def test_rotate_left_wraps_to_270(qtbot, small_pdf: Path) -> None:
    window = _open(qtbot, small_pdf)
    window.view.select_rows([0])

    window.rotate_selected(-90)

    assert window.plan is not None
    assert window.plan.rotation_for(0) == 270


def test_rotate_applies_to_every_selected_page(qtbot, small_pdf: Path) -> None:
    window = _open(qtbot, small_pdf)
    window.view.select_rows([0, 2, 4])

    window.rotate_selected(180)

    assert window.plan is not None
    assert [window.plan.rotation_for(row) for row in (0, 2, 4)] == [180, 180, 180]


def test_rotate_does_nothing_without_a_selection(qtbot, small_pdf: Path) -> None:
    window = _open(qtbot, small_pdf)

    window.rotate_selected(90)

    assert window.undo_stack.count() == 0
    assert not window.is_dirty


def test_thumbnail_turns_landscape_after_rotation(qtbot, small_pdf: Path) -> None:
    window = _open(qtbot, small_pdf)
    model = window.view.model()
    qtbot.waitUntil(lambda: model.loaded_count > 0, timeout=5000)
    window.view.select_rows([0])

    window.rotate_selected(90)
    qtbot.waitUntil(
        lambda: (
            model.data(model.index(0), Qt.ItemDataRole.DecorationRole).width()
            > model.data(model.index(0), Qt.ItemDataRole.DecorationRole).height()
        ),
        timeout=5000,
    )

    pixmap = model.data(model.index(0), Qt.ItemDataRole.DecorationRole)
    assert pixmap.width() > pixmap.height()


# -- delete and reorder ----------------------------------------------------


def test_delete_removes_selected_rows_and_undo_restores(qtbot, small_pdf: Path) -> None:
    window = _open(qtbot, small_pdf)
    window.view.select_rows([1, 3])

    window.delete_selected()

    assert window.view.page_count == 3
    assert window.undo_stack.canUndo()
    window.undo_stack.undo()
    assert window.view.page_count == 5
    window.undo_stack.redo()
    assert window.view.page_count == 3


def test_deleting_every_page_explains_the_problem(
    qtbot, small_pdf: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    messages = _capture_information(monkeypatch)
    window = _open(qtbot, small_pdf)
    window.view.selectAll()

    window.delete_selected()

    assert window.view.page_count == 5
    assert not window.is_dirty
    assert messages and "at least one page" in messages[0]


def test_move_selected_to_reorders_pages(qtbot, varied_pdf: Path) -> None:
    window = _open(qtbot, varied_pdf)
    window.view.select_rows([2])

    window.move_selected_to(0)

    assert window.plan is not None
    assert [entry.page for entry in window.plan.entries] == [2, 0, 1]
    assert window.view.selected_rows() == [0]
    window.undo_stack.undo()
    assert window.plan is not None
    assert [entry.page for entry in window.plan.entries] == [0, 1, 2]


def test_move_rejects_position_past_the_end(qtbot, small_pdf: Path, monkeypatch) -> None:
    messages = _capture_information(monkeypatch)
    window = _open(qtbot, small_pdf)
    window.view.select_rows([0])

    window.move_selected_to(99)

    assert messages
    assert window.undo_stack.count() == 0


def test_edit_selection_survives_undo(qtbot, small_pdf: Path) -> None:
    window = _open(qtbot, small_pdf)
    window.view.select_rows([1, 2])
    window.delete_selected()
    window.undo_stack.undo()

    assert set(window.view.selected_rows()) <= {1, 2}


# -- drag and drop ---------------------------------------------------------


def test_drop_target_between_items(qtbot, small_pdf: Path) -> None:
    window = _open(qtbot, small_pdf)
    view = window.view
    qtbot.wait(20)
    rect = view.visualRect(view.model().index(1))

    assert view._drop_target(rect.topLeft() + QPoint(2, 2)) == 1
    assert view._drop_target(rect.center() - QPoint(2, 0)) == 1
    assert view._drop_target(rect.center() + QPoint(2, 0)) == 2
    assert view._drop_target(QPoint(5000, 5000)) == view.page_count


def test_internal_drop_emits_target_and_reorders(qtbot, small_pdf: Path) -> None:
    window = _open(qtbot, small_pdf)
    view = window.view
    qtbot.wait(20)
    view.select_rows([0])
    mime = QMimeData()
    mime.setData(PAGE_MIME_TYPE, b"0")
    rect = view.visualRect(view.model().index(2))
    received: list[int] = []
    view.pages_dropped.connect(received.append)

    view.dropEvent(_drop_event(rect.center() + QPoint(rect.width() // 2, 0), mime))

    assert received == [3]
    assert window.plan is not None
    assert [entry.page for entry in window.plan.entries] == [1, 2, 0, 3, 4]


def test_dropping_a_pdf_file_opens_it(qtbot, small_pdf: Path, varied_pdf: Path) -> None:
    window = _open(qtbot, small_pdf)
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(varied_pdf))])

    window.view.dropEvent(_drop_event(QPoint(10, 10), mime))

    assert window.plan is not None
    assert window.plan.source == varied_pdf
    assert window.view.page_count == 3


def test_real_drop_events_reach_the_thumbnail_view(
    qtbot, small_pdf: Path, varied_pdf: Path
) -> None:
    window = _open(qtbot, small_pdf)
    view = window.view
    assert view.viewport().acceptDrops()
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(varied_pdf))])

    enter = _drag_enter(QPoint(10, 10), mime)
    QApplication.sendEvent(view.viewport(), enter)
    assert enter.isAccepted()

    QApplication.sendEvent(view.viewport(), _drop_event(QPoint(10, 10), mime))

    assert window.plan is not None
    assert window.plan.source == varied_pdf
    assert window.view.page_count == 3


def test_dropping_a_pdf_anywhere_on_the_window_opens_it(
    qtbot, small_pdf: Path, varied_pdf: Path
) -> None:
    window = _open(qtbot, small_pdf)
    window.pages.setCurrentWidget(window.merge_panel)
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(varied_pdf))])

    enter = _drag_enter(QPoint(10, 10), mime)
    QApplication.sendEvent(window, enter)
    assert enter.isAccepted()
    QApplication.sendEvent(window, _drop_event(QPoint(10, 10), mime))

    assert window.plan is not None
    assert window.plan.source == varied_pdf
    assert window.pages.currentWidget() is window.view


def test_pages_dropped_signal_reorders(qtbot, small_pdf: Path) -> None:
    window = _open(qtbot, small_pdf)
    window.view.select_rows([3])

    window.view.pages_dropped.emit(0)

    assert window.plan is not None
    assert [entry.page for entry in window.plan.entries] == [3, 0, 1, 2, 4]


def test_drop_in_gap_between_items_inserts_between_them(qtbot, small_pdf: Path) -> None:
    window = _open(qtbot, small_pdf)
    view = window.view
    view.resize(1200, 600)
    qtbot.wait(20)
    rect0 = view.visualRect(view.model().index(0))
    rect1 = view.visualRect(view.model().index(1))
    gap_point = QPoint((rect0.right() + rect1.left()) // 2, rect0.center().y())

    assert view._drop_target(gap_point) == 1


def test_dragging_to_empty_space_moves_page_to_bottom(qtbot, small_pdf: Path) -> None:
    window = _open(qtbot, small_pdf)
    view = window.view
    qtbot.wait(20)
    view.select_rows([0])
    mime = QMimeData()
    mime.setData(PAGE_MIME_TYPE, b"0")

    empty_space = QPoint(view.viewport().width() - 10, view.viewport().height() - 10)
    # The QPointF overload is the non-deprecated QDragMoveEvent constructor;
    # the QPoint overload is deprecated in Qt 6.12.
    move = QDragMoveEvent(
        QPointF(empty_space),
        Qt.DropAction.MoveAction,
        mime,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    view.dragMoveEvent(move)
    assert move.isAccepted()
    assert view._drop_indicator_rect is not None
    assert view._drop_indicator_end is True

    view.dropEvent(_drop_event(empty_space, mime))

    assert view._drop_indicator_rect is None
    assert window.plan is not None
    assert [entry.page for entry in window.plan.entries] == [1, 2, 3, 4, 0]
    assert view.selected_rows() == [4]


def test_drag_leave_clears_drop_indicator(qtbot, small_pdf: Path) -> None:
    window = _open(qtbot, small_pdf)
    view = window.view
    qtbot.wait(20)
    mime = QMimeData()
    mime.setData(PAGE_MIME_TYPE, b"0")
    rect = view.visualRect(view.model().index(1))

    move = QDragMoveEvent(
        QPointF(rect.center()),
        Qt.DropAction.MoveAction,
        mime,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    view.dragMoveEvent(move)
    assert view._drop_indicator_rect is not None

    view.dragLeaveEvent(QDragLeaveEvent())
    assert view._drop_indicator_rect is None
    assert view._drop_indicator_end is False


def test_failed_move_snaps_back_to_original_position(
    qtbot, small_pdf: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    messages = _capture_information(monkeypatch)
    window = _open(qtbot, small_pdf)
    view = window.view
    view.select_rows([1])
    view._dragging_rows = {1}

    window.move_selected_to(99)

    assert messages
    assert window.undo_stack.count() == 0
    assert view.selected_rows() == [1]
    assert view.dragging_rows == frozenset()
    assert [entry.page for entry in window.plan.entries] == [0, 1, 2, 3, 4]


def test_drop_noop_snaps_back_and_ignores_drop(qtbot, small_pdf: Path) -> None:
    window = _open(qtbot, small_pdf)
    view = window.view
    qtbot.wait(20)
    view.select_rows([0])
    mime = QMimeData()
    mime.setData(PAGE_MIME_TYPE, b"0")
    rect0 = view.visualRect(view.model().index(0))
    drop = _drop_event(rect0.center() - QPoint(4, 0), mime)

    view.dropEvent(drop)

    assert not drop.isAccepted()
    assert window.undo_stack.count() == 0
    assert view.selected_rows() == [0]
    assert view.dragging_rows == frozenset()


def test_delegate_renders_clear_selection_difference(qtbot, small_pdf: Path) -> None:
    from PySide6.QtGui import QImage, QPainter
    from PySide6.QtWidgets import QStyle, QStyleOptionViewItem

    window = _open(qtbot, small_pdf)
    view = window.view
    assert isinstance(view.itemDelegate(), PageThumbnailDelegate)
    index = view.model().index(0)
    option = QStyleOptionViewItem()
    option.initFrom(view)
    from PySide6.QtCore import QRect

    size = view.itemDelegate().sizeHint(option, index)
    option.rect = QRect(0, 0, size.width(), size.height())

    unselected_img = QImage(size, QImage.Format.Format_ARGB32)
    unselected_img.fill(Qt.GlobalColor.transparent)
    p1 = QPainter(unselected_img)
    view.itemDelegate().paint(p1, option, index)
    p1.end()

    option.state |= QStyle.StateFlag.State_Selected
    selected_img = QImage(size, QImage.Format.Format_ARGB32)
    selected_img.fill(Qt.GlobalColor.transparent)
    p2 = QPainter(selected_img)
    view.itemDelegate().paint(p2, option, index)
    p2.end()

    assert unselected_img != selected_img


# -- save ------------------------------------------------------------------


def test_save_as_writes_edited_file_and_clears_dirty(
    qtbot,
    varied_pdf: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    window = _open(qtbot, varied_pdf)
    window.view.select_rows([1])
    window.rotate_selected(90)
    window.move_selected_to(0)
    target = tmp_path / "result.pdf"
    _save_dialog(monkeypatch, target)

    assert window.save_as() is True

    assert target.exists()
    # 792-wide page rotated 90 degrees, then moved to the front.
    assert _layout(target) == [(792.0, 90), (612.0, 0), (400.0, 0)]
    assert not window.is_dirty
    assert "•" not in window.windowTitle()


def test_save_as_refuses_to_replace_without_confirmation(
    qtbot, small_pdf: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "keep.pdf"
    target.write_bytes(b"untouched")
    _save_dialog(monkeypatch, target)
    _answer_question(monkeypatch, QMessageBox.StandardButton.No)
    window = _open(qtbot, small_pdf)
    window.view.select_rows([0])
    window.rotate_selected(90)

    assert window.save_as() is False

    assert target.read_bytes() == b"untouched"
    assert window.is_dirty


def test_save_as_replaces_when_confirmed(
    qtbot, small_pdf: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "replace.pdf"
    target.write_bytes(b"old")
    _save_dialog(monkeypatch, target)
    _answer_question(monkeypatch, QMessageBox.StandardButton.Yes)
    window = _open(qtbot, small_pdf)
    window.view.select_rows([0])
    window.rotate_selected(90)

    assert window.save_as() is True
    assert _layout(target)[0][1] == 90


def test_save_refuses_to_overwrite_the_source(
    qtbot,
    small_pdf: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    before = _sha(small_pdf)
    messages = _capture_critical(monkeypatch)
    _save_dialog(monkeypatch, small_pdf)
    _answer_question(monkeypatch, QMessageBox.StandardButton.Yes)
    window = _open(qtbot, small_pdf)
    window.view.select_rows([0])
    window.rotate_selected(90)

    assert window.save_as() is False

    assert _sha(small_pdf) == before
    assert messages
    assert window.is_dirty


def test_save_uses_the_last_target_after_save_as(
    qtbot, small_pdf: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "once.pdf"
    _save_dialog(monkeypatch, target)
    window = _open(qtbot, small_pdf)
    window.view.select_rows([0])
    window.rotate_selected(90)
    window.save_as()
    window.view.select_rows([1])
    window.rotate_selected(180)

    assert window.save() is True
    assert _layout(target)[1][1] == 180


def test_edited_output_renders_in_pdfium(
    qtbot, varied_pdf: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import pypdfium2 as pdfium

    target = tmp_path / "render.pdf"
    _save_dialog(monkeypatch, target)
    window = _open(qtbot, varied_pdf)
    window.view.select_rows([0])
    window.rotate_selected(90)
    window.save_as()

    document = pdfium.PdfDocument(str(target))
    try:
        bitmap = document[0].render(scale=0.2)
        # 612x500 portrait after a quarter turn.
        assert bitmap.height > bitmap.width
    finally:
        document.close()


# -- prompts and shortcuts -------------------------------------------------


def test_closing_with_unsaved_changes_can_be_cancelled(
    qtbot, small_pdf: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = _open(qtbot, small_pdf)
    window.view.select_rows([0])
    window.rotate_selected(90)
    _answer_warning(monkeypatch, QMessageBox.StandardButton.Cancel)

    window.close()

    assert window.isVisible()
    # Leave no live render thread behind for pytest-qt's teardown.
    _answer_warning(monkeypatch, QMessageBox.StandardButton.Discard)
    window.close()


def test_closing_discards_when_confirmed(
    qtbot, small_pdf: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = _open(qtbot, small_pdf)
    window.view.select_rows([0])
    window.rotate_selected(90)
    _answer_warning(monkeypatch, QMessageBox.StandardButton.Discard)

    window.close()

    assert not window.isVisible()


def test_opening_another_file_asks_about_unsaved_changes(
    qtbot, small_pdf: Path, varied_pdf: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = _open(qtbot, small_pdf)
    window.view.select_rows([0])
    window.rotate_selected(90)
    _answer_warning(monkeypatch, QMessageBox.StandardButton.Discard)

    window.open_pdf(varied_pdf)

    assert window.plan is not None
    assert window.plan.source == varied_pdf
    assert window.undo_stack.count() == 0
    assert not window.is_dirty


def test_opening_can_be_cancelled(
    qtbot, small_pdf: Path, varied_pdf: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = _open(qtbot, small_pdf)
    window.view.select_rows([0])
    window.rotate_selected(90)
    _answer_warning(monkeypatch, QMessageBox.StandardButton.Cancel)

    window.open_pdf(varied_pdf)

    assert window.plan is not None
    assert window.plan.source == small_pdf
    _answer_warning(monkeypatch, QMessageBox.StandardButton.Discard)
    window.close()


def test_actions_need_a_document_and_a_selection(qtbot, small_pdf: Path) -> None:
    window = MainWindow()
    qtbot.addWidget(window)
    window.show()

    assert not window.rotate_right_action.isEnabled()
    assert not window.delete_action.isEnabled()
    assert not window.save_action.isEnabled()

    window.open_pdf(small_pdf)

    assert not window.rotate_right_action.isEnabled()
    assert not window.delete_action.isEnabled()
    assert window.select_all_action.isEnabled()

    window.view.select_rows([0])

    assert window.rotate_right_action.isEnabled()
    assert window.delete_action.isEnabled()
    assert not window.save_action.isEnabled()

    window.rotate_selected(90)

    assert window.save_action.isEnabled()


def test_common_shortcuts_are_registered(qtbot, small_pdf: Path) -> None:
    window = _open(qtbot, small_pdf)

    assert window.open_action.shortcut() == QKeySequence(QKeySequence.StandardKey.Open)
    assert window.rotate_right_action.shortcut() == QKeySequence("Ctrl+R")
    assert window.rotate_left_action.shortcut() == QKeySequence("Ctrl+Shift+R")
    assert window.delete_action.shortcut() == QKeySequence(QKeySequence.StandardKey.Delete)
    assert window.undo_action.shortcut() == QKeySequence(QKeySequence.StandardKey.Undo)
    assert window.view.thumbnail_width > 0


def test_page_plan_is_read_only_for_the_window(qtbot, small_pdf: Path) -> None:
    window = _open(qtbot, small_pdf)
    original: PagePlan = window.plan  # type: ignore[assignment]
    window.view.select_rows([0])
    window.rotate_selected(90)

    assert original.rotation_for(0) == 0


def test_editing_preserves_scroll_position_and_cached_thumbnails(qtbot, large_pdf: Path) -> None:
    window = _open(qtbot, large_pdf)
    window.resize(700, 500)
    bar = window.view.verticalScrollBar()
    qtbot.waitUntil(lambda: bar.maximum() > 500, timeout=5000)

    target_scroll = min(600, bar.maximum())
    bar.setValue(target_scroll)
    qtbot.waitUntil(lambda: window.view.model().loaded_count > 0, timeout=5000)

    model = window.view.model()
    resets: list[None] = []
    model.modelReset.connect(lambda: resets.append(None))

    visible = window.view._visible_pages()
    row = visible[len(visible) // 2]
    window.view.select_rows([row])

    window.rotate_selected(90)
    assert resets == []
    assert bar.value() == target_scroll
    assert model.loaded_count > 0

    window.move_selected_to(row + 2)
    assert resets == []
    assert bar.value() == target_scroll

    window.delete_selected()
    assert resets == []
    assert bar.value() > 0

    window.undo_stack.undo()
    assert resets == []
    assert bar.value() > 0
