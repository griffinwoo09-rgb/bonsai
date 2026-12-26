# Builds dist\Bonsai.exe (portable, single file), dist\Bonsai\ (the same app as a folder, starts faster)
# and, when Inno Setup 6 is installed, dist\Bonsai-<version>-Setup.exe.  Run from the project folder:
#   powershell -ExecutionPolicy Bypass -File build.ps1
# Uses the "python" on PATH unless $env:BONSAI_PYTHON points at another interpreter.
$ErrorActionPreference = "Stop"
$root = $PSScriptRoot
$py = if ($env:BONSAI_PYTHON) { $env:BONSAI_PYTHON } else { "python" }
$work = Join-Path $env:TEMP "bonsai-build"
$version = [regex]::Match((Get-Content "$root\bonsai\__init__.py" -Raw), '__version__ = "([\d.]+)"').Groups[1].Value

& $py "$root\tools\make_icon.py" "$root\bonsai\data\bonsai.ico"
foreach ($mode in "--onefile", "--onedir") {
    & $py -m PyInstaller --noconfirm --clean $mode --windowed --name Bonsai `
        --icon "$root\bonsai\data\bonsai.ico" --version-file "$root\tools\version_info.txt" `
        --add-data "$root\bonsai\data\assets.json;bonsai/data" --add-data "$root\bonsai\data\bonsai.ico;bonsai/data" `
        --add-data "$root\LICENSE;." --add-data "$root\THIRD_PARTY_NOTICES.md;." `
        --copy-metadata numpy --copy-metadata lz4 `
        --hidden-import PySide6.QtSvg --paths "$root" `
        --exclude-module tkinter --exclude-module PySide6.QtNetwork --exclude-module PySide6.QtQml `
        --exclude-module PySide6.QtQuick --exclude-module PySide6.QtTest --exclude-module pytest `
        --workpath "$work" --distpath "$root\dist" --specpath "$work" `
        "$root\bonsai_launcher.py"
    if ($LASTEXITCODE) { throw "PyInstaller failed ($mode)" }
}
Write-Host "Built $root\dist\Bonsai.exe and $root\dist\Bonsai\"

$iscc = @("$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe", "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
          "$env:ProgramFiles\Inno Setup 6\ISCC.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
if ($iscc) {
    & $iscc /Qp "/DAppVersion=$version" "$root\installer.iss"
    if ($LASTEXITCODE) { throw "Inno Setup failed" }
    Write-Host "Built $root\dist\Bonsai-$version-Setup.exe"
} else {
    Write-Host "Inno Setup 6 was not found, so no installer was built."
}
