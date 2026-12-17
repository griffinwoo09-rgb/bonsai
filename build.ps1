# Builds dist\Bonsai.exe (single file, no console).  Run from the project folder:
#   powershell -ExecutionPolicy Bypass -File build.ps1
# Uses the "python" on PATH unless $env:BONSAI_PYTHON points at another interpreter.
$ErrorActionPreference = "Stop"
$root = $PSScriptRoot
$py = if ($env:BONSAI_PYTHON) { $env:BONSAI_PYTHON } else { "python" }
$work = Join-Path $env:TEMP "bonsai-build"

& $py "$root\tools\make_icon.py" "$root\bonsai\data\bonsai.ico"
& $py -m PyInstaller --noconfirm --clean --onefile --windowed --name Bonsai `
    --icon "$root\bonsai\data\bonsai.ico" --version-file "$root\tools\version_info.txt" `
    --add-data "$root\bonsai\data\assets.json;bonsai/data" --add-data "$root\bonsai\data\bonsai.ico;bonsai/data" `
    --hidden-import PySide6.QtSvg --paths "$root" `
    --exclude-module tkinter --exclude-module PySide6.QtNetwork --exclude-module PySide6.QtQml `
    --exclude-module PySide6.QtQuick --exclude-module PySide6.QtTest --exclude-module pytest `
    --workpath "$work" --distpath "$root\dist" --specpath "$work" `
    "$root\bonsai_launcher.py"
Write-Host "Built $root\dist\Bonsai.exe"
