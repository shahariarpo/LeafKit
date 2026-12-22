# LeafKit — Implementation Plan

A phased, checklist-driven plan for building an offline desktop PDF tool in Python. Written so it can be handed to an AI coding agent one phase at a time.

## 1. Project Brief

**Goal:** A fast, fully offline desktop app to rotate, split, merge, and compress PDFs. No data ever leaves the computer.

**Out of scope for now:** PDF to Markdown (later, via Microsoft MarkItDown), OCR, text editing inside PDFs, annotations, form filling, cloud features, Android port.

**Targets:** Windows `.exe` and Linux AppImage.

## 2. Tech Stack

| Concern | Choice | Why |
| --- | --- | --- |
| Language | Python 3.11+ | Known language, fastest to build |
| UI | PySide6 (Qt Widgets) | Native speed, thumbnail grids, drag-and-drop reorder, LGPL license |
| Merge, split, rotate, compress | pikepdf (wraps qpdf) | Fast, robust on broken files |
| Rendering thumbnails | pypdfium2 (Google PDFium) | Fastest renderer available to Python |
| Tests | pytest, pytest-qt | Core logic and UI smoke tests |
| Packaging | PyInstaller (or Nuitka), Inno Setup, appimagetool | Windows exe and Linux AppImage |
| Lint and format | ruff | One tool for both |

**Avoid:** PyMuPDF (AGPL license), plain `pypdf` (pure Python, slow on large files), PyQt6 (GPL).

## 3. Architecture Rules for the Agent

1. **Core is UI-free.** All PDF logic lives in `core/` and must not import PySide6. This keeps it testable and reusable later.
2. **UI never blocks.** Any operation that can take more than \~100 ms runs in a worker thread (`QThread` or `QThreadPool`) and reports progress through signals.
3. **Never overwrite the original.** Write to a temp file in the destination folder, then atomically rename on success.
4. **No network code.** Do not add any dependency that makes network requests (analytics, updaters, crash reporters, telemetry).
5. **Fail clearly.** Core raises typed exceptions (`EncryptedPdfError`, `CorruptPdfError`, `OutputExistsError`); the UI turns them into plain-language messages.
6. **Lazy everything.** Thumbnails render on demand for visible pages only, with a small cache.

**The UI design is temporary.** The UI design provided for this project is a reference only and is subject to change. Build the UI so screens, layout, and styling can be swapped without touching `core/` or the worker layer: keep all styling in `styles.qss`, keep UI code thin, and do not treat colors, spacing, or widget choices as fixed requirements. Phases 3 to 6 describe the behavior to deliver, not a final look.

### Suggested layout

```
leafkit/
  pyproject.toml
  src/leafkit/
    core/
      engine.py        # merge, split, rotate, compress
      compress.py      # compression presets and image downsampling
      ranges.py        # page-range parsing and validation
      render.py        # page rasterization to PNG bytes + LRU cache
      errors.py        # typed exceptions
      fileio.py        # safe atomic writes, path checks
    ui/
      main_window.py
      thumbnail_view.py
      dialogs.py
      workers.py       # background tasks
      styles.qss
    app.py             # entry point
  tests/
    core/
    ui/
    fixtures/          # small sample PDFs (normal, encrypted, corrupt, big)
  packaging/
    pyinstaller.spec
    appimage/
    windows/
```

## 4. Development Phases

Each phase ends with a **Definition of Done**. Do not start the next phase until every box is checked.

---

### Phase 0 — Project Setup and Packaging Smoke Test

**Why first:** packaging problems are cheapest to find before there is code.

- [x] Create the repo, `.gitignore`, and virtual environment
- [x] Write `pyproject.toml` with pinned dependencies (PySide6, pikepdf, pypdfium2, pytest, pytest-qt, ruff)
- [x] Create the folder layout above with empty modules
- [x] Make a window that opens and shows "Hello"
- [x] Configure ruff and a basic pytest run that passes
- [x] Build the "Hello" app with PyInstaller on Linux and confirm it runs
- [x] Package that build as an AppImage (build on Ubuntu 22.04 or a container, not on a rolling distro, to avoid glibc problems)
- [x] Build the same on Windows (VM or GitHub Actions) and confirm the `.exe` runs

**Definition of Done:** the Hello app runs as an AppImage and an exe on a machine without Python installed.

> Phase 0 note: both builds are produced by `.github/workflows/build.yml` (Ubuntu 22.04 and windows-latest). The AppImage was launched and verified locally; the Windows exe was launched in CI. The strict "no Python installed" clean-machine check is repeated in Phase 7.

---

### Phase 1 — Core Engine: Merge, Split, Rotate

No UI yet. Pure functions with tests.

- [x] `errors.py` with typed exceptions
- [x] `fileio.py` with atomic write helper (temp file, then rename) and output-collision handling
- [x] `merge(inputs: list[Path], output: Path)`
- [x] `split(input, output_dir, ranges)` supporting page ranges like `1-3, 5, 8-end`, plus "every page" and "every N pages"
- [x] `rotate(input, output, page_rotations: dict[int, int])` with 90/180/270 and per-page control
- [x] Optional: `delete_pages` and `reorder_pages`, since the UI will need them
- [x] Page range parser with validation (reject `0`, reversed ranges, out-of-bounds pages)
- [x] Test fixtures: normal PDF, multi-page PDF, password-protected PDF, corrupt PDF, PDF with mixed page sizes
- [x] Tests for every function, including failure cases
- [x] Verify the original file is byte-identical after every operation

**Definition of Done:** all core functions pass tests, including encrypted and corrupt input, and a deliberate failure mid-write leaves no partial output file.

> Safety note: multi-output operations (Split and one-PDF-per-image) back up
> pre-existing destinations before commit and restore them after a failed
> commit; newly created outputs are removed. This is exception-safe, not
> crash-proof across several files. `atomic_write()` enforces the no-clobber
> rule at publish time, so `overwrite=False` also closes the
> check-then-replace race.

---

### Phase 2 — Core Engine: Compression

- [x] Baseline compression with pikepdf: object streams, stream recompression, remove unreferenced resources
- [x] Image downsampling and recompression with presets: **Light** (high quality, small saving), **Balanced**, **Strong** (low DPI, lower JPEG quality)
- [x] Skip images that are already small, to avoid making files larger
- [x] Guard: if the result is larger than the original, keep the original and report "no savings"
- [x] Return a result object with original size, new size, and percent saved
- [x] Tests on an image-heavy PDF, a text-only PDF, and an already-compressed PDF
- [x] Note in the code and README that Ghostscript is intentionally not bundled (AGPL license and packaging complexity); revisit later as an optional external tool

**Definition of Done:** each preset produces valid PDFs that open in a third-party viewer, and size reduction is measurable on image-heavy files.

> Verified on a 96-page, 28 MB scanned report: Light 6.4%, Balanced 26.8%, Strong 70.7% smaller; every preset renders in PDFium (third-party viewer engine).

---

### Phase 3 — Rendering and the Thumbnail View

- [x] `render.py`: render a page to a `QImage` at a requested width using pypdfium2
- [x] Small LRU cache keyed by (file, page, size, rotation)
- [x] `thumbnail_view.py`: a `QListView` in icon mode with a custom model that loads thumbnails lazily for visible items only
- [x] Placeholder thumbnail while loading; rendering done in a worker thread
- [x] Multi-select (click, Ctrl+click, Shift+click, select all)
- [x] Zoom slider for thumbnail size
- [x] Animated, pixel-based wheel scrolling in the thumbnail grid
- [x] Test with a 500-page PDF: scrolling stays smooth and memory stays flat

**Definition of Done:** open a large PDF and scroll through every page with no UI freezes.

> Core stays UI-free (section 3), so `core/render.py` returns PNG bytes rather
> than a `QImage`; the view decodes them to `QPixmap` on the GUI thread.
> Verified on a 500-page fixture: only the viewport window is requested, both
> caches are bounded, and a full 500-row walk of the model takes under 1 ms.

---

### Phase 4 — Main Window and Page Operations

- [x] Main window with menu bar, toolbar, thumbnail view, and status bar
- [x] File > Open (file dialog plus drag-and-drop a PDF onto the window)
- [x] Rotate selected pages left or right (updates thumbnails immediately, applies on save)
- [x] Delete selected pages
- [x] Drag-and-drop to reorder pages
- [x] Undo and redo for rotate, delete, and reorder (use `QUndoStack`)
- [x] File > Save As (never silently overwrite; confirm if the target exists)
- [x] Unsaved-changes prompt on close
- [x] Clear error dialogs for encrypted and corrupt files (with a password prompt for encrypted files, if time allows)
- [x] Keyboard shortcuts for the common actions

Password prompts for encrypted PDFs were optional and are deferred; those files
now show a clear error explaining that they are password-protected.

**Definition of Done:** open a PDF, rotate, delete, and reorder pages, undo mistakes, and save to a new file that is correct in an external viewer.

---

### Phase 5 — Merge, Split, and Compress Screens

- [x] **Merge:** list of input files with add, remove, drag-to-reorder, and per-file page count; output file picker; progress bar
- [x] **Split:** mode choice (page ranges, every N pages, one file per page), live validation of the range text, output folder picker
- [x] **Compress:** preset selector, before and after size shown, progress bar
- [x] Run all three in background workers with progress and a Cancel button
- [x] Cancelling cleans up temp files
- [x] After success: show result with "Open folder" button
- [x] Block double-submit while a job is running

**Definition of Done:** each tool works end to end from the UI, can be cancelled, and never leaves partial files.

---

### Phase 6 — Polish and Settings

- [x] Apply a modern theme (QSS stylesheet or a theme library), with light and dark mode
- [x] App icon and window title
- [x] Settings dialog: default output folder, default compression preset, theme
- [x] Settings stored locally (`QSettings`), no network
- [x] Recent files list
- [x] Consistent empty states ("Drop a PDF here to start")
- [x] Review all error messages for plain language
- [x] README with screenshots, install instructions, and the privacy statement

**Definition of Done:** the app feels finished on both Linux and Windows.

---

### Phase 7 — Hardening and Release

- [x] Offline verification: run the packaged app with networking blocked (firewall rule or network namespace) and confirm every feature works
- [x] Audit dependencies and confirm none make network calls
- [x] Performance check: 500-page PDF open time, merge of 20 files, compress of a 200 MB file; record numbers in the README
- [x] Stress test: unusual file names (spaces, unicode), read-only folders, full disk, files deleted while open
- [x] Exclude unused Qt modules from the build to reduce size
- [ ] Final builds: Windows `.exe` (plus Inno Setup installer) and Linux AppImage
- [ ] Test both builds on clean machines with no Python installed
- [x] Check license compliance (PySide6 LGPL, pikepdf MPL, pypdfium2 BSD/Apache) and add a `LICENSES` file
- [ ] Tag a version and write release notes

**Definition of Done:** two tested, installable builds that work with the network disabled.

> Phase 7 note: `dist/LeafKit/LeafKit --self-test` passed in the offline sandbox (`bwrap --unshare-net` is blocked inside nested sandboxes, so `packaging/verify-offline.sh` should also be run on a host or CI runner). `packaging/windows/leafkit.iss`, `LICENSES` bundling, and `RELEASE_NOTES.md` are ready; creating the final AppImage (Ubuntu 22.04) and Windows installer (`.github/workflows/build.yml`), testing on clean machines with no Python installed, and creating/pushing the `v0.1.0` git tag remain.

### New Features

These ideas stay in the backlog until Phase 7 is closed out and an item is promoted
to a numbered phase with its own Definition of Done. Feature 1 is implemented on
`dev` but remains unpromoted until the Phase 7 release boxes are closed out. The
decisions below were agreed during the audit; keep them when the item is revisited.

---

#### Feature 1: Images to PDF (Batch)

**Libraries:** `img2pdf` (0.6.3 at audit time, LGPL-3.0; embeds JPEGs without
re-encoding, so it is fast and lossless) and the already-pinned `Pillow` 13.0.0
(other formats, EXIF decoding, and previews). Neither makes network calls; no new
network-dependent dependency is allowed (section 3, rule 4).

- [x] Core: `images_to_pdf(inputs: list[Path], output: Path | None, options: ImageOptions)` in `core/images.py`, returning a typed `ImageConversionResult(outputs: list[Path], failed: list[ImageFailure])`. `output` is the file for combined mode; per-image mode takes an output folder/template through `options` and returns every written path. Add `ImageInputError` / `CorruptImageError` to `core/errors.py` instead of leaking img2pdf or Pillow exceptions.
- [x] Supported inputs: JPG/JPEG, PNG, WebP, and BMP/TIFF if Pillow reads them
- [x] Respect EXIF orientation: apply 90/180/270 turns as PDF page rotation so JPEGs stay lossless; re-encode only mirrored orientations (2, 4, 5, 7) through Pillow; treat invalid orientation `0` as "no orientation" (`img2pdf.Rotation.ifvalid`)
- [x] Flatten transparent images (PNG with alpha) onto a white background, since img2pdf rejects alpha channels
- [x] Page size options: **Fit to image** (default), A4, Letter, with portrait, landscape, or auto (page orientation chosen from the image's aspect ratio)
- [x] Margin option and fit mode when a fixed page size is chosen: fit = letterbox, fill = crop overflow, stretch = distort to the page box
- [x] Output mode: one combined PDF (default), or one PDF per image named `<image stem>.pdf` in the chosen folder; collisions use the existing confirm-before-overwrite flow
- [x] Natural filename sorting (`img2` before `img10`, case-insensitive with numeric chunks) as the default order; once the user drags to reorder, keep the manual order when more files are added
- [x] Skip corrupt or unreadable images and report each path and reason in `ImageConversionResult.failed` instead of aborting the batch; fail only if every input was skipped
- [x] UI screen: add files or a whole folder, drag-and-drop reorder, remove, thumbnail preview, options panel, progress bar with Cancel
- [x] Decode previews with Pillow, convert to PNG bytes, and load them with `QPixmap.loadFromData` — the Qt JPEG/TIFF/WebP image plugins are excluded from packaged builds (see `packaging/pyinstaller.spec`); render previews lazily, one image at a time
- [x] Run in a background worker via `JobPanel` / `JobWorker`; stream into staged temp files (`outputstream` or per-image PDFs merged with pikepdf) so a 500-image batch does not exhaust memory; cancellation removes all staged files and leaves no partial output
- [x] Tests: mixed formats, a rotated EXIF photo, a mirrored EXIF photo, a PNG with transparency, a corrupt file, natural sorting (including leading zeros), fixed page sizes/margins/fit modes, per-image output and collisions, cancel cleanup, 100+ images, and a pypdfium2 render check that the PDF opens in a third-party viewer

**Integration work (done):** pinned and documented `img2pdf` in
`pyproject.toml`; extended the exact dependency set in
`tests/core/test_architecture.py`; added it to the dependency table in `README.md`
and to `LICENSES` (the LGPL-3.0 text is already included); and extended
`src/leafkit/selftest.py` so packaged builds exercise the feature, since Windows
CI skips pytest.

**Definition of Done:** a folder of mixed images becomes a correctly ordered, correctly oriented PDF that opens in an external viewer, skipped files are listed with reasons, and one bad file does not break the batch.

---

## 5. Risks and Decisions

| Risk | Decision |
| --- | --- |
| Large PDFs freeze the UI | All heavy work in worker threads; lazy thumbnails |
| Data loss from bad writes | Atomic temp-file-then-rename; never touch the original |
| Encrypted or corrupt files | Typed errors and clear messages; tested with fixtures |
| Compression makes file bigger | Guard and keep original |
| AppImage fails on older distros | Build on Ubuntu 22.04 |
| Antivirus flags single-file exe | Use folder build plus installer; code-sign later if distributing |
| License surprises | Avoid PyMuPDF and PyQt6; keep a `LICENSES` file |

## 6. Notes for the AI Agent

- Work on **one phase at a time**. At the start, restate the phase goal and checklist; at the end, report which boxes are checked and what remains.
- Write tests alongside code, not after.
- Keep modules small and typed (type hints everywhere). Run ruff and pytest before declaring a phase complete.
- Do not add features outside the current phase. If something seems missing, add it to a "Later" list instead.
- Do not add any dependency without stating why, its license, and confirming it makes no network calls.
- Ask before making any architectural change to the rules in section 3.

**Reminder:** the UI design is temporary and may be replaced at any time. If the current design and a checklist item disagree about appearance, follow the latest design; the behavior in the checklist still has to work.
