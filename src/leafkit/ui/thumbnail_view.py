"""Lazy thumbnail grid with background rendering.

The model returns a placeholder immediately and only asks the worker for pages
near the viewport. Rendered PNGs arrive from a dedicated ``QThread`` and are
decoded to ``QPixmap`` on the GUI thread. Both caches are bounded so scrolling a
500-page document keeps memory flat.
"""

from __future__ import annotations

import threading
from collections import OrderedDict, deque
from collections.abc import Iterable
from pathlib import Path

from PySide6.QtCore import (
    QAbstractListModel,
    QModelIndex,
    QObject,
    QRect,
    QSize,
    Qt,
    QThread,
    QTimer,
    Signal,
)
from PySide6.QtGui import QColor, QPainter, QPixmap
from PySide6.QtWidgets import QAbstractItemView, QListView

from leafkit.core import engine
from leafkit.core.errors import LeafKitError
from leafkit.core.render import ThumbnailCache

DEFAULT_THUMBNAIL_WIDTH = 180
MIN_THUMBNAIL_WIDTH = 80
MAX_THUMBNAIL_WIDTH = 320
VISIBLE_MARGIN = 8


def _placeholder_pixmap(width: int) -> QPixmap:
    height = max(1, round(width * 1.3))
    pixmap = QPixmap(width, height)
    pixmap.fill(QColor("#ececec"))
    painter = QPainter(pixmap)
    try:
        painter.setPen(QColor("#c8c8c8"))
        painter.drawRect(0, 0, width - 1, height - 1)
        painter.setPen(QColor("#9a9a9a"))
        painter.drawText(pixmap.rect(), Qt.AlignmentFlag.AlignCenter, "…")
    finally:
        painter.end()
    return pixmap


class PageThumbnailModel(QAbstractListModel):
    """One row per page; thumbnails appear as they are rendered."""

    PageRole = int(Qt.ItemDataRole.UserRole) + 1

    def __init__(self, max_cached_pixmaps: int = 96, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._path: Path | None = None
        self._page_count = 0
        self._page_width = DEFAULT_THUMBNAIL_WIDTH
        self._generation = 0
        self._pixmaps: OrderedDict[int, QPixmap] = OrderedDict()
        self._pending: set[int] = set()
        self._visible: set[int] = set()
        self._max_cached = max(1, max_cached_pixmaps)
        self._placeholder = _placeholder_pixmap(self._page_width)

    # -- state ---------------------------------------------------------

    @property
    def path(self) -> Path | None:
        return self._path

    @property
    def page_count(self) -> int:
        return self._page_count

    @property
    def page_width(self) -> int:
        return self._page_width

    @property
    def generation(self) -> int:
        """Increments whenever pending renders become stale."""
        return self._generation

    @property
    def loaded_count(self) -> int:
        return len(self._pixmaps)

    @property
    def pending_pages(self) -> frozenset[int]:
        return frozenset(self._pending)

    def set_document(self, path: Path, page_count: int) -> None:
        self.beginResetModel()
        self._path = Path(path)
        self._page_count = max(0, page_count)
        self._generation += 1
        self._pixmaps.clear()
        self._pending.clear()
        self._visible.clear()
        self.endResetModel()

    def set_page_width(self, width: int) -> None:
        width = max(MIN_THUMBNAIL_WIDTH, min(MAX_THUMBNAIL_WIDTH, int(width)))
        if width == self._page_width:
            return
        self.beginResetModel()
        self._page_width = width
        self._placeholder = _placeholder_pixmap(width)
        self._generation += 1
        self._pixmaps.clear()
        self._pending.clear()
        self.endResetModel()

    # -- requests ------------------------------------------------------

    def pages_to_request(self, pages: Iterable[int]) -> list[int]:
        """Record the visible pages and return those that still need rendering."""
        visible = [page for page in pages if 0 <= page < self._page_count]
        self._visible = set(visible)
        requests = [
            page for page in visible if page not in self._pixmaps and page not in self._pending
        ]
        self._pending.update(requests)
        return requests

    def apply_thumbnail(self, page: int, generation: int, png: bytes) -> None:
        if generation != self._generation or not (0 <= page < self._page_count):
            return
        self._pending.discard(page)
        pixmap = QPixmap()
        if not pixmap.loadFromData(png, "PNG"):
            return
        self._pixmaps[page] = pixmap
        self._pixmaps.move_to_end(page)
        self._evict(keep=page)
        index = self.index(page)
        self.dataChanged.emit(index, index, [Qt.ItemDataRole.DecorationRole])

    def _evict(self, keep: int) -> None:
        while len(self._pixmaps) > self._max_cached:
            victim = next(
                (page for page in self._pixmaps if page not in self._visible and page != keep),
                None,
            )
            if victim is None:
                return
            del self._pixmaps[victim]
            index = self.index(victim)
            self.dataChanged.emit(index, index, [Qt.ItemDataRole.DecorationRole])

    # -- QAbstractListModel -------------------------------------------

    def rowCount(self, parent: QModelIndex | None = None) -> int:
        if parent is not None and parent.isValid():
            return 0
        return self._page_count

    def data(self, index: QModelIndex, role: int = 0) -> object | None:
        if not index.isValid() or not (0 <= index.row() < self._page_count):
            return None
        page = index.row()
        if role == Qt.ItemDataRole.DecorationRole:
            pixmap = self._pixmaps.get(page)
            if pixmap is not None:
                self._pixmaps.move_to_end(page)
                return pixmap
            return self._placeholder
        if role == Qt.ItemDataRole.ToolTipRole:
            return f"Page {page + 1}"
        if role == self.PageRole:
            return page
        return None

    def flags(self, index: QModelIndex) -> Qt.ItemFlag:
        if not index.isValid():
            return Qt.ItemFlag.NoItemFlags
        return Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable


class ThumbnailLoader(QThread):
    """Renders requested pages on one background thread (PDFium documents are
    not shared across threads, so a single render thread owns each document)."""

    thumbnailReady = Signal(int, int, bytes)  # page, generation, png

    def __init__(self, cache: ThumbnailCache, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._cache = cache
        self._condition = threading.Condition()
        self._queue: deque[int] = deque()
        self._path: Path | None = None
        self._width = DEFAULT_THUMBNAIL_WIDTH
        self._generation = 0
        self._stopping = False

    @property
    def queued_count(self) -> int:
        with self._condition:
            return len(self._queue)

    def set_source(self, path: Path, width: int) -> None:
        with self._condition:
            self._path = Path(path)
            self._width = width
            self._generation += 1
            self._queue.clear()
            self._condition.notify_all()

    def request(self, pages: Iterable[int]) -> None:
        """Queue ``pages``; results for a superseded source are discarded by
        the model's generation check, so no generation match is needed here."""
        with self._condition:
            if self._stopping:
                return
            self._queue.extend(pages)
            self._condition.notify_all()

    def stop(self) -> None:
        with self._condition:
            self._stopping = True
            self._condition.notify_all()
        if self.isRunning():
            self.wait(5000)

    def run(self) -> None:
        while True:
            with self._condition:
                while not self._stopping and not self._queue:
                    self._condition.wait()
                if self._stopping:
                    return
                page = self._queue.popleft()
                path = self._path
                width = self._width
                generation = self._generation
            if path is None:
                continue
            try:
                data = self._cache.get_or_render(path, page, width)
            except LeafKitError:
                continue
            self.thumbnailReady.emit(page, generation, data)


class ThumbnailView(QListView):
    """Icon-grid of page thumbnails with lazy loading and multi-select."""

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._thumbnails = PageThumbnailModel(parent=self)
        self._cache = ThumbnailCache()
        self._loader = ThumbnailLoader(self._cache, self)
        self.setModel(self._thumbnails)
        self.setViewMode(QListView.ViewMode.IconMode)
        self.setResizeMode(QListView.ResizeMode.Adjust)
        self.setMovement(QListView.Movement.Static)
        self.setUniformItemSizes(True)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setSpacing(8)
        self.setWordWrap(False)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._apply_grid()

        self._loader.thumbnailReady.connect(self._on_thumbnail_ready)
        self._loader.start()
        self.verticalScrollBar().valueChanged.connect(self._request_visible)
        self._thumbnails.modelReset.connect(self._request_visible)
        # Owned by the widget (unlike QTimer.singleShot), so deleting the view
        # before the event loop runs cannot fire a callback on a dead object.
        self._first_layout_timer = QTimer(self)
        self._first_layout_timer.setSingleShot(True)
        self._first_layout_timer.timeout.connect(self._request_visible)
        self._first_layout_timer.start(0)

    # -- public API ----------------------------------------------------

    @property
    def page_count(self) -> int:
        return self._thumbnails.page_count

    @property
    def thumbnail_width(self) -> int:
        return self._thumbnails.page_width

    def open_pdf(self, path: Path) -> None:
        """Load ``path``; raises :class:`LeafKitError` for unreadable PDFs."""
        total = engine.page_count(path)
        # Point the loader at the new file first: set_document() emits
        # modelReset, which asks for thumbnails immediately.
        self._loader.set_source(path, self._thumbnails.page_width)
        self._thumbnails.set_document(path, total)
        self.scrollToTop()
        self._request_visible()

    def set_thumbnail_width(self, width: int) -> None:
        width = max(MIN_THUMBNAIL_WIDTH, min(MAX_THUMBNAIL_WIDTH, int(width)))
        if width == self._thumbnails.page_width:
            return
        path = self._thumbnails.path
        if path is not None:
            self._loader.set_source(path, width)
        self._thumbnails.set_page_width(width)
        self._apply_grid()
        self._request_visible()

    def shutdown(self) -> None:
        self._loader.stop()

    # -- internals -----------------------------------------------------

    def _apply_grid(self) -> None:
        width = self._thumbnails.page_width
        height = round(width * 1.3)
        self.setIconSize(QSize(width, height))
        self.setGridSize(QSize(width + 24, height + 24))

    def _visible_pages(self) -> list[int]:
        count = self._thumbnails.page_count
        if count == 0:
            return []
        first, last = self._visible_rows(count)
        first = max(0, first - VISIBLE_MARGIN)
        last = min(count - 1, last + VISIBLE_MARGIN)
        return list(range(first, last + 1))

    def _visible_rows(self, count: int) -> tuple[int, int]:
        """First and last row intersecting the viewport.

        ``indexAt`` is unreliable here because items are inset by the grid
        spacing, so a corner point can fall in the gap and return an invalid
        index. Items are laid out left-to-right, top-to-bottom, so the vertical
        position of a row never decreases and can be binary searched.
        """
        layout_rect = self.visualRect(self._thumbnails.index(0))
        if layout_rect.isEmpty():
            # Layout has not run yet; keep the first screenful warm.
            return 0, min(count - 1, 24)

        viewport_height = self.viewport().height()
        low, high = 0, count - 1
        while low < high:
            middle = (low + high) // 2
            if self._row_rect(middle).bottom() >= 0:
                high = middle
            else:
                low = middle + 1
        first = low

        low, high = first, count - 1
        while low < high:
            middle = (low + high + 1) // 2
            if self._row_rect(middle).top() <= viewport_height:
                low = middle
            else:
                high = middle - 1
        return first, low

    def _row_rect(self, row: int) -> QRect:
        return self.visualRect(self._thumbnails.index(row))

    def _request_visible(self, *_args: object) -> None:
        if self._thumbnails.path is None or self._thumbnails.page_count == 0:
            return
        pages = self._thumbnails.pages_to_request(self._visible_pages())
        if pages:
            self._loader.request(pages)

    def _on_thumbnail_ready(self, page: int, generation: int, png: bytes) -> None:
        self._thumbnails.apply_thumbnail(page, generation, png)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._request_visible()

    def closeEvent(self, event) -> None:
        self.shutdown()
        super().closeEvent(event)
