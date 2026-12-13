#!/usr/bin/env bash
# Verify a packaged LeafKit build with networking unavailable.
#
# Runs the app's --self-test inside a network namespace that has no interfaces
# (not just a firewall rule), so any hidden network dependency fails loudly.
# Works with bubblewrap, root, or passwordless sudo, in that order.
#
# Usage, from the repository root:
#   bash packaging/verify-offline.sh [path/to/LeafKit]
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
APP="${1:-$ROOT/dist/LeafKit/LeafKit}"
PLATFORM="${QT_QPA_PLATFORM:-offscreen}"

if [[ ! -x "$APP" ]]; then
    echo "error: $APP not found; build it with 'pyinstaller packaging/pyinstaller.spec'" >&2
    exit 1
fi

run() {
    echo "offline self-test: $APP"
    "$@" env QT_QPA_PLATFORM="$PLATFORM" "$APP" --self-test
}

if command -v bwrap >/dev/null 2>&1; then
    run bwrap --unshare-net --dev-bind / / --chdir "$ROOT"
elif [[ "$(id -u)" -eq 0 ]] && command -v unshare >/dev/null 2>&1; then
    run unshare -n
elif command -v sudo >/dev/null 2>&1 && sudo -n true 2>/dev/null; then
    run sudo -n unshare -n
else
    echo "error: need bubblewrap, root, or passwordless sudo to isolate the network" >&2
    exit 1
fi

echo "offline self-test: OK"
