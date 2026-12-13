# LeafKit

A fast, fully offline desktop app to rotate, split, merge, and compress PDFs.
No data ever leaves your computer.

> Status: Phase 5 complete (merge, split, and compress tools with background
> jobs and cancellation).

## Tools

The main window has four tabs: **Edit pages**, **Merge**, **Split**, and
**Compress**.

- **Merge** combines PDFs in the order shown; add files, drag to reorder,
  remove them, and see each file's page count before writing one output.
- **Split** writes page ranges (`1-3, 5, 8-end`), chunks of N pages, or one
  file per page. Range text is validated as you type, against the real page
  count.
- **Compress** applies a `Light`, `Balanced`, or `Strong` preset and reports
  the before/after size.

Every tool runs in the background with a progress bar and a working **Cancel**
button, so the window stays responsive. Cancelling a split removes every
temporary file and writes no partial output; the other tools write atomically
only once their work is complete. When a job finishes, **Open folder** takes
you straight to the result, and a running job must finish or be cancelled
before another can start.

## Compression

Three presets trade quality for size: `Light` (high quality), `Balanced`
(default), and `Strong` (smallest). Images are downsampled to the preset's DPI
and re-encoded as JPEG; images that are already small or use unsupported
encodings are left untouched. If compression would make the file bigger, the
original bytes are kept and the result reports "no savings" (0%).

**Ghostscript is intentionally not bundled.** It is AGPL-licensed, which is
incompatible with shipping this app, and adds significant packaging complexity.
It may be offered later as an optional external tool.

## Viewing

`leafkit` opens a PDF (`leafkit file.pdf`, File > Open, or drag-and-drop) and
shows a grid of page thumbnails. Thumbnails render in the background and only
for the pages near the viewport, so large documents stay responsive; the zoom
slider scales the grid. Pages can be selected with click, Ctrl+click,
Shift+click, and Ctrl+A.

## Editing

Select pages and rotate them left/right or delete them; drag a selection to
reorder pages. Thumbnails update immediately, and nothing is written to disk
until you save. Undo/redo covers every edit.

- Ctrl+R / Ctrl+Shift+R — rotate right / left
- Delete — delete selected pages
- Ctrl+Z / Ctrl+Shift+Z — undo / redo
- Ctrl+S / Ctrl+Shift+S — save / save as

Saving always writes a new file: LeafKit never overwrites the source PDF, and
asks for confirmation before replacing any existing target. Closing with
unsaved edits prompts to save, discard, or cancel.

## Dependencies and licenses

| Package | License |
| --- | --- |
| PySide6 | LGPL-3.0 |
| pikepdf | MPL-2.0 |
| pypdfium2 | BSD-3-Clause / Apache-2.0 |
| Pillow | HPND (permissive) |

None of these dependencies make network requests. A `LICENSES` file ships in
Phase 7.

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

Run lint and tests:

```bash
ruff check .
ruff format --check .
pytest
```

## Packaging

- Linux: `packaging/pyinstaller.spec` builds a `dist/LeafKit/` folder.
- Linux AppImage: `packaging/appimage/build.sh` (must run on Ubuntu 22.04 or a
  matching container, not a rolling distro — see the script header).
- Windows `.exe`: `packaging/windows/build.ps1` (or the GitHub Actions workflow
  in `.github/workflows/build.yml`).
