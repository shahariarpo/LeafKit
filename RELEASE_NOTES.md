# LeafKit v0.1.0 Release Notes

Initial release of LeafKit, a fast, fully offline desktop PDF toolkit built with Python, PySide6, pikepdf, and pypdfium2.

## Highlights

- **100% offline & private:** No analytics, telemetry, update checks, or network code. Runtime dependencies are pinned and audited by automated tests.
- **Page editor:** Lazy-rendered thumbnail grid (via pypdfium2) with zoom slider, multi-select, rotate left/right, delete, drag-to-reorder, and full undo/redo (`QUndoStack`).
- **Merge:** Combine multiple PDFs in custom order with drag-to-reorder and per-file page counts.
- **Split:** Split by page ranges (`1-3, 5, 8-end`), every N pages, or one file per page, with live validation.
- **Compress:** Object stream optimization, Flate recompression, unreferenced resource cleanup, and image downsampling with `Light`, `Balanced`, and `Strong` presets. Keeps the original bytes when compression does not reduce file size.
- **Safe file handling:** Atomic temp-file-then-rename writes; never overwrites the original document; prompts before replacing existing files or discarding unsaved changes.
- **Background jobs:** Merge, Split, and Compress run off the UI thread with progress reporting, cancellation (cleaning up temp files), and an **Open folder** action on completion.
- **Themes & settings:** System palette, Light, and Dark modes; configurable default output folder and compression preset stored locally with `QSettings`; recent files list.

## Hardening & Packaging

- Added `--self-test` headless verification mode and `packaging/verify-offline.sh` for running packaged builds in an isolated network namespace.
- Excluded unused Qt modules and plugins (`QtNetwork`, `QtQml`, `QtQuick`, `QtPdf`, `QtOpenGL`, GTK3 theme, and unused image/platform plugins) from `packaging/pyinstaller.spec`.
- Added stress tests covering spaces/Unicode filenames, read-only output folders, full-disk write failures, and source files deleted while open.
- Added third-party license notices in `LICENSES` and bundled them in PyInstaller, AppImage, and Windows builds.
- Added Inno Setup installer script (`packaging/windows/leafkit.iss`) and updated CI (`.github/workflows/build.yml`) to run `--self-test` and build the installer on Windows.
- Added reproducible benchmark script (`scripts/benchmark.py`) and recorded results in `README.md`.

## Benchmarks

Measured on Linux 7.3.8-1-cachyos (x86_64), AMD Ryzen 5 7600 6-Core Processor, 30 GiB RAM, Python 3.14.10:

- Open 500-page PDF: 0.00 s
- Render first thumbnail (180 px): 0.01 s
- Merge 20 files (500 pages): 0.03 s
- Compress 217.3 MB PDF (`Balanced`): 2.29 s (217.3 MB → 10.2 MB, 95% saved)

## Known Limitations

- Password-protected PDFs are not supported yet and show a clear error dialog when opened.
- Ghostscript is intentionally not bundled (AGPL license).
- Clean-machine verification on hosts without Python installed should be run against the CI-built AppImage and Windows installer before public distribution.
