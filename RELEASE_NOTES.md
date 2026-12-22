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
