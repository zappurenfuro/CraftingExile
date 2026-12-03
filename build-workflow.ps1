param([string]$BuildName = 'CraftingExileWorkflow-1.0.38')
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
if ($BuildName -notmatch '^CraftingExileWorkflow-[0-9.]+$') { throw 'Invalid workflow build name' }
$target = Join-Path $PSScriptRoot ('dist\' + $BuildName)
if (Test-Path -LiteralPath $target) { throw 'Build exists. Refusing to overwrite its settings.' }
$pythonExe = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
& $pythonExe -m unittest discover -s tests
if ($LASTEXITCODE -ne 0) { throw 'Tests failed' }
$previousBuildPath = $env:PATH
try {
    $pythonBase = & $pythonExe -c 'import sys; print(sys.base_prefix)'
    $env:PATH = "$env:SystemRoot\system32;$env:SystemRoot;$pythonBase;$PSScriptRoot\.venv\Scripts"
    $assetsPath = Join-Path $PSScriptRoot 'assets'
    & $pythonExe -m PyInstaller --noconfirm --clean --windowed --onedir --distpath dist --workpath build\workflow-package --specpath build\workflow-spec --name $BuildName --icon (Join-Path $assetsPath 'app.ico') --add-data "$assetsPath;assets" --collect-all winrt --collect-all dxcam workflow_release.py
    if ($LASTEXITCODE -ne 0) { throw 'Workflow build failed' }
} finally { $env:PATH = $previousBuildPath }
Copy-Item -LiteralPath build\workflow-seed\userdata -Destination (Join-Path $target 'userdata') -Recurse
Copy-Item -LiteralPath build\workflow-seed\workflow-data -Destination (Join-Path $target 'workflow-data') -Recurse
Copy-Item -LiteralPath WORKFLOW.md -Destination (Join-Path $target 'README.md')
Copy-Item -LiteralPath licenses -Destination (Join-Path $target 'licenses') -Recurse
Write-Output "Built $target"
