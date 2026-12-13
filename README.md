# LeafKit

A fast, fully offline desktop app to rotate, split, merge, and compress PDFs.
No data ever leaves your computer.

> Status: Phase 1 complete (core engine: merge, split, rotate, delete, reorder).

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
