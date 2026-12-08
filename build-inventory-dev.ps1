param([string]$BuildName = 'CraftingExileInventoryDev-0.9.0')
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$pythonExe = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if ($BuildName -notmatch '^CraftingExileInventoryDev(?:-[0-9.]+)?$') { throw 'Invalid development build name.' }
$target = Join-Path $PSScriptRoot ('dist\' + $BuildName)
if (Test-Path -LiteralPath $target) {
    throw 'The development build already exists. Archive it before building again to preserve its observations.'
}
& $pythonExe -m unittest discover -s tests -p 'test_inventory*.py'
if ($LASTEXITCODE -ne 0) { throw 'Inventory tests failed.' }
$previousBuildPath = $env:PATH
try {
    $pythonBase = & $pythonExe -c 'import sys; print(sys.base_prefix)'
    $env:PATH = "$env:SystemRoot\system32;$env:SystemRoot;$pythonBase;$PSScriptRoot\.venv\Scripts"
    $assetsPath = Join-Path $PSScriptRoot 'assets'
    & $pythonExe -m PyInstaller --noconfirm --clean --windowed --onedir --distpath dist --workpath build\inventory-dev --specpath build\inventory-spec --name $BuildName --icon (Join-Path $assetsPath 'app.ico') --add-data "$assetsPath;assets" inventory_dev.py
    if ($LASTEXITCODE -ne 0) { throw 'Inventory development build failed.' }
} finally { $env:PATH = $previousBuildPath }
if (Test-Path -LiteralPath INVENTORY-DEV.md) { Copy-Item -LiteralPath INVENTORY-DEV.md -Destination (Join-Path $target 'README.md') }
Copy-Item -LiteralPath licenses -Destination (Join-Path $target 'licenses') -Recurse
Compress-Archive -LiteralPath $target -DestinationPath (Join-Path $PSScriptRoot ('dist\' + $BuildName + '-portable.zip')) -Force
Write-Output "Built $target. The stable build was not changed."
