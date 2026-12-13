# Build LeafKit for Windows (run from the repository root in PowerShell).
#
# Produces a one-folder build at dist\LeafKit\LeafKit.exe and, if Inno Setup
# (iscc) is installed, an installer at dist\LeafKit-Setup-<version>.exe.
$ErrorActionPreference = "Stop"

python -m venv .venv
. .\.venv\Scripts\Activate.ps1

pip install --upgrade pip
pip install -e ".[dev]"

ruff check .
ruff format --check .
pytest
pyinstaller packaging\pyinstaller.spec --noconfirm
Copy-Item LICENSES dist\LeafKit\LICENSES -Force

$env:QT_QPA_PLATFORM = "offscreen"
$p = Start-Process -FilePath "dist\LeafKit\LeafKit.exe" -ArgumentList "--self-test" -Wait -PassThru -NoNewWindow
if ($p.ExitCode -ne 0) {
    throw "LeafKit.exe --self-test failed with exit code $($p.ExitCode)"
}

Write-Host "Built: dist\LeafKit\LeafKit.exe"

if (Get-Command iscc -ErrorAction SilentlyContinue) {
    iscc packaging\windows\leafkit.iss
    Write-Host "Built Inno Setup installer in dist\"
} else {
    Write-Host "Note: Inno Setup (iscc) not found; skipping installer build."
}
