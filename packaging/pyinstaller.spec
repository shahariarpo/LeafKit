# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller build definition for LeafKit.

Usage, from the repository root:

    pyinstaller packaging/pyinstaller.spec --noconfirm

Produces a one-folder build at dist/LeafKit/ (one-folder avoids the antivirus
false positives that single-file executables attract; see AGENT.md section 5).

Only the Qt modules this app actually uses are bundled. PySide6 ships QML,
Quick, QtPdf, and a virtual keyboard, and the wheels' hooks collect them
together with their plugins, which more than doubles the download size for
functionality LeafKit never loads. The filter at the bottom of this file drops
them and then asserts that the parts we do need survived, so a future PySide6
upgrade cannot silently produce a broken bundle.
"""

import sys
from pathlib import Path

PROJECT_ROOT = Path(SPECPATH).resolve().parent
SRC = PROJECT_ROOT / "src"
ICON = PROJECT_ROOT / "packaging" / "leafkit.ico"

# PySide6's __init__ imports QtNetwork on Windows to probe OpenSSL support, so
# modulegraph picks it up even though LeafKit never uses networking. Excluding
# it keeps the network-capable code out of the shipped binary entirely.
EXCLUDED_MODULES = [
    "PySide6.QtNetwork",
    "PySide6.QtPdf",
    "PySide6.QtPdfWidgets",
    "PySide6.QtQml",
    "PySide6.QtQuick",
    "PySide6.QtQuickWidgets",
    "PySide6.QtOpenGL",
    "PySide6.QtOpenGLWidgets",
]

# Plugin directories that only serve embedded/VNC/network/OpenSSL setups.
DROPPED_PLUGIN_DIRS = {
    "egldeviceintegrations",
    "generic",
    "networkinformation",
    "tls",
}

# Alternate platform plugins (framebuffer, VNC, minimal EGL). The desktop
# builds keep xcb (X11), wayland, offscreen (headless smoke tests), and, on
# Windows, qwindows.
DROPPED_PLATFORM_PLUGINS = {
    "qeglfs",
    "qlinuxfb",
    "qminimal",
    "qminimalegl",
    "qvkkhrdisplay",
    "qvnc",
}

# LeafKit renders PDFs with pypdfium2 and draws its own UI; it never decodes
# GIF/TIFF/WebP/JPEG files or PDFs through Qt. Image previews are decoded with
# Pillow and passed to QPixmap as PNG bytes, so the PNG plugin is enough. SVG
# icons and Windows .ico files are the only other image plugins that stay.
DROPPED_IMAGE_PLUGINS = {
    "qgif",
    "qicns",
    "qjpeg",
    "qpdf",
    "qtga",
    "qtiff",
    "qwbmp",
    "qwebp",
}

DROPPED_INPUT_CONTEXTS = {"qtvirtualkeyboardplugin"}

# The GTK3 platform theme drags in the whole GTK/GDK stack (plus a second copy
# of ICU and libxml2, ~75 MB) just to read GTK's colors. LeafKit takes its
# system palette from Qt, which reads the freedesktop color-scheme portal
# setting on modern desktops, so the XDG portal theme plugin is enough.
DROPPED_THEME_PLUGINS = {"qgtk3"}

# Shared libraries pulled in by the plugins above (or by the Windows OpenSSL
# probe). Matched on the lowercased file name so the Linux and Windows layouts
# both work.
DROPPED_LIBRARY_PREFIXES = (
    "libqt6network.",
    "libqt6pdf.",
    "libqt6qml",
    "libqt6quick",
    "libqt6virtualkeyboard",
    "libqt6eglfs",
    "libqt6eglfskms",
    "qt6network",
    "qt6pdf",
    "qt6qml",
    "qt6quick",
    "qt6virtualkeyboard",
    "qt6eglfs",
    "qt6eglfskms",
)

# Software OpenGL and ANGLE fallbacks. Widgets-only apps render with the raster
# engine, so these never load; they are ~40 MB of dead weight on Windows.
DROPPED_WINDOWS_DLLS = {"opengl32sw.dll", "libegl.dll", "libglesv2.dll"}


def _plugin_category(parts: list[str]) -> str | None:
    for index, part in enumerate(parts[:-1]):
        if part == "plugins":
            return parts[index + 1]
    return None


def _keep(entry: tuple[str, str, str]) -> bool:
    """Whether a collected binary/data file belongs in the bundle."""
    dest = entry[0].replace("\\", "/")
    parts = dest.split("/")
    name = parts[-1]
    lower = name.lower()

    if any(part in DROPPED_PLUGIN_DIRS for part in parts[:-1]):
        return False

    category = _plugin_category(parts)
    stem = lower.rsplit(".", 1)[0].removeprefix("lib")
    if category == "platforms" and stem in DROPPED_PLATFORM_PLUGINS:
        return False
    if category == "imageformats" and stem in DROPPED_IMAGE_PLUGINS:
        return False
    if category == "platforminputcontexts" and stem in DROPPED_INPUT_CONTEXTS:
        return False
    if category == "platformthemes" and stem in DROPPED_THEME_PLUGINS:
        return False

    if lower.startswith(DROPPED_LIBRARY_PREFIXES):
        return False
    if lower in DROPPED_WINDOWS_DLLS or lower.startswith("d3dcompiler_"):
        return False

    # LeafKit's own interface is English-only, so Qt's translations would only
    # translate stray standard buttons into the system language.
    if "translations" in parts[:-1]:
        return False

    # QML modules and their resources are only consumed by QtQuick plugins.
    if any(part == "qml" for part in parts[:-1]):
        return False

    return True


def _prune_unreachable(entries: list[tuple[str, str, str]]) -> list[tuple[str, str, str]]:
    """Drop shared libraries that nothing in the bundle needs.

    PyInstaller resolves the dependencies of every Qt plugin while analysing
    the program, so removing a plugin later leaves its whole dependency tree
    behind -- the GTK theme plugin alone brings in ~75 MB of GTK, GDK, Pango,
    a second ICU, and libxml2. Walk the ELF dependency graph from the files
    that actually ship and keep only what is reachable. Linux only, because
    the walk uses readelf.
    """
    if not sys.platform.startswith("linux"):
        return entries

    import os
    import subprocess

    by_name = {os.path.basename(entry[0]): entry for entry in entries}

    def imports(src: str) -> list[str]:
        try:
            result = subprocess.run(
                ["readelf", "-d", src],
                capture_output=True,
                text=True,
                errors="replace",
            )
        except OSError:
            return []
        names = []
        for line in result.stdout.splitlines():
            if "(NEEDED)" in line and "[" in line:
                names.append(line.split("[", 1)[1].split("]", 1)[0])
        return names

    def is_root(dest: str) -> bool:
        parts = dest.split("/")
        if "plugins" in parts[:-1]:
            return True
        name = parts[-1]
        if not name.startswith("lib"):
            # Python extension modules and executables.
            return True
        parent = parts[-2] if len(parts) > 1 else ""
        if parent in ("", "lib"):
            # Bundled system libraries (`libcrypto.so.3`) and Qt's own library
            # directory are reached through NEEDED entries.
            return name.startswith("libpython")
        # Libraries inside a package directory that is not a `lib` folder are
        # loaded by ctypes (pypdfium2's libpdfium), so nothing declares them as
        # a dependency and they must be kept explicitly.
        return True

    cache: dict[str, list[str]] = {}

    def needed(src: str) -> list[str]:
        if src not in cache:
            cache[src] = imports(src)
        return cache[src]

    keep: set[str] = set()
    stack = [entry for entry in entries if is_root(entry[0])]
    while stack:
        entry = stack.pop()
        dest, src = entry[0], entry[1]
        if dest in keep:
            continue
        keep.add(dest)
        for dependency in needed(src):
            if dependency in by_name and by_name[dependency][0] not in keep:
                stack.append(by_name[dependency])

    return [entry for entry in entries if entry[0] in keep]


def _require(entries: list[tuple[str, str, str]], *suffixes: str) -> None:
    """Fail the build if a file the app needs at runtime was filtered out."""
    destinations = {entry[0].replace("\\", "/") for entry in entries}
    missing = [
        suffix
        for suffix in suffixes
        if not any(dest.endswith(suffix) for dest in destinations)
    ]
    if missing:
        raise SystemExit(f"pyinstaller.spec: required Qt files were excluded: {missing}")


a = Analysis(
    [str(SRC / "leafkit" / "__main__.py")],
    pathex=[str(SRC)],
    binaries=[],
    datas=[
        # Loaded at runtime by theme.py and icon.py.
        (str(SRC / "leafkit" / "ui" / "styles.qss"), "leafkit/ui"),
        (str(SRC / "leafkit" / "ui" / "assets"), "leafkit/ui/assets"),
        # Third-party license notices required for distribution.
        (str(PROJECT_ROOT / "LICENSES"), "."),
    ],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=EXCLUDED_MODULES,
    noarchive=False,
)

a.binaries = _prune_unreachable([entry for entry in a.binaries if _keep(entry)])
a.datas = [entry for entry in a.datas if _keep(entry)]

if sys.platform == "win32":
    _require(
        a.binaries,
        "plugins/iconengines/qsvgicon.dll",
        "plugins/imageformats/qsvg.dll",
        "plugins/platforms/qwindows.dll",
        "plugins/platforms/qoffscreen.dll",
    )
else:
    _require(
        a.binaries,
        "plugins/iconengines/libqsvgicon.so",
        "plugins/imageformats/libqsvg.so",
        "plugins/platforms/libqxcb.so",
        "plugins/platforms/libqwayland.so",
        "plugins/platforms/libqoffscreen.so",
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
    icon=str(ICON) if ICON.exists() else None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="LeafKit",
)
