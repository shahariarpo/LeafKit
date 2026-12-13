"""Tests for lazy thumbnail loading, caches, and zoom."""

from __future__ import annotations

import io
import time
from pathlib import Path

from PIL import Image
from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap

from leafkit.core.pagedoc import PageEntry, PagePlan
from leafkit.ui.thumbnail_view import PageThumbnailModel, ThumbnailView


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
