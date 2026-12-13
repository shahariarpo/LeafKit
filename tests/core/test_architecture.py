"""Architecture guard: the core must stay UI-free (AGENT.md section 3)."""

from __future__ import annotations

import ast
from pathlib import Path

CORE_DIR = Path(__file__).resolve().parents[2] / "src" / "leafkit" / "core"


def _imported_modules(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    modules: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules.append(node.module)
    return modules


def test_core_modules_do_not_import_pyside6() -> None:
    offenders = [
        path.name
        for path in sorted(CORE_DIR.glob("*.py"))
        if any(module.startswith("PySide6") for module in _imported_modules(path))
    ]

    assert offenders == [], f"core modules import PySide6: {offenders}"
