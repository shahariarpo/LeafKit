"""Lazy thumbnail grid with background rendering, selection, and drag/drop."""

from __future__ import annotations

import itertools
import threading
import time
from collections import OrderedDict, deque
from collections.abc import Iterable, Sequence
from pathlib import Path

from PySide6.QtCore import (
    QAbstractListModel,
    QMimeData,
    QModelIndex,
    QObject,
    QPoint,
    QPointF,
    QRect,
    QRectF,
    QSize,
    Qt,
    QThread,
    QTimer,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QDrag,
    QDragEnterEvent,
    QDragLeaveEvent,
    QDragMoveEvent,
    QDropEvent,
    QPainter,
    QPainterPath,
    QPalette,
    QPen,
    QPixmap,
    QWheelEvent,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QListView,
    QScrollBar,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
)

from leafkit.core.errors import LeafKitError
from leafkit.core.pagedoc import PagePlan
from leafkit.core.render import ThumbnailCache

DEFAULT_THUMBNAIL_WIDTH = 180
MIN_THUMBNAIL_WIDTH = 80
MAX_THUMBNAIL_WIDTH = 320
VISIBLE_MARGIN = 8
SCROLL_ANIMATION_MS = 120
SCROLL_SPEED_FACTOR = 3.5
THUMBNAIL_FADE_MS = 160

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
    RotationRole = int(Qt.ItemDataRole.UserRole) + 2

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
                row for row in range(new_count) if old_plan.entries[row] != plan.entries[row]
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
        if role == self.RotationRole:
            return self.rotation(row)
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

    def set_source(self, path: Path | None, width: int) -> None:
        with self._condition:
            self._path = Path(path) if path is not None else None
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
            with self._condition:
                if self._stopping or generation != self._generation:
                    continue
            self.thumbnailReady.emit(row, generation, data)


def _blend_colors(first: QColor, second: QColor, ratio: float) -> QColor:
    """Linearly blend ``first`` toward ``second`` by ``ratio`` in [0, 1]."""
    ratio = max(0.0, min(1.0, ratio))
    return QColor(
        round(first.red() + (second.red() - first.red()) * ratio),
        round(first.green() + (second.green() - first.green()) * ratio),
        round(first.blue() + (second.blue() - first.blue()) * ratio),
        round(first.alpha() + (second.alpha() - first.alpha()) * ratio),
    )


class PageThumbnailDelegate(QStyledItemDelegate):
    """Paints each page as a card with clear selection, hover, and page label."""

    CARD_MARGIN = 3
    CARD_RADIUS = 8
    INNER_PAD = 6
    FOOTER_HEIGHT = 22

    def sizeHint(self, option: QStyleOptionViewItem, index: QModelIndex) -> QSize:
        model = index.model()
        width = (
            model.page_width if isinstance(model, PageThumbnailModel) else DEFAULT_THUMBNAIL_WIDTH
        )
        height = round(width * 1.3)
        return QSize(width + 22, height + 38)

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex,
    ) -> None:
        if not index.isValid():
            return

        painter.save()
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

            row = index.row()
            selected = bool(option.state & QStyle.StateFlag.State_Selected)
            hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
            widget = option.widget
            dragging_rows = getattr(widget, "dragging_rows", frozenset())
            is_dragging = row in dragging_rows
            if is_dragging:
                painter.setOpacity(0.35)

            palette = option.palette
            base = palette.color(QPalette.ColorRole.Base)
            alt = palette.color(QPalette.ColorRole.AlternateBase)
            text_color = palette.color(QPalette.ColorRole.Text)
            muted_color = palette.color(QPalette.ColorRole.PlaceholderText)
            accent = palette.color(QPalette.ColorRole.Highlight)
            on_accent = palette.color(QPalette.ColorRole.HighlightedText)

            card = option.rect.adjusted(
                self.CARD_MARGIN,
                self.CARD_MARGIN,
                -self.CARD_MARGIN,
                -self.CARD_MARGIN,
            )
            card_rect = QRectF(card)

            if selected:
                card_fill = _blend_colors(base, accent, 0.16)
                border_pen = QPen(accent, 2.5)
            elif hovered:
                card_fill = _blend_colors(alt, accent, 0.06)
                border_pen = QPen(_blend_colors(base, accent, 0.55), 1.5)
            else:
                card_fill = _blend_colors(base, alt, 0.55)
                border_pen = QPen(_blend_colors(base, text_color, 0.16), 1.0)

            if is_dragging:
                border_pen.setStyle(Qt.PenStyle.DashLine)

            painter.setBrush(card_fill)
            painter.setPen(border_pen)
            painter.drawRoundedRect(card_rect, self.CARD_RADIUS, self.CARD_RADIUS)

            # Thumbnail image centered in the upper area of the card.
            thumb_area = QRect(
                card.left() + self.INNER_PAD,
                card.top() + self.INNER_PAD,
                max(1, card.width() - self.INNER_PAD * 2),
                max(1, card.height() - self.INNER_PAD * 2 - self.FOOTER_HEIGHT),
            )
            pixmap = index.data(Qt.ItemDataRole.DecorationRole)
            if isinstance(pixmap, QPixmap) and not pixmap.isNull():
                scaled = pixmap.scaled(
                    thumb_area.size(),
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
                target_x = thumb_area.left() + (thumb_area.width() - scaled.width()) // 2
                target_y = thumb_area.top() + (thumb_area.height() - scaled.height()) // 2
                target_rect = QRect(target_x, target_y, scaled.width(), scaled.height())
                opacity_fn = getattr(widget, "thumbnail_opacity", None)
                thumb_opacity = opacity_fn(row) if callable(opacity_fn) else 1.0
                if thumb_opacity < 1.0:
                    base_opacity = painter.opacity()
                    painter.fillRect(target_rect, _blend_colors(base, alt, 0.7))
                    painter.setOpacity(base_opacity * thumb_opacity)
                    painter.drawPixmap(target_rect, scaled)
                    painter.setOpacity(base_opacity)
                else:
                    painter.drawPixmap(target_rect, scaled)

                # Subtle frame around the page itself so white pages stand out.
                frame_color = _blend_colors(base, text_color, 0.22)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.setPen(QPen(frame_color, 1.0))
                painter.drawRect(QRectF(target_rect).adjusted(0.5, 0.5, -0.5, -0.5))

                if selected:
                    wash = QColor(accent)
                    wash.setAlpha(28)
                    painter.fillRect(target_rect, wash)

            # Selection checkmark badge in the top-right corner of the card.
            if selected:
                badge_size = 20 if card.width() >= 120 else 16
                badge_rect = QRectF(
                    card.right() - badge_size - 6,
                    card.top() + 6,
                    badge_size,
                    badge_size,
                )
                painter.setBrush(accent)
                painter.setPen(QPen(base, 1.5))
                painter.drawEllipse(badge_rect)

                check = QPainterPath()
                cx, cy = badge_rect.center().x(), badge_rect.center().y()
                s = badge_size * 0.24
                check.moveTo(cx - s, cy + s * 0.1)
                check.lineTo(cx - s * 0.2, cy + s * 0.85)
                check.lineTo(cx + s * 1.05, cy - s * 0.65)
                check_pen = QPen(on_accent, 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
                check_pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.setPen(check_pen)
                painter.drawPath(check)

            # Footer page number label.
            footer_rect = QRect(
                card.left() + self.INNER_PAD,
                card.bottom() - self.FOOTER_HEIGHT - 2,
                max(1, card.width() - self.INNER_PAD * 2),
                self.FOOTER_HEIGHT,
            )
            rotation = index.data(PageThumbnailModel.RotationRole)
            rot = int(rotation) if isinstance(rotation, int) else 0
            if card.width() >= 155 and rot:
                label = f"Page {row + 1} · {rot}°"
            elif card.width() >= 125:
                label = f"Page {row + 1}"
            else:
                label = str(row + 1)

            font = painter.font()
            if font.pointSizeF() > 0:
                font.setPointSizeF(max(8.5, font.pointSizeF() - 0.5))
            font.setBold(selected)
            painter.setFont(font)

            if selected:
                pill_rect = QRectF(footer_rect).adjusted(4, 2, -4, -2)
                painter.setBrush(accent)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.drawRoundedRect(pill_rect, 6, 6)
                painter.setPen(on_accent)
            else:
                painter.setPen(text_color if hovered else muted_color)

            painter.drawText(footer_rect, Qt.AlignmentFlag.AlignCenter, label)
        finally:
            painter.restore()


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
        self.setItemDelegate(PageThumbnailDelegate(self))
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
        self.setMouseTracking(True)
        self.viewport().setMouseTracking(True)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        # Drag events are delivered to the viewport, not to the view itself.
        self.viewport().setAcceptDrops(True)
        self.setDropIndicatorShown(False)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.setAutoScroll(True)
        self.setAutoScrollMargin(36)
        self._apply_grid()

        self._dragging_rows: set[int] = set()
        self._drop_indicator_rect: QRect | None = None
        self._drop_indicator_end: bool = False
        self._drop_succeeded: bool = False
        self._auto_scroll_step: int = 0
        self._auto_scroll_timer = QTimer(self)
        self._auto_scroll_timer.setInterval(30)
        self._auto_scroll_timer.timeout.connect(self._tick_drag_auto_scroll)

        self._loader.thumbnailReady.connect(self._on_thumbnail_ready)
        self._loader.start()
        self._shut_down = False
        self._defer_render = False
        self.verticalScrollBar().valueChanged.connect(self._request_visible)
        self._thumbnails.modelReset.connect(self._request_visible)

        self._scroll_timer = QTimer(self)
        self._scroll_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._scroll_timer.timeout.connect(self._tick_scroll_animation)
        self._scroll_bar: QScrollBar | None = None
        self._scroll_start: int = 0
        self._scroll_target: int | None = None
        self._scroll_started_at: float = 0.0
        for bar in (self.verticalScrollBar(), self.horizontalScrollBar()):
            bar.sliderPressed.connect(self._stop_scroll_animation)
            bar.rangeChanged.connect(self._stop_scroll_animation)
        # Owned by the widget (unlike QTimer.singleShot), so deleting the view
        # before the event loop runs cannot fire a callback on a dead object.
        self._first_layout_timer = QTimer(self)
        self._first_layout_timer.setSingleShot(True)
        self._first_layout_timer.timeout.connect(self._request_visible)
        self._first_layout_timer.start(0)

        self._fade_starts: dict[int, float] = {}
        self._fade_timer = QTimer(self)
        self._fade_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._fade_timer.timeout.connect(self._tick_thumbnail_fade)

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
        self._defer_render = False
        self._stop_scroll_animation()
        self._clear_fades()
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

    def clear(self) -> None:
        """Remove the current document and stop any queued renders."""
        self._defer_render = False
        self._stop_scroll_animation()
        self._clear_fades()
        self._loader.set_source(None, self._thumbnails.page_width)
        self._thumbnails.clear()
        self.viewport().update()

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

    def set_thumbnail_width(self, width: int, *, defer_render: bool = False) -> None:
        width = max(MIN_THUMBNAIL_WIDTH, min(MAX_THUMBNAIL_WIDTH, int(width)))
        self._defer_render = defer_render
        if width == self._thumbnails.page_width:
            if not defer_render:
                self._request_visible()
            return
        self._stop_scroll_animation()
        self._clear_fades()
        self._loader.set_source(self._thumbnails.path, width)
        self._thumbnails.set_page_width(width)
        self._apply_grid()
        self._request_visible()

    @property
    def dragging_rows(self) -> frozenset[int]:
        return frozenset(self._dragging_rows)

    def snap_back(self, rows: Iterable[int] | None = None) -> None:
        """Cancel drag feedback and restore pages to their original positions."""
        self._drop_succeeded = False
        self._clear_drag_state()
        if rows is not None:
            self.select_rows(rows)
        self.doItemsLayout()
        self.viewport().update()

    def shutdown(self) -> None:
        if self._shut_down:
            return
        self._shut_down = True
        self._first_layout_timer.stop()
        self._stop_scroll_animation()
        self._clear_fades()
        self._auto_scroll_timer.stop()
        self._loader.stop()

    def thumbnail_opacity(self, row: int) -> float:
        """Return the current fade-in opacity in [0, 1] for ``row``."""
        start = self._fade_starts.get(row)
        if start is None:
            return 1.0
        elapsed_ms = (time.perf_counter() - start) * 1000.0
        progress = min(1.0, max(0.0, elapsed_ms / THUMBNAIL_FADE_MS))
        return 1.0 - (1.0 - progress) ** 3

    def _tick_thumbnail_fade(self) -> None:
        if not self._fade_starts:
            self._fade_timer.stop()
            return
        now = time.perf_counter()
        expired = [
            row
            for row, start in self._fade_starts.items()
            if (now - start) * 1000.0 >= THUMBNAIL_FADE_MS
        ]
        for row in expired:
            del self._fade_starts[row]
        self.viewport().update()
        if not self._fade_starts:
            self._fade_timer.stop()

    def _clear_fades(self) -> None:
        self._fade_starts.clear()
        self._fade_timer.stop()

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
        if self._scroll_bar is bar and self._scroll_target is not None:
            current = self._scroll_target
        target = max(bar.minimum(), min(bar.maximum(), current + pixels))
        if target == bar.value():
            # An opposite notch can cancel the pending trip exactly. Leaving
            # the old animation running here would keep scrolling the wrong
            # way, so stop it before returning.
            self._stop_scroll_animation()
            event.accept()
            return

        self._scroll_bar = bar
        self._scroll_start = bar.value()
        self._scroll_target = target
        self._scroll_started_at = time.perf_counter()
        self._scroll_timer.setInterval(self._scroll_frame_interval_ms())
        if not self._scroll_timer.isActive():
            self._scroll_timer.start()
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

    def _scroll_frame_interval_ms(self) -> int:
        """Match the active display's refresh rate, capped at 60-250 Hz."""
        screen = self.screen()
        rate = screen.refreshRate() if screen is not None else 60.0
        if rate <= 0:
            rate = 60.0
        return max(4, min(16, int(1000.0 / rate)))

    def _tick_scroll_animation(self) -> None:
        bar = self._scroll_bar
        target = self._scroll_target
        if bar is None or target is None:
            self._stop_scroll_animation()
            return

        elapsed_ms = (time.perf_counter() - self._scroll_started_at) * 1000.0
        progress = min(1.0, elapsed_ms / SCROLL_ANIMATION_MS)
        # Cubic ease-out gives an immediate response and a smooth settle.
        eased = 1.0 - (1.0 - progress) ** 3
        value = round(self._scroll_start + (target - self._scroll_start) * eased)
        bar.setValue(value)

        if progress >= 1.0 or value == target:
            if bar.value() != target:
                bar.setValue(target)
            self._stop_scroll_animation()

    def _stop_scroll_animation(self, *_args: object) -> None:
        self._scroll_timer.stop()
        self._scroll_bar = None
        self._scroll_target = None

    # -- drag and drop -------------------------------------------------

    def startDrag(self, supportedActions: Qt.DropAction) -> None:
        rows = self.selected_rows()
        if not rows:
            return
        mime = self._thumbnails.mimeData(self.selectedIndexes())
        self._dragging_rows = set(rows)
        self._drop_succeeded = False
        self.viewport().update()

        drag = QDrag(self)
        drag.setMimeData(mime)
        preview = self._drag_preview_pixmap(rows)
        if not preview.isNull():
            drag.setPixmap(preview)
            drag.setHotSpot(QPoint(preview.width() // 2, preview.height() // 2))

        result = drag.exec(Qt.DropAction.MoveAction)
        if result == Qt.DropAction.IgnoreAction or not self._drop_succeeded:
            self.snap_back(rows)
        else:
            self._clear_drag_state()

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if dropped_pdf(event) is not None:
            event.acceptProposedAction()
            return
        if self._has_page_drag(event):
            if not self._dragging_rows:
                self._dragging_rows = self._rows_from_mime(event.mimeData())
            self._update_drop_indicator(event.position().toPoint())
            event.acceptProposedAction()
            return
        event.ignore()

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:
        if dropped_pdf(event) is not None:
            event.acceptProposedAction()
            return
        if self._has_page_drag(event):
            pos = event.position().toPoint()
            self._update_drop_indicator(pos)
            self._update_drag_auto_scroll(pos)
            event.acceptProposedAction()
            return
        event.ignore()

    def dragLeaveEvent(self, event: QDragLeaveEvent) -> None:
        self._drop_indicator_rect = None
        self._drop_indicator_end = False
        self._auto_scroll_timer.stop()
        self._auto_scroll_step = 0
        self.viewport().update()
        super().dragLeaveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:
        pdf = dropped_pdf(event)
        if pdf is not None:
            self._clear_drag_state()
            event.acceptProposedAction()
            self.files_dropped.emit(str(pdf))
            return
        if self._has_page_drag(event):
            if self.page_count == 0:
                self.snap_back()
                event.ignore()
                return
            target = self._drop_target(event.position().toPoint())
            self._clear_drag_state()
            self._drop_succeeded = True
            self.pages_dropped.emit(target)
            if self._drop_succeeded:
                event.setDropAction(Qt.DropAction.MoveAction)
                event.accept()
            else:
                event.ignore()
            return
        event.ignore()

    def _has_page_drag(self, event) -> bool:
        return event.mimeData().hasFormat(PAGE_MIME_TYPE)

    def _rows_from_mime(self, mime: QMimeData) -> set[int]:
        raw = bytes(mime.data(PAGE_MIME_TYPE)).decode(errors="ignore")
        rows: set[int] = set()
        for part in raw.split(","):
            part = part.strip()
            if part.isdigit():
                rows.add(int(part))
        return rows

    def _clear_drag_state(self) -> None:
        self._dragging_rows.clear()
        self._drop_indicator_rect = None
        self._drop_indicator_end = False
        self._auto_scroll_timer.stop()
        self._auto_scroll_step = 0
        self.viewport().update()

    def _update_drop_indicator(self, position: QPoint) -> None:
        _, rect, is_end = self._drop_target_and_indicator(position)
        if rect != self._drop_indicator_rect or is_end != self._drop_indicator_end:
            self._drop_indicator_rect = rect
            self._drop_indicator_end = is_end
            self.viewport().update()

    def _update_drag_auto_scroll(self, position: QPoint) -> None:
        margin = self.autoScrollMargin()
        vh = self.viewport().height()
        if position.y() < margin:
            self._auto_scroll_step = -16
        elif position.y() > vh - margin:
            self._auto_scroll_step = 16
        else:
            self._auto_scroll_step = 0

        if self._auto_scroll_step != 0:
            if not self._auto_scroll_timer.isActive():
                self._auto_scroll_timer.start()
        else:
            self._auto_scroll_timer.stop()

    def _tick_drag_auto_scroll(self) -> None:
        if self._auto_scroll_step == 0:
            self._auto_scroll_timer.stop()
            return
        bar = self.verticalScrollBar()
        bar.setValue(bar.value() + self._auto_scroll_step)

    def _drag_preview_pixmap(self, rows: Sequence[int]) -> QPixmap:
        first_index = self._thumbnails.index(rows[0])
        thumb = first_index.data(Qt.ItemDataRole.DecorationRole)
        if not isinstance(thumb, QPixmap) or thumb.isNull():
            return QPixmap()
        preview_w = min(110, thumb.width())
        preview_h = round(preview_w * (thumb.height() / max(1, thumb.width())))
        scaled = thumb.scaled(
            QSize(preview_w, preview_h),
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        canvas = QPixmap(scaled.width() + 12, scaled.height() + 12)
        canvas.fill(Qt.GlobalColor.transparent)
        painter = QPainter(canvas)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            painter.setOpacity(0.88)
            accent = self.palette().color(QPalette.ColorRole.Highlight)
            on_accent = self.palette().color(QPalette.ColorRole.HighlightedText)
            card = QRectF(1, 1, canvas.width() - 2, canvas.height() - 2)
            painter.setBrush(self.palette().color(QPalette.ColorRole.Base))
            painter.setPen(QPen(accent, 2.0))
            painter.drawRoundedRect(card, 6, 6)
            painter.drawPixmap(6, 6, scaled)

            if len(rows) > 1:
                badge_text = f"{len(rows)} pages"
                metrics = painter.fontMetrics()
                bw = metrics.horizontalAdvance(badge_text) + 14
                bh = metrics.height() + 6
                badge = QRectF(
                    canvas.width() - bw - 4,
                    canvas.height() - bh - 4,
                    bw,
                    bh,
                )
                painter.setOpacity(1.0)
                painter.setBrush(accent)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.drawRoundedRect(badge, bh / 2, bh / 2)
                painter.setPen(on_accent)
                painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, badge_text)
        finally:
            painter.end()
        return canvas

    def _drop_target(self, position: QPoint) -> int:
        """Insertion index for a drop at ``position``."""
        target, _, _ = self._drop_target_and_indicator(position)
        return target

    def _drop_target_and_indicator(self, position: QPoint) -> tuple[int, QRect | None, bool]:
        """Return ``(insertion_index, indicator_bar_rect, is_end_of_doc)``."""
        count = self.page_count
        if count == 0:
            return 0, None, False

        index = self.indexAt(position)
        if index.isValid():
            rect = self.visualRect(index)
            if position.x() > rect.center().x():
                target = index.row() + 1
                bar_rect = QRect(rect.right() + 1, rect.top() + 6, 4, max(16, rect.height() - 12))
                return target, bar_rect, target == count
            bar_rect = QRect(rect.left() - 5, rect.top() + 6, 4, max(16, rect.height() - 12))
            return index.row(), bar_rect, False

        # Position is in a gap between items or in empty space.
        first, last = self._visible_rows(count)
        lo = max(0, first - 2)
        hi = min(count - 1, last + 2)
        band: list[tuple[int, QRect]] = []
        for row in range(lo, hi + 1):
            rect = self.visualRect(self._thumbnails.index(row))
            if not rect.isEmpty() and rect.top() <= position.y() <= rect.bottom():
                band.append((row, rect))

        if band:
            first_row, first_rect = band[0]
            if position.x() <= first_rect.left():
                bar_rect = QRect(
                    first_rect.left() - 5,
                    first_rect.top() + 6,
                    4,
                    max(16, first_rect.height() - 12),
                )
                return first_row, bar_rect, False

            last_row, last_rect = band[-1]
            if position.x() >= last_rect.right():
                bar_rect = QRect(
                    last_rect.right() + 1,
                    last_rect.top() + 6,
                    4,
                    max(16, last_rect.height() - 12),
                )
                if last_row == count - 1:
                    return count, bar_rect, True
                return last_row + 1, bar_rect, False

            for (_row_a, rect_a), (row_b, rect_b) in itertools.pairwise(band):
                if rect_a.right() <= position.x() <= rect_b.left():
                    mid_x = (rect_a.right() + rect_b.left()) // 2
                    bar_rect = QRect(
                        mid_x - 2,
                        rect_a.top() + 6,
                        4,
                        max(16, rect_a.height() - 12),
                    )
                    return row_b, bar_rect, False

        first_rect = self.visualRect(self._thumbnails.index(0))
        if not first_rect.isEmpty() and position.y() < first_rect.top():
            bar_rect = QRect(
                first_rect.left() - 5,
                first_rect.top() + 6,
                4,
                max(16, first_rect.height() - 12),
            )
            return 0, bar_rect, False

        # Empty space below all items -> automatically goes to the bottom.
        last_rect = self.visualRect(self._thumbnails.index(count - 1))
        if not last_rect.isEmpty():
            bar_rect = QRect(
                last_rect.right() + 1,
                last_rect.top() + 6,
                4,
                max(16, last_rect.height() - 12),
            )
        else:
            bar_rect = None
        return count, bar_rect, True

    # -- internals -----------------------------------------------------

    def _apply_grid(self) -> None:
        width = self._thumbnails.page_width
        height = round(width * 1.3)
        self.setIconSize(QSize(width, height))
        self.setGridSize(QSize(width + 26, height + 42))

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
        if (
            self._shut_down
            or self._defer_render
            or self._thumbnails.plan is None
            or self._thumbnails.page_count == 0
        ):
            return
        requests = self._thumbnails.pages_to_request(self._visible_pages())
        if requests:
            self._loader.request(requests)

    def _on_thumbnail_ready(self, row: int, generation: int, png: bytes) -> None:
        if self._shut_down:
            return
        self._thumbnails.apply_thumbnail(row, generation, png)
        if (
            self.isVisible()
            and generation == self._thumbnails.generation
            and 0 <= row < self.page_count
        ):
            self._fade_starts[row] = time.perf_counter()
            self._fade_timer.setInterval(self._scroll_frame_interval_ms())
            if not self._fade_timer.isActive():
                self._fade_timer.start()

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        if self._thumbnails.page_count != 0:
            if self._drop_indicator_rect is not None:
                self._paint_drop_indicator()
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

    def _paint_drop_indicator(self) -> None:
        bar_rect = self._drop_indicator_rect
        if bar_rect is None:
            return
        painter = QPainter(self.viewport())
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            accent = self.palette().color(QPalette.ColorRole.Highlight)
            on_accent = self.palette().color(QPalette.ColorRole.HighlightedText)

            # Vertical insertion bar with circular end-caps.
            painter.setBrush(accent)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRoundedRect(QRectF(bar_rect), 2.0, 2.0)

            cx = bar_rect.center().x() + 0.5
            cap_r = 4.0
            painter.drawEllipse(QPointF(cx, bar_rect.top()), cap_r, cap_r)
            painter.drawEllipse(QPointF(cx, bar_rect.bottom()), cap_r, cap_r)

            if self._drop_indicator_end:
                label = "End"
                font = painter.font()
                font.setBold(True)
                if font.pointSizeF() > 0:
                    font.setPointSizeF(max(8.0, font.pointSizeF() - 1.0))
                painter.setFont(font)
                metrics = painter.fontMetrics()
                pw = metrics.horizontalAdvance(label) + 12
                ph = metrics.height() + 4
                vp = self.viewport().rect()
                pill_x = min(bar_rect.right() + 6, vp.right() - pw - 6)
                pill_y = max(
                    vp.top() + 4,
                    min(bar_rect.center().y() - ph // 2, vp.bottom() - ph - 4),
                )
                pill_rect = QRectF(pill_x, pill_y, pw, ph)
                painter.setBrush(accent)
                painter.drawRoundedRect(pill_rect, ph / 2, ph / 2)
                painter.setPen(on_accent)
                painter.drawText(pill_rect, Qt.AlignmentFlag.AlignCenter, label)
        finally:
            painter.end()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._stop_scroll_animation()
        self._request_visible()

    def closeEvent(self, event) -> None:
        self.shutdown()
        super().closeEvent(event)
