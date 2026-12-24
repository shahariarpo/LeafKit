"""Tests for lazy thumbnail loading, caches, and zoom."""

from __future__ import annotations

import io
import time
from pathlib import Path

import pytest
from PIL import Image
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QPixmap, QWheelEvent
from PySide6.QtWidgets import QApplication

from leafkit.core.pagedoc import PageEntry, PagePlan
from leafkit.ui.thumbnail_view import (
    SCROLL_ANIMATION_MS,
    SCROLL_SPEED_FACTOR,
    PageThumbnailModel,
    ThumbnailView,
)


def _plan(path: Path, pages: int) -> PagePlan:
    return PagePlan(path, tuple(PageEntry(page) for page in range(pages)))


def _png_bytes(width: int = 40) -> bytes:
    image = Image.new("RGB", (width, width * 2 // 1), (120, 140, 160))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def test_placeholder_is_shown_immediately(qtbot, small_pdf: Path) -> None:
    view = ThumbnailView()
    qtbot.addWidget(view)
    view.resize(900, 600)
    view.show()

    view.open_pdf(small_pdf)
    model = view.model()
    placeholder = model.data(model.index(0), Qt.ItemDataRole.DecorationRole)

    assert isinstance(placeholder, QPixmap)
    assert not placeholder.isNull()
    assert view.page_count == 5
    view.shutdown()


def test_loaded_thumbnail_replaces_placeholder(qtbot, small_pdf: Path) -> None:
    view = ThumbnailView()
    qtbot.addWidget(view)
    view.resize(900, 600)
    view.show()

    view.open_pdf(small_pdf)
    model = view.model()
    qtbot.waitUntil(lambda: model.loaded_count > 0, timeout=5000)

    pixmap = model.data(model.index(0), Qt.ItemDataRole.DecorationRole)
    assert isinstance(pixmap, QPixmap)
    assert pixmap.width() == model.page_width
    view.shutdown()


def test_only_visible_pages_are_requested(qtbot, large_pdf: Path) -> None:
    view = ThumbnailView()
    qtbot.addWidget(view)
    view.resize(700, 500)
    view.show()

    view.open_pdf(large_pdf)
    qtbot.wait(100)
    model = view.model()

    assert model.page_count == 500
    loaded = model.loaded_count
    # A 700x500 viewport fits a couple of rows; the margin keeps a small
    # window around it warm, but never the whole 500-page document.
    assert 0 < loaded < 60
    assert 499 not in model.pending_pages
    assert model.data(model.index(499), Qt.ItemDataRole.ToolTipRole) == "Page 500"
    view.shutdown()


def test_select_all_selects_every_page(qtbot, small_pdf: Path) -> None:
    view = ThumbnailView()
    qtbot.addWidget(view)
    view.resize(900, 600)
    view.show()
    view.open_pdf(small_pdf)

    view.selectAll()

    assert len(view.selectionModel().selectedIndexes()) == 5
    view.shutdown()


def test_zoom_changes_width_and_invalidates_thumbnails(qtbot, small_pdf: Path) -> None:
    view = ThumbnailView()
    qtbot.addWidget(view)
    view.resize(900, 600)
    view.show()
    view.open_pdf(small_pdf)
    model = view.model()
    previous_generation = model.generation

    view.set_thumbnail_width(260)

    assert model.page_width == 260
    assert model.generation > previous_generation
    assert model.loaded_count == 0
    assert view.iconSize().width() == 260
    view.shutdown()


def test_model_rejects_stale_thumbnails(qtbot) -> None:
    model = PageThumbnailModel()
    model.set_plan(_plan(Path("dummy.pdf"), 3))
    stale_generation = model.generation
    model.set_page_width(240)

    model.apply_thumbnail(0, stale_generation, _png_bytes())

    assert model.loaded_count == 0


def test_model_caches_are_bounded(qtbot) -> None:
    model = PageThumbnailModel(max_cached_pixmaps=5)
    model.set_plan(_plan(Path("dummy.pdf"), 20))
    png = _png_bytes()

    for page in range(20):
        model.apply_thumbnail(page, model.generation, png)

    assert model.loaded_count == 5


def test_scrolling_all_500_pages_stays_bounded(qtbot, large_pdf: Path) -> None:
    model = PageThumbnailModel(max_cached_pixmaps=60)
    model.set_plan(_plan(large_pdf, 500))
    png = _png_bytes()
    started = time.perf_counter()

    for window_start in range(0, 500, 25):
        pages = list(range(window_start, min(500, window_start + 25)))
        model.pages_to_request(pages)
        for page in pages:
            model.apply_thumbnail(page, model.generation, png)

    for row in range(500):
        model.data(model.index(row), Qt.ItemDataRole.DecorationRole)

    elapsed = time.perf_counter() - started
    assert model.loaded_count <= 60
    assert elapsed < 5.0


def _send_wheel(
    view: ThumbnailView,
    *,
    angle: tuple[int, int] = (0, 0),
    pixels: tuple[int, int] = (0, 0),
) -> None:
    """Deliver a synthetic wheel event without depending on real hardware."""
    position = QPointF(20, 20)
    event = QWheelEvent(
        position,
        position,
        QPoint(*pixels),
        QPoint(*angle),
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.NoScrollPhase,
        False,
    )
    # Wheel events are delivered to the scroll area's viewport in real use.
    QApplication.sendEvent(view.viewport(), event)


def _open_scrollable_view(qtbot, large_pdf: Path) -> ThumbnailView:
    view = ThumbnailView()
    qtbot.addWidget(view)
    view.resize(700, 500)
    view.show()
    view.open_pdf(large_pdf)
    view.verticalScrollBar().setValue(0)
    # Let the initial show/resize settle so it cannot cancel the animation.
    qtbot.wait(50)
    return view


def test_wheel_scroll_animates_to_target(qtbot, large_pdf: Path) -> None:
    lines = QApplication.wheelScrollLines()
    if lines <= 0:
        pytest.skip("wheel scrolling is disabled in this Qt environment")
    view = _open_scrollable_view(qtbot, large_pdf)
    bar = view.verticalScrollBar()
    expected = round(SCROLL_SPEED_FACTOR * lines * bar.singleStep())

    # Negative angle delta is a wheel roll downward in Qt.
    _send_wheel(view, angle=(0, -120))

    assert view._scroll_target == expected
    assert view._scroll_bar is bar
    assert view._scroll_timer.isActive()
    assert bar.value() < expected  # no instant jump before the event loop runs
    qtbot.waitUntil(lambda: bar.value() == expected, timeout=SCROLL_ANIMATION_MS + 1000)
    assert view._scroll_target is None
    view.shutdown()


def test_positive_wheel_angle_scrolls_up(qtbot, large_pdf: Path) -> None:
    lines = QApplication.wheelScrollLines()
    if lines <= 0:
        pytest.skip("wheel scrolling is disabled in this Qt environment")
    view = _open_scrollable_view(qtbot, large_pdf)
    bar = view.verticalScrollBar()
    step = round(SCROLL_SPEED_FACTOR * lines * bar.singleStep())
    bar.setValue(3000)

    _send_wheel(view, angle=(0, 120))

    assert view._scroll_target == 3000 - step
    qtbot.waitUntil(
        lambda: bar.value() == 3000 - step,
        timeout=SCROLL_ANIMATION_MS + 1000,
    )
    view.shutdown()


def test_consecutive_wheel_notches_extend_the_same_scroll(qtbot, large_pdf: Path) -> None:
    lines = QApplication.wheelScrollLines()
    if lines <= 0:
        pytest.skip("wheel scrolling is disabled in this Qt environment")
    view = _open_scrollable_view(qtbot, large_pdf)
    bar = view.verticalScrollBar()
    expected = 2 * round(SCROLL_SPEED_FACTOR * lines * bar.singleStep())

    _send_wheel(view, angle=(0, -120))
    _send_wheel(view, angle=(0, -120))

    assert view._scroll_target == expected
    qtbot.waitUntil(lambda: bar.value() == expected, timeout=SCROLL_ANIMATION_MS + 1000)
    view.shutdown()


def test_opposite_wheel_notch_cancels_pending_scroll(qtbot, large_pdf: Path) -> None:
    view = _open_scrollable_view(qtbot, large_pdf)
    bar = view.verticalScrollBar()
    bar.setValue(1000)

    _send_wheel(view, angle=(0, -120))
    assert view._scroll_target is not None and view._scroll_target > 1000

    _send_wheel(view, angle=(0, 120))
    assert view._scroll_target is None
    assert not view._scroll_timer.isActive()
    stopped_at = bar.value()
    qtbot.wait(SCROLL_ANIMATION_MS + 50)
    assert bar.value() == stopped_at
    view.shutdown()


def test_trackpad_pixel_delta_scrolls_in_qt_direction(qtbot, large_pdf: Path) -> None:
    view = _open_scrollable_view(qtbot, large_pdf)
    bar = view.verticalScrollBar()
    expected_down = round(80 * SCROLL_SPEED_FACTOR)

    # Negative pixel delta scrolls downward in Qt, matching angleDelta().
    _send_wheel(view, pixels=(0, -80))

    assert view._scroll_target == expected_down
    qtbot.waitUntil(lambda: bar.value() == expected_down, timeout=SCROLL_ANIMATION_MS + 1000)

    _send_wheel(view, pixels=(0, 40))

    expected_up = expected_down - round(40 * SCROLL_SPEED_FACTOR)
    assert view._scroll_target == expected_up
    qtbot.waitUntil(lambda: bar.value() == expected_up, timeout=SCROLL_ANIMATION_MS + 1000)
    view.shutdown()


def test_fractional_wheel_angle_is_not_dropped(qtbot, large_pdf: Path) -> None:
    lines = QApplication.wheelScrollLines()
    if lines <= 0:
        pytest.skip("wheel scrolling is disabled in this Qt environment")
    view = _open_scrollable_view(qtbot, large_pdf)
    bar = view.verticalScrollBar()
    expected = round(15 / 120 * lines * SCROLL_SPEED_FACTOR * (bar.singleStep() or 1))

    _send_wheel(view, angle=(0, -15))

    assert view._scroll_target == expected
    qtbot.waitUntil(lambda: bar.value() == expected, timeout=SCROLL_ANIMATION_MS + 1000)
    view.shutdown()


def test_manual_scroll_cancels_the_animation(qtbot, large_pdf: Path) -> None:
    view = _open_scrollable_view(qtbot, large_pdf)
    bar = view.verticalScrollBar()

    _send_wheel(view, pixels=(0, -400))
    assert view._scroll_target == round(400 * SCROLL_SPEED_FACTOR)
    bar.sliderPressed.emit()

    assert view._scroll_target is None
    assert not view._scroll_timer.isActive()
    stopped_at = bar.value()
    qtbot.wait(SCROLL_ANIMATION_MS + 50)
    assert bar.value() == stopped_at
    view.shutdown()


def test_reloading_or_zooming_cancels_the_animation(qtbot, large_pdf: Path) -> None:
    view = _open_scrollable_view(qtbot, large_pdf)

    _send_wheel(view, pixels=(0, -400))
    view.set_thumbnail_width(240)
    assert view._scroll_target is None
    assert not view._scroll_timer.isActive()

    _send_wheel(view, pixels=(0, -400))
    view.set_plan(view._thumbnails.plan)
    assert view._scroll_target is None
    assert view.verticalScrollBar().value() == 0
    view.shutdown()


def test_scroll_frame_interval_tracks_screen_refresh_rate(qtbot, monkeypatch) -> None:
    view = ThumbnailView()
    qtbot.addWidget(view)

    class _FakeScreen:
        def __init__(self, rate: float) -> None:
            self._rate = rate

        def refreshRate(self) -> float:
            return self._rate

    for rate, expected_ms in [
        (60.0, 16),
        (120.0, 8),
        (144.0, 6),
        (240.0, 4),
        (360.0, 4),
        (0.0, 16),
    ]:
        monkeypatch.setattr(view, "screen", lambda r=rate: _FakeScreen(r))
        assert view._scroll_frame_interval_ms() == expected_ms

    monkeypatch.setattr(view, "screen", lambda: None)
    assert view._scroll_frame_interval_ms() == 16
    view.shutdown()


def test_deferred_zoom_shows_skeleton_until_released(qtbot, small_pdf: Path) -> None:
    view = ThumbnailView()
    qtbot.addWidget(view)
    view.resize(900, 600)
    view.show()
    view.open_pdf(small_pdf)
    model = view.model()
    qtbot.waitUntil(lambda: model.loaded_count > 0, timeout=5000)

    view.set_thumbnail_width(240, defer_render=True)
    qtbot.wait(50)

    assert model.page_width == 240
    assert view.iconSize().width() == 240
    assert model.loaded_count == 0
    assert model.pending_pages == frozenset()
    placeholder = model.data(model.index(0), Qt.ItemDataRole.DecorationRole)
    assert isinstance(placeholder, QPixmap)
    assert placeholder.width() == 240

    view.set_thumbnail_width(240, defer_render=False)
    qtbot.waitUntil(lambda: model.loaded_count > 0, timeout=5000)
    pixmap = model.data(model.index(0), Qt.ItemDataRole.DecorationRole)
    assert isinstance(pixmap, QPixmap)
    assert pixmap.width() == 240
    view.shutdown()


def test_zoom_slider_drag_defers_rendering_until_release(qtbot, small_pdf: Path) -> None:
    from leafkit.ui.main_window import MainWindow

    window = MainWindow()
    qtbot.addWidget(window)
    window.resize(900, 600)
    window.show()
    window.open_pdf(small_pdf)
    model = window.view.model()
    qtbot.waitUntil(lambda: model.loaded_count > 0, timeout=5000)

    window.zoom_slider.setSliderDown(True)
    window.zoom_slider.setValue(250)
    qtbot.wait(50)

    assert window.view.thumbnail_width == 250
    assert model.loaded_count == 0
    assert model.pending_pages == frozenset()

    window.zoom_slider.setSliderDown(False)
    window.zoom_slider.sliderReleased.emit()
    qtbot.waitUntil(lambda: model.loaded_count > 0, timeout=5000)
    assert model.page_width == 250
    window.close()
