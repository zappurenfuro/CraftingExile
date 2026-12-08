param([string]$BuildName = 'CraftingExileMonitor-1.1.0')
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
if ($BuildName -notmatch '^CraftingExileMonitor-[0-9.]+$') { throw 'Invalid monitor build name' }
if (Test-Path -LiteralPath (Join-Path $PSScriptRoot "dist\$BuildName")) { throw 'Monitor build exists' }
$pythonExe = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
& $pythonExe -m unittest tests.test_monitor
if ($LASTEXITCODE -ne 0) { throw 'Monitor tests failed' }
$previousBuildPath = $env:PATH
try {
    $pythonBase = & $pythonExe -c 'import sys; print(sys.base_prefix)'
    $env:PATH = "$env:SystemRoot\system32;$env:SystemRoot;$pythonBase;$PSScriptRoot\.venv\Scripts"
    $icon = Join-Path $PSScriptRoot 'assets\app.ico'
    & $pythonExe -m PyInstaller --noconfirm --clean --windowed --onedir --name $BuildName --icon $icon --add-data "$icon;assets" --workpath build\monitor-package --specpath build\monitor-spec monitor_release.py
    if ($LASTEXITCODE -ne 0) { throw 'Monitor build failed' }
} finally { $env:PATH = $previousBuildPath }
Copy-Item -LiteralPath licenses -Destination "dist\$BuildName\licenses" -Recurse
if (Test-Path -LiteralPath MONITOR.md) {
    Copy-Item -LiteralPath MONITOR.md -Destination "dist\$BuildName\README.md"
} elseif (Test-Path -LiteralPath README.md) {
    Copy-Item -LiteralPath README.md -Destination "dist\$BuildName\README.md"
}
