# Build LeafKit for Windows (run from the repository root in PowerShell).
#
# Produces a one-folder build at dist\LeafKit\LeafKit.exe. Wrap it with Inno
# Setup in Phase 7 to make an installer.
$ErrorActionPreference = "Stop"

python -m venv .venv
. .\.venv\Scripts\Activate.ps1

pip install --upgrade pip
pip install -e ".[dev]"

ruff check .
pytest
pyinstaller packaging\pyinstaller.spec --noconfirm

Write-Host "Built: dist\LeafKit\LeafKit.exe"
