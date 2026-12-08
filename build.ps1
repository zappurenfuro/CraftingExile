param([switch]$StageOnly)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$pythonExe = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $pythonExe)) { throw 'Create .venv and install requirements.txt plus pyinstaller first.' }
& $pythonExe -m unittest discover -s tests
if ($LASTEXITCODE -ne 0) { throw 'Tests failed.' }
if (Test-Path -LiteralPath tools\create_icon.py) { & $pythonExe tools\create_icon.py }
$portableTarget = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot 'dist\CraftingExile'))
$stagingRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot 'build\portable-staging'))
$stagingTarget = Join-Path $stagingRoot 'CraftingExile'
$backupRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot ('build\portable-backups\' + [DateTime]::Now.ToString('yyyyMMdd-HHmmss-fff'))))
# Build separately, then retain the previous portable folder and its user data.
# The application must be closed before replacing a portable installation.
$portableExe = Join-Path $portableTarget 'CraftingExile.exe'
if (-not $StageOnly -and (Get-Process -Name CraftingExile -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq $portableExe })) {
    throw 'Close the portable Crafting Exile application before building an update.'
}
$previousBuildPath = $env:PATH
try {
    # Avoid bundling unrelated toolchain DLLs from the caller's PATH.
    $pythonBase = & $pythonExe -c 'import sys; print(sys.base_prefix)'
    $env:PATH = "$env:SystemRoot\system32;$env:SystemRoot;$pythonBase;$PSScriptRoot\.venv\Scripts"
    & $pythonExe -m PyInstaller --noconfirm --clean --windowed --onedir --distpath $stagingRoot --name CraftingExile --icon assets\app.ico --add-data 'assets;assets' main.py
    if ($LASTEXITCODE -ne 0) { throw 'Build failed.' }
} finally { $env:PATH = $previousBuildPath }
Copy-Item -LiteralPath README.md -Destination (Join-Path $stagingTarget 'README.md')
Copy-Item -LiteralPath licenses -Destination (Join-Path $stagingTarget 'licenses') -Recurse -Force
if ($StageOnly) {
    Write-Output "Staged update at $stagingTarget. Running installation and user data were not changed."
    exit 0
}
if (Test-Path -LiteralPath (Join-Path $portableTarget 'userdata')) {
    Copy-Item -LiteralPath (Join-Path $portableTarget 'userdata') -Destination (Join-Path $stagingTarget 'userdata') -Recurse
}
if (Get-Process -Name CraftingExile -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq $portableExe }) {
    throw 'The portable application opened during the build. Close it before installing the update.'
}
# Resolve and verify all recursive move destinations before moving directories.
$workspacePrefix = [IO.Path]::GetFullPath($PSScriptRoot).TrimEnd('\') + '\'
foreach ($checkedPath in @($portableTarget, $stagingTarget, $backupRoot)) {
    if (-not ([IO.Path]::GetFullPath($checkedPath)).StartsWith($workspacePrefix, [StringComparison]::OrdinalIgnoreCase)) {
        throw "Build path is outside the workspace: $checkedPath"
    }
}
New-Item -ItemType Directory -Path $backupRoot -Force | Out-Null
if (Test-Path -LiteralPath $portableTarget) {
    Move-Item -LiteralPath $portableTarget -Destination (Join-Path $backupRoot 'CraftingExile')
}
try {
    Move-Item -LiteralPath $stagingTarget -Destination $portableTarget
} catch {
    if ((Test-Path -LiteralPath (Join-Path $backupRoot 'CraftingExile')) -and -not (Test-Path -LiteralPath $portableTarget)) {
        Move-Item -LiteralPath (Join-Path $backupRoot 'CraftingExile') -Destination $portableTarget
    }
    throw
}
Write-Output 'Built dist\CraftingExile\CraftingExile.exe'
