"""Main window: page grid, editing actions, undo/redo, and safe saving."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QEvent, QSize, Qt
from PySide6.QtGui import (
    QAction,
    QDragEnterEvent,
    QDropEvent,
    QIcon,
    QKeySequence,
    QPalette,
    QUndoCommand,
    QUndoStack,
)
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QSizePolicy,
    QSlider,
    QWidget,
)

from leafkit import __version__
from leafkit.core.errors import LeafKitError, OutputExistsError
from leafkit.core.pagedoc import PagePlan
from leafkit.ui.compress_panel import CompressPanel
from leafkit.ui.dialogs import SettingsDialog
from leafkit.ui.icon import app_icon, themed_icon
from leafkit.ui.images_panel import ImagesPanel
from leafkit.ui.merge_panel import MergePanel
from leafkit.ui.settings import Settings
from leafkit.ui.split_panel import SplitPanel
from leafkit.ui.theme import apply_theme
from leafkit.ui.thumbnail_view import (
    DEFAULT_THUMBNAIL_WIDTH,
    EMPTY_STATE_TITLE,
    MAX_THUMBNAIL_WIDTH,
    MIN_THUMBNAIL_WIDTH,
    ThumbnailView,
    dropped_pdf,
)
from leafkit.ui.widgets import FadeStackedWidget

ZOOM_STEP = 20

# Sidebar entries in display order: (label, icon name). Icons live in
# ui/assets/nav-<name>.svg and are tinted with the active theme's text color.
NAV_ITEMS: tuple[tuple[str, str], ...] = (
    ("Edit pages", "edit"),
    ("Merge", "merge"),
    ("Split", "split"),
    ("Compress", "compress"),
    ("Images to PDF", "images"),
)

SIDEBAR_WIDTH = 200


def _nav_icon(name: str, color: str | None = None) -> QIcon:
    """A navigation icon tinted with the window text color (or a given color)."""
    if color is not None:
        return themed_icon(name, color)
    # QPalette's default-constructed color is valid but arbitrary, so read
    # the real palette from the running application when there is one.
    app = QApplication.instance()
    if app is not None:
        return themed_icon(name, app.palette().color(QPalette.ColorRole.Text).name())
    return themed_icon(name, "#1d2733")


class _PlanEdit(QUndoCommand):
    """One undoable step: swap the whole plan for another.

    Plans are immutable, so keeping before/after snapshots makes rotate,
    delete, and reorder share a single, obviously-correct undo path.
    """

    def __init__(
        self,
        window: MainWindow,
        before: PagePlan,
        after: PagePlan,
        text: str,
    ) -> None:
        super().__init__(text)
        self._window = window
        self._before = before
        self._after = after

    def undo(self) -> None:
        self._window._apply_plan(self._before)

    def redo(self) -> None:
        self._window._apply_plan(self._after)


class MainWindow(QMainWindow):
    """Top-level window: open a PDF, edit its pages, and save a copy."""

    def __init__(self, settings: Settings | None = None) -> None:
        super().__init__()
        self.settings = settings if settings is not None else Settings()
        self.setWindowTitle("LeafKit")
        self.setWindowIcon(app_icon())
        self.setAcceptDrops(True)
        self.resize(1265, 874)

        self._plan: PagePlan | None = None
        self._saved_plan: PagePlan | None = None
        self._last_saved: Path | None = None
        self._undo = QUndoStack(self)

        self.view = ThumbnailView(self)
        self.merge_panel = MergePanel(self.settings, self)
        self.split_panel = SplitPanel(self.settings, self)
        self.compress_panel = CompressPanel(self.settings, self)
        self.images_panel = ImagesPanel(self.settings, self)
        self.tools = (
            self.merge_panel,
            self.split_panel,
            self.compress_panel,
            self.images_panel,
        )

        # Navigation: a list of tool names on the left, screens on the right.
        # The list is the single source of truth; the stack follows it.
        self.sidebar = QListWidget(self)
        self.sidebar.setObjectName("sidebar")
        for label, icon_name in NAV_ITEMS:
            item = QListWidgetItem(label)
            item.setSizeHint(QSize(SIDEBAR_WIDTH, 44))
            item.setIcon(_nav_icon(icon_name))
            self.sidebar.addItem(item)
        self.sidebar.setCurrentRow(0)
        self.sidebar.setFrameShape(QFrame.Shape.NoFrame)
        self.sidebar.setTextElideMode(Qt.TextElideMode.ElideNone)
        self.sidebar.setFixedWidth(SIDEBAR_WIDTH)
        self.sidebar.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

        self.pages = FadeStackedWidget(self)
        self.pages.addWidget(self.view)
        self.pages.addWidget(self.merge_panel)
        self.pages.addWidget(self.split_panel)
        self.pages.addWidget(self.compress_panel)
        self.pages.addWidget(self.images_panel)

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        body.addWidget(self.sidebar)
        body.addWidget(self.pages, 1)
        centre = QWidget(self)
        centre.setLayout(body)
        self.setCentralWidget(centre)

        self.sidebar.currentRowChanged.connect(self._nav_changed)
        self.pages.currentChanged.connect(self._page_changed)
        self.view.files_dropped.connect(lambda name: self.open_pdf(Path(name)))
        self.view.pages_dropped.connect(self.move_selected_to)
        self.view.selectionModel().selectionChanged.connect(self._update_state)

        self._build_actions()
        self._build_menus()
        self._build_toolbar()
        self._build_status_bar()
        self._update_state()

    # -- construction --------------------------------------------------

    def _nav_changed(self, row: int) -> None:
        """Follow the sidebar selection into the page stack."""
        if 0 <= row < self.pages.count():
            self.pages.setCurrentIndex(row)

    def _page_changed(self, index: int) -> None:
        """Sync the sidebar highlight and status bar with the shown page."""
        if self.sidebar.currentRow() != index:
            # Setting the row re-enters _nav_changed, which targets the page
            # already shown, so the stack emits nothing and recursion stops.
            self.sidebar.setCurrentRow(index)
        self._tab_changed(index)

    def changeEvent(self, event) -> None:
        """Re-tint the sidebar icons when the palette changes (light/dark/system)."""
        if event.type() == QEvent.Type.PaletteChange:
            self._retint_sidebar()
        super().changeEvent(event)

    def _retint_sidebar(self) -> None:
        color = self.palette().color(QPalette.ColorRole.WindowText).name()
        for row, (_label, icon_name) in enumerate(NAV_ITEMS):
            item = self.sidebar.item(row)
            if item is not None:
                item.setIcon(_nav_icon(icon_name, color))

    def _build_actions(self) -> None:
        self.open_action = QAction("&Open…", self)
        self.open_action.setShortcut(QKeySequence.StandardKey.Open)
        self.open_action.triggered.connect(self._choose_file)

        self.save_action = QAction("&Save", self)
        self.save_action.setShortcut(QKeySequence.StandardKey.Save)
        self.save_action.triggered.connect(self.save)

        self.save_as_action = QAction("Save &As…", self)
        self.save_as_action.setShortcut(QKeySequence.StandardKey.SaveAs)
        self.save_as_action.triggered.connect(self.save_as)

        self.quit_action = QAction("&Quit", self)
        self.quit_action.setShortcut(QKeySequence.StandardKey.Quit)
        self.quit_action.triggered.connect(self.close)

        self.settings_action = QAction("&Settings…", self)
        self.settings_action.setShortcut(QKeySequence("Ctrl+,"))
        self.settings_action.setMenuRole(QAction.MenuRole.PreferencesRole)
        self.settings_action.triggered.connect(self.open_settings)

        self.undo_action = self._undo.createUndoAction(self, "&Undo")
        self.undo_action.setShortcut(QKeySequence.StandardKey.Undo)
        self.redo_action = self._undo.createRedoAction(self, "&Redo")
        self.redo_action.setShortcut(QKeySequence.StandardKey.Redo)

        self.rotate_left_action = QAction("Rotate &Left", self)
        self.rotate_left_action.setShortcut(QKeySequence("Ctrl+Shift+R"))
        self.rotate_left_action.triggered.connect(lambda: self.rotate_selected(-90))

        self.rotate_right_action = QAction("Rotate &Right", self)
        self.rotate_right_action.setShortcut(QKeySequence("Ctrl+R"))
        self.rotate_right_action.triggered.connect(lambda: self.rotate_selected(90))

        self.delete_action = QAction("&Delete Pages", self)
        self.delete_action.setShortcut(QKeySequence.StandardKey.Delete)
        self.delete_action.triggered.connect(self.delete_selected)

        self.select_all_action = QAction("Select &All", self)
        self.select_all_action.setShortcut(QKeySequence.StandardKey.SelectAll)
        self.select_all_action.triggered.connect(self.view.selectAll)

        self.zoom_in_action = QAction("Zoom &In", self)
        self.zoom_in_action.setShortcut(QKeySequence("Ctrl+="))
        self.zoom_in_action.triggered.connect(
            lambda: self._set_zoom(self.view.thumbnail_width + ZOOM_STEP)
        )

        self.zoom_out_action = QAction("Zoom &Out", self)
        self.zoom_out_action.setShortcut(QKeySequence("Ctrl+-"))
        self.zoom_out_action.triggered.connect(
            lambda: self._set_zoom(self.view.thumbnail_width - ZOOM_STEP)
        )

        self.zoom_reset_action = QAction("&Reset Zoom", self)
        self.zoom_reset_action.setShortcut(QKeySequence("Ctrl+0"))
        self.zoom_reset_action.triggered.connect(lambda: self._set_zoom(DEFAULT_THUMBNAIL_WIDTH))

        self.about_action = QAction("&About LeafKit", self)
        self.about_action.setMenuRole(QAction.MenuRole.AboutRole)
        self.about_action.triggered.connect(self.open_about)

    def _build_menus(self) -> None:
        file_menu = self.menuBar().addMenu("&File")
        file_menu.addAction(self.open_action)
        self.recent_menu = file_menu.addMenu("Open &Recent")
        file_menu.addSeparator()
        file_menu.addAction(self.save_action)
        file_menu.addAction(self.save_as_action)
        file_menu.addSeparator()
        file_menu.addAction(self.quit_action)

        edit_menu = self.menuBar().addMenu("&Edit")
        edit_menu.addAction(self.undo_action)
        edit_menu.addAction(self.redo_action)
        edit_menu.addSeparator()
        edit_menu.addAction(self.rotate_left_action)
        edit_menu.addAction(self.rotate_right_action)
        edit_menu.addAction(self.delete_action)
        edit_menu.addSeparator()
        edit_menu.addAction(self.select_all_action)
        edit_menu.addSeparator()
        edit_menu.addAction(self.settings_action)
        self._rebuild_recent_menu()

        view_menu = self.menuBar().addMenu("&View")
        view_menu.addAction(self.zoom_in_action)
        view_menu.addAction(self.zoom_out_action)
        view_menu.addAction(self.zoom_reset_action)

        help_menu = self.menuBar().addMenu("&Help")
        help_menu.addAction(self.about_action)

    def _build_toolbar(self) -> None:
        toolbar = self.addToolBar("Main")
        toolbar.setMovable(False)
        for action in (
            self.open_action,
            self.save_action,
            None,
            self.undo_action,
            self.redo_action,
            None,
            self.rotate_left_action,
            self.rotate_right_action,
            self.delete_action,
        ):
            if action is None:
                toolbar.addSeparator()
            else:
                toolbar.addAction(action)

        spacer = QWidget(self)
        spacer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        toolbar.addWidget(spacer)
        toolbar.addWidget(QLabel("Thumbnail size"))
        self.zoom_slider = QSlider(Qt.Orientation.Horizontal, self)
        self.zoom_slider.setRange(MIN_THUMBNAIL_WIDTH, MAX_THUMBNAIL_WIDTH)
        self.zoom_slider.setValue(DEFAULT_THUMBNAIL_WIDTH)
        self.zoom_slider.setFixedWidth(180)
        self.zoom_slider.setToolTip(f"Thumbnail width: {DEFAULT_THUMBNAIL_WIDTH} px")
        self.zoom_slider.valueChanged.connect(self._on_zoom_slider_changed)
        self.zoom_slider.sliderReleased.connect(self._on_zoom_slider_released)
        toolbar.addWidget(self.zoom_slider)

    def _build_status_bar(self) -> None:
        self._page_label = QLabel("No document")
        self.statusBar().addPermanentWidget(self._page_label)
        self.statusBar().showMessage(EMPTY_STATE_TITLE)

    # -- drag and drop -------------------------------------------------

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if dropped_pdf(event) is not None:
            event.acceptProposedAction()
            return
        super().dragEnterEvent(event)

    def dragMoveEvent(self, event) -> None:
        if dropped_pdf(event) is not None:
            event.acceptProposedAction()
            return
        super().dragMoveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:
        pdf = dropped_pdf(event)
        if pdf is not None:
            event.acceptProposedAction()
            self.open_pdf(pdf)
            return
        super().dropEvent(event)

    # -- document lifecycle --------------------------------------------

    def open_pdf(self, path: Path) -> None:
        """Open ``path``, asking first if the current document has edits."""
        path = Path(path)
        if not self._confirm_discard():
            return
        try:
            plan = PagePlan.from_pdf(path)
        except LeafKitError as exc:
            QMessageBox.critical(self, "Cannot open PDF", str(exc))
            return
        self._plan = plan
        self._saved_plan = plan
        self._last_saved = None
        self._undo.clear()
        self.view.set_plan(plan)
        self.pages.setCurrentWidget(self.view)
        self._remember_recent(path)
        self._update_state()
        self.statusBar().showMessage(f"Opened {path.name}", 4000)

    def save(self) -> bool:
        """Write to the last saved path, or ask for one the first time."""
        if self._plan is None:
            return False
        if self._last_saved is None:
            return self.save_as()
        # The user already picked this target, so later saves do not re-ask.
        return self._write_to(self._last_saved, confirm_existing=False)

    def save_as(self) -> bool:
        """Ask for a target and write the edited document there."""
        if self._plan is None:
            return False
        folder = self.settings.default_output_folder or self._plan.source.parent
        suggested = self._last_saved or folder / f"{self._plan.source.stem} (edited).pdf"
        filename, _ = QFileDialog.getSaveFileName(
            self,
            "Save As",
            str(suggested),
            "PDF files (*.pdf);;All files (*)",
        )
        if not filename:
            return False
        target = Path(filename)
        if target.suffix.lower() != ".pdf":
            target = target.with_name(f"{target.name}.pdf")
        return self._write_to(target)

    def _write_to(self, target: Path, *, confirm_existing: bool = True) -> bool:
        if self._plan is None:
            return False
        overwrite = target.exists()
        if overwrite and confirm_existing and not self._confirm_replace(target):
            return False
        try:
            self._plan.save(target, overwrite=overwrite)
        except OutputExistsError:
            # The file appeared between the check and the write.
            if not self._confirm_replace(target):
                return False
            try:
                self._plan.save(target, overwrite=True)
            except (LeafKitError, OSError) as exc:
                QMessageBox.critical(self, "Cannot save PDF", str(exc))
                return False
        except LeafKitError as exc:
            QMessageBox.critical(self, "Cannot save PDF", str(exc))
            return False
        except OSError as exc:
            QMessageBox.critical(self, "Cannot save PDF", f"Could not write {target.name}:\n{exc}")
            return False
        self._saved_plan = self._plan
        self._last_saved = target
        self._update_state()
        self.statusBar().showMessage(f"Saved to {target}", 5000)
        return True

    def _confirm_replace(self, target: Path) -> bool:
        answer = QMessageBox.question(
            self,
            "Replace file?",
            f"{target.name} already exists. Replace it?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return answer == QMessageBox.StandardButton.Yes

    def _confirm_discard(self) -> bool:
        """Return True when it is safe to replace or close the document."""
        if not self.is_dirty:
            return True
        answer = QMessageBox.warning(
            self,
            "Unsaved changes",
            "This document has unsaved changes. Save them first?",
            QMessageBox.StandardButton.Save
            | QMessageBox.StandardButton.Discard
            | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Save,
        )
        if answer == QMessageBox.StandardButton.Save:
            return self.save()
        return answer == QMessageBox.StandardButton.Discard

    @property
    def is_dirty(self) -> bool:
        return self._plan is not None and self._plan != self._saved_plan

    @property
    def plan(self) -> PagePlan | None:
        return self._plan

    @property
    def undo_stack(self) -> QUndoStack:
        return self._undo

    # -- edits ---------------------------------------------------------

    def rotate_selected(self, delta: int) -> None:
        """Rotate the selected rows by ``delta`` degrees (negative turns left)."""
        if self._plan is None:
            return
        rows = self.view.selected_rows()
        if not rows:
            return
        text = "Rotate left" if delta < 0 else "Rotate right"
        self._push(self._plan.rotated(rows, delta), text)

    def delete_selected(self) -> None:
        if self._plan is None:
            return
        rows = self.view.selected_rows()
        if not rows:
            return
        try:
            edited = self._plan.without(rows)
        except LeafKitError as exc:
            QMessageBox.information(self, "Cannot delete pages", str(exc))
            return
        self._push(edited, "Delete pages")

    def move_selected_to(self, target: int) -> None:
        """Reorder the selected rows before ``target`` (drop position)."""
        if self._plan is None:
            self.view.snap_back()
            return
        rows = self.view.selected_rows()
        if not rows:
            self.view.snap_back()
            return
        try:
            edited = self._plan.moved(rows, target)
        except LeafKitError as exc:
            self.view.snap_back(rows)
            QMessageBox.information(self, "Cannot move pages", str(exc))
            return
        if edited is self._plan:
            self.view.snap_back(rows)
            return
        self._push(edited, "Reorder pages")
        start = target - sum(1 for row in rows if row < target)
        start = max(0, min(start, edited.page_count - len(rows)))
        self.view.select_rows(range(start, start + len(rows)))

    def _push(self, edited: PagePlan, text: str) -> None:
        assert self._plan is not None
        if edited is self._plan:
            return
        self._undo.push(_PlanEdit(self, self._plan, edited, text))

    def _apply_plan(self, plan: PagePlan) -> None:
        selected = self.view.selected_rows()
        self._plan = plan
        self.view.update_plan(plan)
        self.view.select_rows(selected)
        self._update_state()

    def _on_zoom_slider_changed(self, width: int) -> None:
        self._set_zoom(width, defer_render=self.zoom_slider.isSliderDown())

    def _on_zoom_slider_released(self) -> None:
        self._set_zoom(self.zoom_slider.value(), defer_render=False)

    def _set_zoom(self, width: int, *, defer_render: bool = False) -> None:
        self.view.set_thumbnail_width(width, defer_render=defer_render)
        actual = self.view.thumbnail_width
        self.zoom_slider.blockSignals(True)
        self.zoom_slider.setValue(actual)
        self.zoom_slider.setToolTip(f"Thumbnail width: {actual} px")
        self.zoom_slider.blockSignals(False)

    # -- state ---------------------------------------------------------

    def _update_state(self, *_args: object) -> None:
        has_document = self._plan is not None
        selection = self.view.selected_rows()
        has_selection = has_document and bool(selection)

        on_editor = self.pages.currentWidget() is self.view
        self.save_action.setEnabled(has_document and self.is_dirty)
        self.save_as_action.setEnabled(has_document)
        self.rotate_left_action.setEnabled(has_selection and on_editor)
        self.rotate_right_action.setEnabled(has_selection and on_editor)
        self.delete_action.setEnabled(has_selection and on_editor)
        self.select_all_action.setEnabled(has_document and on_editor)
        self.zoom_in_action.setEnabled(has_document and on_editor)
        self.zoom_out_action.setEnabled(has_document and on_editor)
        self.zoom_reset_action.setEnabled(has_document and on_editor)
        self.zoom_slider.setEnabled(has_document and on_editor)

        if self._plan is None:
            self.setWindowTitle("LeafKit")
            self._page_label.setText("No document")
            return

        name = self._plan.source.name
        marker = " •" if self.is_dirty else ""
        self.setWindowTitle(f"LeafKit — {name}{marker}")
        counts = f"{self._plan.page_count} pages"
        if selection:
            counts += f" · {len(selection)} selected"
        self._page_label.setText(counts)

    def _tab_changed(self, index: int) -> None:
        if self.pages.widget(index) is self.view:
            self._page_label.setVisible(True)
            if self._plan is None:
                self.statusBar().showMessage(EMPTY_STATE_TITLE)
        else:
            self._page_label.setVisible(False)
            self.statusBar().clearMessage()
        self._update_state()

    # -- recent files and settings -------------------------------------

    def _remember_recent(self, path: Path) -> None:
        self.settings.add_recent_file(path)
        self.settings.sync()
        self._rebuild_recent_menu()

    def _rebuild_recent_menu(self) -> None:
        menu = self.recent_menu
        menu.clear()
        entries = self.settings.recent_files
        if not entries:
            empty = menu.addAction("No recent files")
            empty.setEnabled(False)
            return
        for path in entries:
            action = menu.addAction(path.name.replace("&", "&&"))
            action.setToolTip(str(path))
            action.triggered.connect(lambda checked=False, target=path: self.open_recent(target))
        menu.addSeparator()
        clear_action = menu.addAction("Clear Recent Files")
        clear_action.triggered.connect(self._clear_recent_files)

    def open_recent(self, path: Path) -> None:
        """Open a recent entry, dropping it from the list if it disappeared."""
        path = Path(path)
        if not path.is_file():
            QMessageBox.information(
                self,
                "File not found",
                f"{path.name} is no longer available. It was removed from the recent list.",
            )
            self.settings.remove_recent_file(path)
            self.settings.sync()
            self._rebuild_recent_menu()
            return
        self.open_pdf(path)

    def _clear_recent_files(self) -> None:
        self.settings.clear_recent_files()
        self.settings.sync()
        self._rebuild_recent_menu()

    def open_settings(self) -> None:
        dialog = SettingsDialog(self.settings, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self._apply_theme()
            self.split_panel.apply_settings()
            self.compress_panel.apply_settings()

    def open_about(self) -> None:
        QMessageBox.about(
            self,
            "About LeafKit",
            (
                f"<h3>LeafKit {__version__}</h3>"
                "<p>Fast, fully offline desktop PDF toolkit.</p>"
                "<p>Rotate, reorder, delete, merge, split, compress PDFs, "
                "and convert images to PDF — all locally on your computer. "
                "No data ever leaves your device.</p>"
            ),
        )

    def _apply_theme(self) -> None:
        app = QApplication.instance()
        if app is not None:
            apply_theme(app, self.settings.theme)

    def _choose_file(self) -> None:
        filename, _ = QFileDialog.getOpenFileName(
            self,
            "Open PDF",
            "",
            "PDF files (*.pdf);;All files (*)",
        )
        if filename:
            self.open_pdf(Path(filename))

    # -- shutdown ------------------------------------------------------

    def closeEvent(self, event) -> None:
        if not self._confirm_discard():
            event.ignore()
            return
        self.view.shutdown()
        for panel in self.tools:
            panel.shutdown()
        event.accept()
