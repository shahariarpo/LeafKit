"""Architecture guard: the core must stay UI-free (AGENT.md section 3)."""

from __future__ import annotations

import ast
import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CORE_DIR = ROOT / "src" / "leafkit" / "core"
SRC_DIR = ROOT / "src" / "leafkit"

NETWORK_MODULES = {
    "asyncio",
    "ftplib",
    "http",
    "httpx",
    "imaplib",
    "nntplib",
    "poplib",
    "requests",
    "smtplib",
    "socket",
    "ssl",
    "telnetlib",
    "urllib",
    "webbrowser",
    "websockets",
    "xmlrpc",
}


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


def test_source_does_not_import_network_modules() -> None:
    offenders: dict[str, list[str]] = {}
    for path in sorted(SRC_DIR.rglob("*.py")):
        network = [
            module for module in _imported_modules(path) if module.split(".")[0] in NETWORK_MODULES
        ]
        if network:
            offenders[str(path.relative_to(ROOT))] = network

    assert offenders == {}, f"LeafKit must stay offline; network imports: {offenders}"


def test_runtime_dependencies_are_pinned_and_offline() -> None:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    dependencies = project["project"]["dependencies"]

    names = {
        re.split(r"[=<>!~ ]", dependency, maxsplit=1)[0].lower() for dependency in dependencies
    }

    assert names == {"pyside6", "pikepdf", "pypdfium2", "pillow", "img2pdf"}
    assert all("==" in dependency for dependency in dependencies), dependencies
