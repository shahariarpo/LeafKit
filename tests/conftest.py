"""Shared pytest fixtures. Core fixtures arrive in Phase 1."""

from __future__ import annotations

import os

# UI tests need a display; fall back to Qt's offscreen platform on headless
# machines and CI so the smoke test runs everywhere.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
