# LeafKit

A fast, fully offline desktop app to rotate, split, merge, and compress PDFs.
No data ever leaves your computer.

> Status: Phase 3 complete (thumbnail view with lazy background rendering).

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

`leafkit` opens a PDF (`leafkit file.pdf` or File > Open) and shows a grid of
page thumbnails. Thumbnails render in the background and only for the pages
near the viewport, so large documents stay responsive; the zoom slider scales
the grid. Pages can be selected with click, Ctrl+click, Shift+click, and
Ctrl+A — the editing actions that use that selection arrive in Phase 4.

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
