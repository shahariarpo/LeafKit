# LeafKit

A fast, fully offline desktop app to rotate, split, merge, compress, and create
PDFs from images. No data ever leaves your computer.

![LeafKit dark theme editor](docs/screenshots/editor-dark.png#width=400)
![LeafKit light theme editor](docs/screenshots/editor-light.png#width=400)

## Features

- **Page editor** — view a lazy-rendered thumbnail grid, select pages, rotate
  left/right, delete, and drag to reorder with full undo/redo.
- **Merge** — combine multiple PDFs in order with drag-to-reorder and per-file
  page counts.
- **Split** — extract page ranges (`1-3, 5, 8-end`), split into chunks of N
  pages, or write one file per page, with live range validation.
- **Compress** — optimize PDF structure and downsample images with `Light`,
  `Balanced`, and `Strong` presets, reporting before/after sizes.
- **Images to PDF** — batch-convert JPG, PNG, WebP, BMP, and TIFF images into
  one PDF or one PDF per image, with drag-and-drop ordering, large previews,
  EXIF orientation, alpha flattening, page size, margin, and fit options.
- **Background jobs** — Merge, Split, Compress, and Images to PDF run off the
  UI thread with progress reporting, cancellation, and atomic cleanup of
  temporary files.
- **Themes & preferences** — follow the system palette, light mode, or dark
  mode; configure default output folder and compression preset; reopen recent
  files.
- **Sidebar navigation** — fixed-width left navigation panel with icons for
  switching between Edit, Merge, Split, Compress, and Images to PDF tools;
  horizontally scroll-locked to prevent sideways scrolling.

## Install

LeafKit requires Python 3.11 or newer. It runs on Linux, Windows, and macOS.

### From source

```bash
git clone https://github.com/shahariarpo/LeafKit.git
cd LeafKit
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts/activate
pip install -e .
```

Start the app with either command:

```bash
leafkit
python -m leafkit
```

You can also open a PDF directly from the command line:

```bash
leafkit document.pdf
```

### Packaged builds

Build scripts live in `packaging/` and `.github/workflows/build.yml` produces:

- **Linux:** a PyInstaller one-folder build (`dist/LeafKit/`) and an AppImage
  (`packaging/appimage/LeafKit-x86_64.AppImage`).
- **Windows:** a PyInstaller one-folder build (`dist/LeafKit/LeafKit.exe`) and
  an Inno Setup installer (`dist/LeafKit-Setup-<version>.exe`).

All packaged builds include the third-party `LICENSES` file.


## Privacy & Safety

LeafKit is offline by design:

- No account, analytics, telemetry, crash reporting, or update checks.
- No network code, and no dependencies that make network requests.
- Every PDF operation runs locally on your machine.
- Preferences (theme, default output folder, default compression preset, and
  recent files) are stored locally through Qt's `QSettings`.

The app never overwrites the source document you opened. Saves and tool outputs
are written to temporary files first and moved into place atomically, and
deleted pages only disappear from the copy you save.

By default LeafKit refuses to replace an existing output; that check is
enforced when the file is published, not only beforehand. If you enable
overwriting, multi-file operations (Split and one-PDF-per-image) back up
existing destinations first and restore them if a later write fails, while
newly created files from the failed run are removed. This covers ordinary
failures and cancellation, not crashes or power loss, so it is not
crash-proof atomicity across several files. If cleanup itself fails, the error
reports both the original failure and the cleanup failure.

## Viewing & Editing

Open a PDF via `leafkit file.pdf`, **File > Open**, **File > Open Recent**, or
drag-and-drop. Thumbnails render lazily in the background for pages near the
viewport, so large documents stay responsive. Mouse-wheel and trackpad scrolling
are animated and pixel-based, so the grid glides instead of jumping row by row.
Use the zoom slider or menu shortcuts to adjust thumbnail size.

The main window uses a **sidebar navigation** on the left and a stacked widget
on the right; the sidebar is horizontally scroll-locked, so it never shows a
horizontal scroll bar. Select a tool from the sidebar to switch its page area.

In the **Edit pages** view, select pages to rotate left/right or delete, or drag
a selection to reorder pages. Thumbnails update immediately, and nothing is
written to disk until you save. Saving asks for confirmation before replacing
an existing target, and closing with unsaved edits prompts to save, discard, or
cancel.

### Keyboard shortcuts

| Shortcut | Action |
| --- | --- |
| `Ctrl+O` | Open PDF |
| `Ctrl+S` / `Ctrl+Shift+S` | Save / Save As |
| `Ctrl+Q` | Quit |
| `Ctrl+Z` / `Ctrl+Shift+Z` | Undo / Redo |
| `Ctrl+R` / `Ctrl+Shift+R` | Rotate right / left |
| `Delete` | Delete selected pages |
| `Ctrl+A` | Select all pages |
| `Ctrl+=` / `Ctrl+-` / `Ctrl+0` | Zoom in / out / reset |
| `Ctrl+,` | Open Settings |

> Password-protected PDFs are not supported yet and show a clear error when
> opened.

## Tools

The main window features a **sidebar navigation** on the left and a stacked
page area on the right. The sidebar provides quick access to five tools; it is
horizontally scroll-locked to prevent sideways scrolling (see screenshot above).

![LeafKit dark theme sidebar](docs/screenshots/settings-dark.png#width=300)

- **Edit pages** — view a lazy-rendered thumbnail grid, select pages, rotate
  left/right, delete, and drag to reorder with full undo/redo.
- **Merge** — combine multiple PDFs in order with drag-to-reorder and per-file
  page counts.
- **Split** — extract page ranges (`1-3, 5, 8-end`), split into chunks of N
  pages, or write one file per page. Range syntax is validated as you type
  against the document's page count.
- **Compress** — apply a `Light`, `Balanced`, or `Strong` preset and report
  the before/after size and percentage saved.
- **Images to PDF** — add files or a whole folder of images, or drag image
  files/folders straight onto the list. It shows large thumbnails and sorts
  images naturally (`img2` before `img10`) until you drag to reorder; once
  reordered, that manual order is kept when more images are added.
  JPG/JPEG, PNG, WebP, BMP, and TIFF are supported. EXIF rotation is applied
  without re-encoding JPEGs (mirrored orientations are re-encoded), transparent
  images are flattened onto white, and you can choose Fit to image, A4, or
  Letter pages with portrait/landscape/auto orientation, margins, and
  fit/fill/stretch. Output is one combined PDF or one PDF per image. Corrupt
  files are skipped and listed with reasons; if every image fails, the job
  stops with a clear error.

Every tool runs in a background thread with a progress bar and a **Cancel**
button. Cancelling a split or an images-to-PDF batch removes every temporary file and
leaves no partial output; other tools only write their final output once
processing completes.
When a job finishes, **Open folder** opens the output location. Only one tool
job can run at a time.

## Settings & Recent Files

Open **Edit > Settings** (`Ctrl+,`) to configure:

- **Theme:** Follow system (uses the desktop's own palette and updates live),
  Light, or Dark.
- **Default output folder:** starting folder for save dialogs and tool outputs.
  Leave empty to save next to the input file.
- **Default compression preset:** preselected in the **Compress** tab.

Up to 10 recently opened PDFs appear under **File > Open Recent**. Missing
files are removed automatically when selected, and **Clear Recent Files**
resets the list.

## Compression

Compression removes unreferenced resources, recompresses Flate streams, writes
object streams, and downsamples eligible images (8-bit `FlateDecode` /
`DCTDecode` images without masks that meet minimum size thresholds) to JPEG:

| Preset | Max DPI | JPEG Quality |
| --- | --- | --- |
| `Light` | 300 | 90 |
| `Balanced` (default) | 200 | 82 |
| `Strong` | 120 | 65 |

If compression does not reduce the file size, LeafKit keeps the original bytes
and reports no savings (0%).

Image DPI is estimated from the page box (the usual full-page case), not from
each image's placement matrix. This is conservative: an image drawn in a small
region may be missed, but scaling never pushes either axis below the preset's
target DPI. Full placement-aware DPI is deliberately deferred: pikepdf 10.18.4
exposes image XObjects but no image-placement rectangle API, so deriving it
would require parsing each page content stream and interpreting its
transformation matrix. Until that is implemented and tested, no placement
geometry is guessed.

**Ghostscript is intentionally not bundled.** It is AGPL-licensed, which is
incompatible with shipping this app, and adds packaging complexity.

## Architecture

```text
src/leafkit/
  app.py          Entry point
  core/           UI-free PDF engine (merge, split, rotate, compress, images, render, ranges, file I/O)
  ui/             PySide6 main window, thumbnail view, tool panels, workers, settings, theme
tests/
  core/           Core engine and architecture tests
  ui/             PySide6 / pytest-qt UI tests
packaging/
  pyinstaller.spec
  appimage/       AppImage build script, AppRun, desktop file, icon
  windows/        PowerShell build script
```

`core/` must never import `PySide6`; this rule is enforced by
`tests/core/test_architecture.py`.

## Dependencies & Licenses

Pinned runtime dependencies from `pyproject.toml`:

| Package | Version | License |
| --- | --- | --- |
| PySide6 | `6.12.1` | LGPL-3.0 |
| pikepdf | `10.18.4` | MPL-2.0 |
| pypdfium2 | `5.15.2` | BSD-3-Clause / Apache-2.0 |
| Pillow | `13.0.0` | HPND (permissive) |
| img2pdf | `0.6.3` | LGPL-3.0 |

## Development

Requirements: Python 3.11+ and `git`.

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

Run the app:

```bash
python -m leafkit
```

Run lint, format checks, and tests:

```bash
ruff check .
ruff format --check .
pytest
```

In headless environments (no display server), run tests with:

```bash
QT_QPA_PLATFORM=offscreen pytest
```

CI runs lint and tests on Linux and Windows with Python 3.11 and 3.12 for every
push and pull request (`.github/workflows/test.yml`). Packaging builds remain
tag/manual-only in `.github/workflows/build.yml`.

## Performance

Measured with `python scripts/benchmark.py` on Linux 7.3.8-1-cachyos (x86_64),
AMD Ryzen 5 7600 6-Core Processor, 30 GiB RAM, Python 3.14.10, LeafKit 0.1.0:

| Operation | Result |
| --- | --- |
| Open 500-page PDF (`PagePlan.from_pdf`) | 0.00 s |
| Render first thumbnail (180 px) | 0.01 s |
| Merge 20 files (500 pages total) | 0.03 s |
| Compress 217.3 MB PDF (`Balanced`) | 2.29 s (217.3 MB → 10.2 MB, 95% saved) |

## Packaging

- **PyInstaller folder build:** `pyinstaller packaging/pyinstaller.spec --noconfirm`
  (outputs `dist/LeafKit/`, ~166 MB on Linux with unused Qt modules excluded).
- **Offline verification:** `bash packaging/verify-offline.sh` runs
  `dist/LeafKit/LeafKit --self-test` inside an isolated network namespace.
- **Linux AppImage:** `bash packaging/appimage/build.sh` after running
  PyInstaller. Build on Ubuntu 22.04 (or a matching container) for glibc
  compatibility.
- **Windows `.exe` & installer:** run `packaging/windows/build.ps1` in
  PowerShell; if Inno Setup (`iscc`) is installed, it also builds
  `dist/LeafKit-Setup-<version>.exe` from `packaging/windows/leafkit.iss`.
- **CI:** `.github/workflows/build.yml` builds Linux and Windows artifacts on
  `v*` tags or manual dispatch, runs `--self-test`, and uploads the AppImage,
  folder build, and Inno Setup installer.

## Current Limitations

- Password-protected PDFs cannot be opened yet.
- Clean-machine verification (running the final AppImage and Windows installer
  on machines with no Python installed) should be performed on target hosts
  before publishing a release.
