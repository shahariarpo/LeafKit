# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller build definition for LeafKit.

Usage, from the repository root:

    pyinstaller packaging/pyinstaller.spec --noconfirm

Produces a one-folder build at dist/LeafKit/ (one-folder avoids the antivirus
false positives that single-file executables attract; see AGENT.md section 5).
"""

from pathlib import Path

PROJECT_ROOT = Path(SPECPATH).resolve().parent.parent
SRC = PROJECT_ROOT / "src"

a = Analysis(
    [str(SRC / "leafkit" / "__main__.py")],
    pathex=[str(SRC)],
    binaries=[],
    datas=[
        # Stylesheet is loaded at runtime in Phase 6.
        (str(SRC / "leafkit" / "ui" / "styles.qss"), "leafkit/ui"),
    ],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="LeafKit",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="LeafKit",
)
