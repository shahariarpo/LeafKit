#!/usr/bin/env bash
# Build a LeafKit AppImage from an existing PyInstaller one-folder build.
#
# IMPORTANT: run this on Ubuntu 22.04 (or its container image), never on a
# rolling distro. AppImages link against the host glibc; a build from a newer
# distro will not start on older systems (AGENT.md sections 4 and 5).
#
# On a non-Ubuntu host, use a container:
#   docker run --rm -v "$PWD:/src" -w /src ubuntu:22.04 bash -c '
#     apt-get update && apt-get install -y python3-pip python3-venv file curl fuse &&
#     python3 -m venv .venv && . .venv/bin/activate &&
#     pip install -e ".[dev]" && pyinstaller packaging/pyinstaller.spec --noconfirm &&
#     curl -fsSL -o /usr/local/bin/appimagetool \
#       https://github.com/AppImage/appimagetool/releases/download/1.9.1/appimagetool-x86_64.AppImage &&
#     echo "ed4ce84f0d9caff66f50bcca6ff6f35aae54ce8135408b3fa33abfc3cb384eb0  /usr/local/bin/appimagetool" | sha256sum -c - &&
#     chmod +x /usr/local/bin/appimagetool && bash packaging/appimage/build.sh'
#
# Usage (from the repository root, after PyInstaller has run):
#   bash packaging/appimage/build.sh
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
APPDIR="$ROOT/packaging/appimage/AppDir"
DIST="$ROOT/dist/LeafKit"
TOOL="${APPIMAGETOOL:-appimagetool}"
OUTPUT="${1:-$ROOT/packaging/appimage/LeafKit-x86_64.AppImage}"

if [[ ! -x "$DIST/LeafKit" ]]; then
    echo "error: $DIST/LeafKit not found; run 'pyinstaller packaging/pyinstaller.spec --noconfirm' first" >&2
    exit 1
fi

if ! command -v "$TOOL" >/dev/null 2>&1; then
    echo "error: appimagetool not found (set APPIMAGETOOL or install it)" >&2
    exit 1
fi

rm -rf "$APPDIR"
mkdir -p "$APPDIR/usr/bin"
cp -a "$DIST/." "$APPDIR/usr/bin/"

cp "$ROOT/packaging/appimage/AppRun" "$APPDIR/AppRun"
chmod +x "$APPDIR/AppRun"
cp "$ROOT/packaging/appimage/leafkit.desktop" "$APPDIR/leafkit.desktop"
cp "$ROOT/LICENSES" "$APPDIR/LICENSES"

# Icon is added in Phase 6; the AppImage builds without it.
if [[ -f "$ROOT/packaging/appimage/leafkit.png" ]]; then
    cp "$ROOT/packaging/appimage/leafkit.png" "$APPDIR/leafkit.png"
fi

# --no-appstream avoids a network fetch for appstream metadata.
ARCH=x86_64 "$TOOL" --no-appstream "$APPDIR" "$OUTPUT"
echo "built: $OUTPUT"
