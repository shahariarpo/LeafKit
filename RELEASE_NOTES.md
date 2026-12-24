# LeafKit v1.0.0 Release Notes

## What's New in v1.0.0

**UI polish & animations**
- Added smooth cross-tab fade transitions (`FadeStackedWidget`) when switching tools.
- Added a cubic ease-out fade-in as newly rendered page thumbnails appear in the Edit pages grid.
- Animated progress bar updates and added a fade-in for the **Open folder** button when a job finishes.
- Added centered empty-state hints in the **Edit pages**, **Merge**, and **Images to PDF** lists, along with per-pixel vertical scrolling in the Merge and Images lists.
- Polished QSS styling for menus, tooltips, spin boxes, accent buttons, and the thumbnail zoom slider, and added a live pixel-width tooltip to the zoom slider.
- Added **Help → About LeafKit** showing the application version and overview.

**Performance**
- Deferred thumbnail re-rendering while dragging the zoom slider, displaying scaled skeleton placeholders until the slider is released.

**Compress tab**
- Added drag-and-drop support to load a PDF directly onto the **Compress** tab.

---

# LeafKit v0.4.0 Release Notes

Split tab redesign and quality-of-life release of LeafKit, a fast, fully offline
desktop PDF toolkit built with Python, PySide6, pikepdf, and pypdfium2.

## What's New in v0.4.0

**Split tab**
- **Preview + right options bar layout:** the Split tab now displays a lazy
  thumbnail preview of the PDF in the center with all split options stacked
  cleanly in a narrower right-hand sidebar (`QFrame#splitOptionsBar`) that
  adapts to Light, Dark, and System themes.
- **Drag-and-drop support:** drop a PDF directly onto the Split preview or
  options sidebar to load it without leaving the Split tab.
- **New "Selection" split mode:** toggle pages in the preview with a single
  click (no `Ctrl` needed), automatically switch **Split by** to **Selection**
  when you click a page, view the live compact range summary (e.g. `1-3, 5`),
  use **Select all** / **Clear**, and split directly into grouped ranges.
- **Stacked output folder picker:** the output folder path field spans the full
  width of the right sidebar with the **Browse…** button placed neatly below it.

**Thumbnail rendering**
- Fixed a generation counter desync in `ThumbnailView` where calling
  `set_thumbnail_width()` before loading a PDF (or after `clear()`) caused
  rendered thumbnails to be silently discarded.

**Window**
- Increased the default window size by 15% (`1265 × 874`) while keeping the
  original aspect ratio.

---

# LeafKit v0.3.0 Release Notes

UI and quality-of-life release of LeafKit, a fast, fully offline desktop PDF
toolkit built with Python, PySide6, pikepdf, and pypdfium2.

## What's New in v0.3.0

**Merge tab**
- **First-page thumbnails:** every PDF in the merge list now shows a thumbnail of
  its first page, rendered off the GUI thread with a placeholder card while
  loading, so you can recognize each file at a glance.
- **Clear drag-and-drop position:** dragging a PDF to reorder paints a custom
  accent-colored insertion bar with a contrasting outline at the exact gap where
  the file will land, instead of Qt's faint built-in hairline indicator.

**Images to PDF (new tool)**
- Batch-convert JPG, JPEG, PNG, WebP, BMP, and TIFF images into one combined PDF
  or one PDF per image.
- Drag-and-drop reordering, plus drop image files or whole folders straight onto
  the list.
- Large 200×200 thumbnail previews for every image, decoded off the GUI thread
  with Pillow (works with the Qt image plugins excluded from packaged builds).
- EXIF orientation applied (lossless 90/180/270 rotation for JPEGs where
  possible; mirrored orientations re-encoded), and transparent PNGs flattened
  onto white.
- Page size (Fit to image / A4 / Letter), orientation (auto / portrait /
  landscape), fit mode (fit / fill / stretch), and millimeter margins.
- Natural filename sorting (`img2` before `img10`) until you drag to reorder;
  once reordered, the manual order is kept when more images are added.
- Corrupt or unreadable images are skipped and listed with reasons instead of
  aborting the batch; the job only fails if every input was skipped.

**Navigation & layout**
- New side navigation menu with per-tool icons replaces the top bar menu.
- The sidebar is horizontally non-scrollable.

**Thumbnail grid (Edit pages)**
- Animated, pixel-based mouse-wheel/trackpad scrolling with a refresh-rate
  matched timer (60–250 Hz) and cubic ease-out interpolation; scroll direction,
  speed, and opposite-notch cancellation are all corrected.
- Scroll position and unchanged thumbnail caches are now preserved across page
  edits (rotate, delete, reorder).
- The first-layout timer is stopped on `ThumbnailView.shutdown()`.

**Safety & reliability**
- Multi-file output commits (Split, one-PDF-per-image) are reversible and
  no-clobber safe: pre-existing destinations are backed up before commit and
  restored if a later write fails; newly created outputs from a failed run are
  removed.
- Atomic temp-file-then-rename writes; never overwrites the original document;
  prompts before replacing existing files or discarding unsaved changes.

**Themes & settings**
- System palette, Light, and Dark modes; default output folder, default
  compression preset, and recent files stored locally through `QSettings`.

**CI & testing**
- Tests run headless via Qt's offscreen platform; dedicated lint job, pip
  caching, and a Python 3.11/3.12 matrix; an automated architecture test pins
  the runtime dependency set and confirms no package makes network calls.

## Core Features

- **100% offline & private:** No analytics, telemetry, update checks, or
  network code. Runtime dependencies are pinned and audited by automated tests.
- **Page editor:** Lazy-rendered thumbnail grid (via pypdfium2) with zoom
  slider, multi-select, rotate left/right, delete, drag-to-reorder, and full
  undo/redo (`QUndoStack`).
- **Merge:** Combine multiple PDFs in custom order with drag-to-reorder,
  per-file page counts, first-page thumbnails, and a clearly marked drop
  position while reordering.
- **Split:** Split by page ranges (`1-3, 5, 8-end`), every N pages, or one file
  per page, with live range validation.
- **Compress:** Object stream optimization, Flate recompression, unreferenced
  resource cleanup, and image downsampling with `Light`, `Balanced`, and
  `Strong` presets. Keeps the original bytes when compression does not reduce
  file size.
- **Images to PDF:** Convert and reorder batches of images into a single PDF or
  individual PDFs.
- **Safe file handling:** Atomic temp-file-then-rename writes; never overwrites
  the original document; prompts before replacing existing files or discarding
  unsaved changes.
- **Themes & settings:** System palette, Light, and Dark modes; configurable
  default output folder and compression preset stored locally with `QSettings`;
  recent files list.

---

# LeafKit v0.2.0 Release Notes

Feature and polish release of LeafKit, a fast, fully offline desktop PDF toolkit built with Python, PySide6, pikepdf, and pypdfium2.

## What's New in v0.2.0

- **Images to PDF:** Added a batch Images-to-PDF tool supporting drag-and-drop reordering, direct file drops, large thumbnail previews, and combined or per-image PDF output.
- **High-refresh-rate smooth scrolling:** Added animated, pixel-based mouse-wheel and trackpad scrolling in the thumbnail grid, driven by a refresh-rate-matched timer (60–250 Hz) with cubic ease-out interpolation. Fixed wheel/trackpad scroll direction, speed, and opposite-notch cancellation.
- **Edit pages UX:** Reworked Edit pages tab selection and drag-and-drop reordering, and preserved scroll position and unchanged thumbnail caches across page edits.
- **Safe multi-file commits:** Made multi-file output commits reversible and no-clobber safe.
- **Stability & CI:** Hardened timer cleanup in `ThumbnailView.shutdown()`, fixed Windows `QUrl` path comparisons in tests, and streamlined CI with a dedicated lint job and pip caching.

## Core Features

- **100% offline & private:** No analytics, telemetry, update checks, or network code. Runtime dependencies are pinned and audited by automated tests.
- **Page editor:** Lazy-rendered thumbnail grid (via pypdfium2) with zoom slider, multi-select, rotate left/right, delete, drag-to-reorder, and full undo/redo (`QUndoStack`).
- **Merge:** Combine multiple PDFs in custom order with drag-to-reorder and per-file page counts.
- **Split:** Split by page ranges (`1-3, 5, 8-end`), every N pages, or one file per page, with live validation.
- **Compress:** Object stream optimization, Flate recompression, unreferenced resource cleanup, and image downsampling with `Light`, `Balanced`, and `Strong` presets. Keeps the original bytes when compression does not reduce file size.
- **Images to PDF:** Convert and reorder batches of images into a single PDF or individual PDFs.
- **Safe file handling:** Atomic temp-file-then-rename writes; never overwrites the original document; prompts before replacing existing files or discarding unsaved changes.
- **Themes & settings:** System palette, Light, and Dark modes; configurable default output folder and compression preset stored locally with `QSettings`; recent files list.
