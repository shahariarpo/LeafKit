"""Lazy thumbnail grid with background rendering, selection, and drag/drop."""

from __future__ import annotations

import threading
from collections import OrderedDict, deque
from collections.abc import Iterable, Sequence
from pathlib import Path

from PySide6.QtCore import (
    QAbstractListModel,
    QEasingCurve,
    QMimeData,
    QModelIndex,
    QObject,
    QPoint,
    QPropertyAnimation,
    QRect,
    QSize,
    Qt,
    QThread,
    QTimer,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QDragEnterEvent,
    QDropEvent,
    QPainter,
    QPalette,
    QPixmap,
    QWheelEvent,
)
from PySide6.QtWidgets import QAbstractItemView, QApplication, QListView, QScrollBar

from leafkit.core.errors import LeafKitError
from leafkit.core.pagedoc import PagePlan
from leafkit.core.render import ThumbnailCache

DEFAULT_THUMBNAIL_WIDTH = 180
MIN_THUMBNAIL_WIDTH = 80
MAX_THUMBNAIL_WIDTH = 320
VISIBLE_MARGIN = 8
SCROLL_ANIMATION_MS = 120
SCROLL_SPEED_FACTOR = 3.5

PAGE_MIME_TYPE = "application/x-leafkit-pages"

EMPTY_STATE_TITLE = "Drop a PDF here to start"
EMPTY_STATE_HINT = "or choose File ▸ Open"

RenderRequest = tuple[int, int, int]  # row, source page, extra rotation


def dropped_pdf(event: QDragEnterEvent | QDropEvent) -> Path | None:
    """The first local PDF in a drag event's URLs, if any."""
    data = event.mimeData()
    if not data.hasUrls():
        return None
    for url in data.urls():
        path = Path(url.toLocalFile())
        if path.is_file() and path.suffix.lower() == ".pdf":
            return path
    return None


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
    """One row per output page; thumbnails appear as they are rendered."""

    PageRole = int(Qt.ItemDataRole.UserRole) + 1

    def __init__(self, max_cached_pixmaps: int = 96, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._plan: PagePlan | None = None
        self._page_width = DEFAULT_THUMBNAIL_WIDTH
        self._generation = 0
        self._pixmaps: OrderedDict[int, QPixmap] = OrderedDict()
        self._pending: set[int] = set()
        self._visible: set[int] = set()
        self._max_cached = max(1, max_cached_pixmaps)
        self._placeholder = _placeholder_pixmap(self._page_width)

    # -- state ---------------------------------------------------------

    @property
    def plan(self) -> PagePlan | None:
        return self._plan

    @property
    def path(self) -> Path | None:
        return self._plan.source if self._plan is not None else None

    @property
    def page_count(self) -> int:
        return len(self._plan.entries) if self._plan is not None else 0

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

    def rotation(self, row: int) -> int:
        if self._plan is None:
            return 0
        return self._plan.entries[row].rotation

    def set_plan(self, plan: PagePlan) -> None:
        self.beginResetModel()
        self._plan = plan
        self._generation += 1
        self._pixmaps.clear()
        self._pending.clear()
        self._visible.clear()
        self.endResetModel()

    def update_plan(self, plan: PagePlan) -> None:
        """Update the plan in-place without resetting the model or clearing
        unchanged thumbnails."""
        if self._plan is None or self._plan.source != plan.source:
            self.set_plan(plan)
            return

        old_plan = self._plan
        cached_by_entry = {
            old_plan.entries[row]: pixmap
            for row, pixmap in self._pixmaps.items()
            if row < len(old_plan.entries)
        }
        new_pixmaps: OrderedDict[int, QPixmap] = OrderedDict()
        for row, entry in enumerate(plan.entries):
            pixmap = cached_by_entry.get(entry)
            if pixmap is not None:
                new_pixmaps[row] = pixmap

        old_count = len(old_plan.entries)
        new_count = len(plan.entries)
        self._generation += 1
        self._pending.clear()

        if new_count == old_count:
            changed = [
                row
                for row in range(new_count)
                if old_plan.entries[row] != plan.entries[row]
            ]
            self._plan = plan
            self._pixmaps = new_pixmaps
            if changed:
                self.dataChanged.emit(self.index(changed[0]), self.index(changed[-1]))
        elif new_count < old_count:
            self.beginRemoveRows(QModelIndex(), new_count, old_count - 1)
            self._plan = plan
            self._pixmaps = new_pixmaps
            self.endRemoveRows()
            if new_count > 0:
                self.dataChanged.emit(self.index(0), self.index(new_count - 1))
        else:
            self.beginInsertRows(QModelIndex(), old_count, new_count - 1)
            self._plan = plan
            self._pixmaps = new_pixmaps
            self.endInsertRows()
            if old_count > 0:
                self.dataChanged.emit(self.index(0), self.index(old_count - 1))

    def clear(self) -> None:
        self.beginResetModel()
        self._plan = None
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

    def pages_to_request(self, rows: Iterable[int]) -> list[RenderRequest]:
        """Record the visible rows and return those that still need rendering."""
        if self._plan is None:
            return []
        visible = [row for row in rows if 0 <= row < self.page_count]
        self._visible = set(visible)
        requests = [
            (row, self._plan.entries[row].page, self._plan.entries[row].rotation)
            for row in visible
            if row not in self._pixmaps and row not in self._pending
        ]
        self._pending.update(row for row, _, _ in requests)
        return requests

    def apply_thumbnail(self, row: int, generation: int, png: bytes) -> None:
        if generation != self._generation or not (0 <= row < self.page_count):
            return
        self._pending.discard(row)
        pixmap = QPixmap()
        if not pixmap.loadFromData(png, "PNG"):
            return
        self._pixmaps[row] = pixmap
        self._pixmaps.move_to_end(row)
        self._evict(keep=row)
        index = self.index(row)
        self.dataChanged.emit(index, index, [Qt.ItemDataRole.DecorationRole])

    def _evict(self, keep: int) -> None:
        while len(self._pixmaps) > self._max_cached:
            victim = next(
                (row for row in self._pixmaps if row not in self._visible and row != keep),
                None,
            )
            if victim is None:
                return
            del self._pixmaps[victim]
            index = self.index(victim)
            self.dataChanged.emit(index, index, [Qt.ItemDataRole.DecorationRole])

    # -- drag and drop -------------------------------------------------

    def mimeTypes(self) -> list[str]:
        return [PAGE_MIME_TYPE]

    def supportedDragActions(self) -> Qt.DropAction:
        return Qt.DropAction.MoveAction

    def supportedDropActions(self) -> Qt.DropAction:
        return Qt.DropAction.MoveAction

    def mimeData(self, indexes: Sequence[QModelIndex]) -> QMimeData:
        mime = QMimeData()
        rows = sorted({index.row() for index in indexes if index.isValid()})
        mime.setData(PAGE_MIME_TYPE, ",".join(str(row) for row in rows).encode())
        return mime

    # -- QAbstractListModel --------------------------------------------

    def rowCount(self, parent: QModelIndex | None = None) -> int:
        if parent is not None and parent.isValid():
            return 0
        return self.page_count

    def data(self, index: QModelIndex, role: int = 0) -> object | None:
        if not index.isValid() or not (0 <= index.row() < self.page_count):
            return None
        row = index.row()
        if role == Qt.ItemDataRole.DecorationRole:
            pixmap = self._pixmaps.get(row)
            if pixmap is not None:
                self._pixmaps.move_to_end(row)
                return pixmap
            return self._placeholder
        if role == Qt.ItemDataRole.ToolTipRole:
            return f"Page {row + 1}"
        if role == self.PageRole:
            return row
        return None

    def flags(self, index: QModelIndex) -> Qt.ItemFlag:
        if not index.isValid():
            return Qt.ItemFlag.NoItemFlags
        return (
            Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsDragEnabled
        )


class ThumbnailLoader(QThread):
    """Renders requested pages on one background thread (PDFium documents are
    not shared across threads, so a single render thread owns each document)."""

    thumbnailReady = Signal(int, int, bytes)  # row, generation, png

    def __init__(self, cache: ThumbnailCache, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._cache = cache
        self._condition = threading.Condition()
        self._queue: deque[RenderRequest] = deque()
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

    def request(self, items: Iterable[RenderRequest]) -> None:
        """Queue render requests; results from a superseded plan are discarded
        by the model's generation check."""
        with self._condition:
            if self._stopping:
                return
            self._queue.extend(items)
            self._condition.notify_all()

    def stop(self) -> None:
        with self._condition:
            self._stopping = True
            self._condition.notify_all()
        # Always wait: a thread that was started microseconds ago may not report
        # isRunning() yet, and destroying a live QThread aborts the process.
        self.wait(5000)

    def run(self) -> None:
        while True:
            with self._condition:
                while not self._stopping and not self._queue:
                    self._condition.wait()
                if self._stopping:
                    return
                row, page, rotation = self._queue.popleft()
                path = self._path
                width = self._width
                generation = self._generation
            if path is None:
                continue
            try:
                data = self._cache.get_or_render(path, page, width, rotation=rotation)
            except LeafKitError:
                continue
            self.thumbnailReady.emit(row, generation, data)


class ThumbnailView(QListView):
    """Icon-grid of page thumbnails with lazy loading, multi-select, and
    internal drag-to-reorder plus external PDF drops."""

    files_dropped = Signal(str)
    pages_dropped = Signal(int)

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
        # Pixel scrolling keeps the scrollbar continuous; wheel events are
        # animated separately so a notch eases into place instead of jumping.
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setSpacing(8)
        self.setWordWrap(False)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        # Drag events are delivered to the viewport, not to the view itself.
        self.viewport().setAcceptDrops(True)
        self.setDropIndicatorShown(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)
        self._apply_grid()

        self._loader.thumbnailReady.connect(self._on_thumbnail_ready)
        self._loader.start()
        self.verticalScrollBar().valueChanged.connect(self._request_visible)
        self._thumbnails.modelReset.connect(self._request_visible)

        self._scroll_animation = QPropertyAnimation(self.verticalScrollBar(), b"value", self)
        self._scroll_animation.setDuration(SCROLL_ANIMATION_MS)
        self._scroll_animation.setEasingCurve(QEasingCurve.Type.OutQuad)
        self._scroll_animation.finished.connect(self._on_scroll_finished)
        self._scroll_target: int | None = None
        for bar in (self.verticalScrollBar(), self.horizontalScrollBar()):
            bar.sliderPressed.connect(self._stop_scroll_animation)
            bar.rangeChanged.connect(self._stop_scroll_animation)
        # Owned by the widget (unlike QTimer.singleShot), so deleting the view
        # before the event loop runs cannot fire a callback on a dead object.
        self._first_layout_timer = QTimer(self)
        self._first_layout_timer.setSingleShot(True)
        self._first_layout_timer.timeout.connect(self._request_visible)
        self._first_layout_timer.start(0)

    # -- public API ----------------------------------------------------

    @property
    def plan(self) -> PagePlan | None:
        return self._thumbnails.plan

    @property
    def page_count(self) -> int:
        return self._thumbnails.page_count

    @property
    def thumbnail_width(self) -> int:
        return self._thumbnails.page_width

    @property
    def empty_state_text(self) -> str:
        """The hint shown when no document is open."""
        return EMPTY_STATE_TITLE

    def open_pdf(self, path: Path) -> None:
        """Load ``path``; raises :class:`LeafKitError` for unreadable PDFs."""
        self.set_plan(PagePlan.from_pdf(Path(path)))

    def set_plan(self, plan: PagePlan) -> None:
        """Show ``plan``; rows are positions in the plan, not source pages."""
        self._stop_scroll_animation()
        # Point the loader at the source first: set_plan() emits modelReset,
        # which asks for thumbnails immediately.
        self._loader.set_source(plan.source, self._thumbnails.page_width)
        self._thumbnails.set_plan(plan)
        self.scrollToTop()
        self._request_visible()

    def update_plan(self, plan: PagePlan) -> None:
        """Apply an edited ``plan`` without resetting scroll or unchanged thumbnails."""
        if self._thumbnails.plan is None or self._thumbnails.plan.source != plan.source:
            self.set_plan(plan)
            return
        self._loader.set_source(plan.source, self._thumbnails.page_width)
        self._thumbnails.update_plan(plan)
        self._request_visible()

    def select_rows(self, rows: Iterable[int]) -> None:
        selection = self.selectionModel()
        selection.clearSelection()
        for row in rows:
            if 0 <= row < self.page_count:
                selection.select(
                    self._thumbnails.index(row),
                    selection.SelectionFlag.Select | selection.SelectionFlag.Rows,
                )

    def selected_rows(self) -> list[int]:
        return sorted(index.row() for index in self.selectionModel().selectedIndexes())

    def set_thumbnail_width(self, width: int) -> None:
        width = max(MIN_THUMBNAIL_WIDTH, min(MAX_THUMBNAIL_WIDTH, int(width)))
        if width == self._thumbnails.page_width:
            return
        self._stop_scroll_animation()
        path = self._thumbnails.path
        if path is not None:
            self._loader.set_source(path, width)
        self._thumbnails.set_page_width(width)
        self._apply_grid()
        self._request_visible()

    def shutdown(self) -> None:
        self._stop_scroll_animation()
        self._loader.stop()

    # -- scrolling -----------------------------------------------------

    def wheelEvent(self, event: QWheelEvent) -> None:
        """Ease wheel movement instead of jumping an entire row at a time."""
        bar, pixels = self._wheel_target(event)
        if bar is None or pixels == 0:
            super().wheelEvent(event)
            return
        if bar.minimum() == bar.maximum():
            event.ignore()
            return

        # A second notch during an animation extends the same trip rather
        # than restarting from the currently interpolated position.
        current = bar.value()
        if self._scroll_animation.targetObject() is bar and self._scroll_target is not None:
            current = self._scroll_target
        target = max(bar.minimum(), min(bar.maximum(), current + pixels))
        if target == bar.value():
            # An opposite notch can cancel the pending trip exactly. Leaving
            # the old animation running here would keep scrolling the wrong
            # way, so stop it before returning.
            self._stop_scroll_animation()
            event.accept()
            return

        self._stop_scroll_animation()
        self._scroll_animation.setTargetObject(bar)
        self._scroll_animation.setPropertyName(b"value")
        self._scroll_animation.setStartValue(bar.value())
        self._scroll_animation.setEndValue(target)
        self._scroll_target = target
        self._scroll_animation.start()
        event.accept()

    def _wheel_target(self, event: QWheelEvent) -> tuple[QScrollBar | None, int]:
        """Return the scrollbar and pixel delta a wheel event should move."""
        pixel_delta = event.pixelDelta()
        from_pixels = not pixel_delta.isNull()
        if from_pixels:
            # Qt reports both pixel and angle deltas positive upward, whereas
            # scrollbar values grow downward.
            raw_x, raw_y = -pixel_delta.x(), -pixel_delta.y()
        else:
            lines = QApplication.wheelScrollLines()
            if lines <= 0:
                return None, 0
            angle = event.angleDelta()
            raw_x, raw_y = -angle.x(), -angle.y()

        if abs(raw_y) >= abs(raw_x):
            bar, amount = self.verticalScrollBar(), raw_y
        else:
            bar, amount = self.horizontalScrollBar(), raw_x
        if amount == 0:
            return None, 0
        if from_pixels:
            pixels = round(amount * SCROLL_SPEED_FACTOR)
        else:
            pixels = round(amount / 120 * lines * SCROLL_SPEED_FACTOR * (bar.singleStep() or 1))
        return bar, pixels

    def _stop_scroll_animation(self, *_args: object) -> None:
        self._scroll_animation.stop()
        self._scroll_target = None

    def _on_scroll_finished(self) -> None:
        self._scroll_target = None

    # -- drag and drop -------------------------------------------------

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if dropped_pdf(event) is not None or self._has_page_drag(event):
            event.acceptProposedAction()
            return
        event.ignore()

    def dragMoveEvent(self, event) -> None:
        if dropped_pdf(event) is not None or self._has_page_drag(event):
            event.acceptProposedAction()
            return
        event.ignore()

    def dropEvent(self, event: QDropEvent) -> None:
        pdf = dropped_pdf(event)
        if pdf is not None:
            event.acceptProposedAction()
            self.files_dropped.emit(str(pdf))
            return
        if self._has_page_drag(event):
            self.pages_dropped.emit(self._drop_target(event.position().toPoint()))
            event.setDropAction(Qt.DropAction.MoveAction)
            event.accept()
            return
        event.ignore()

    def _has_page_drag(self, event) -> bool:
        return event.mimeData().hasFormat(PAGE_MIME_TYPE)

    def _drop_target(self, position: QPoint) -> int:
        """Insertion index for a drop at ``position``."""
        index = self.indexAt(position)
        if not index.isValid():
            return self.page_count
        rect = self.visualRect(index)
        if position.x() > rect.center().x():
            return index.row() + 1
        return index.row()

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
        if self._thumbnails.plan is None or self._thumbnails.page_count == 0:
            return
        requests = self._thumbnails.pages_to_request(self._visible_pages())
        if requests:
            self._loader.request(requests)

    def _on_thumbnail_ready(self, row: int, generation: int, png: bytes) -> None:
        self._thumbnails.apply_thumbnail(row, generation, png)

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        if self._thumbnails.page_count != 0:
            return
        painter = QPainter(self.viewport())
        try:
            rect = self.viewport().rect()
            title_font = painter.font()
            if title_font.pointSizeF() > 0:
                title_font.setPointSizeF(title_font.pointSizeF() + 8)
            title_font.setBold(True)
            painter.setFont(title_font)
            painter.setPen(self.palette().color(QPalette.ColorRole.WindowText))
            painter.drawText(
                rect.adjusted(0, 0, 0, -28),
                Qt.AlignmentFlag.AlignCenter,
                EMPTY_STATE_TITLE,
            )

            hint_font = painter.font()
            if hint_font.pointSizeF() > 0:
                hint_font.setPointSizeF(max(9.0, hint_font.pointSizeF() - 8))
            hint_font.setBold(False)
            painter.setFont(hint_font)
            painter.setPen(self.palette().color(QPalette.ColorRole.PlaceholderText))
            painter.drawText(
                rect.adjusted(0, 36, 0, 0),
                Qt.AlignmentFlag.AlignCenter,
                EMPTY_STATE_HINT,
            )
        finally:
            painter.end()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._stop_scroll_animation()
        self._request_visible()

    def closeEvent(self, event) -> None:
        self.shutdown()
        super().closeEvent(event)
