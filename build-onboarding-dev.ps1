param(
    [string]$BuildName = 'CraftingExileWorkflow-1.5.0-dev',
    [string]$PreserveProfileFrom = ''
)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
if ($BuildName -notmatch '^CraftingExileWorkflow-[0-9.]+-dev$') {
    throw 'Use a development build name such as CraftingExileWorkflow-1.3.4-dev'
}
$target = Join-Path $PSScriptRoot ('dist\' + $BuildName)
if (Test-Path -LiteralPath $target) {
    throw 'The development build already exists. Choose a new version to preserve its settings.'
}
$pythonExe = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if ($PreserveProfileFrom) {
    & $pythonExe -m craftingexile.profile_copy check --source $PreserveProfileFrom
    if ($LASTEXITCODE -ne 0) { throw 'The explicitly selected profile is not ready to copy. No package was created.' }
}
& $pythonExe -u -m unittest discover -s tests -v
if ($LASTEXITCODE -ne 0) { throw 'Tests failed. No package was created.' }
$previousBuildPath = $env:PATH
try {
    $pythonBase = & $pythonExe -c 'import sys; print(sys.base_prefix)'
    $env:PATH = "$env:SystemRoot\system32;$env:SystemRoot;$pythonBase;$PSScriptRoot\.venv\Scripts"
    $assetsPath = Join-Path $PSScriptRoot 'assets'
    & $pythonExe -m PyInstaller --noconfirm --clean --windowed --onedir --distpath dist --workpath build\onboarding-dev-package --specpath build\onboarding-dev-spec --name $BuildName --icon (Join-Path $assetsPath 'app.ico') --add-data "$assetsPath;assets" --collect-all winrt --collect-all dxcam onboarding_dev.py
    if ($LASTEXITCODE -ne 0) { throw 'Development build failed' }
} finally { $env:PATH = $previousBuildPath }
# Always test the missing-profile path before any explicitly requested copy.
if (Test-Path -LiteralPath DEV-BUILD.md) {
    Copy-Item -LiteralPath DEV-BUILD.md -Destination (Join-Path $target 'README.md')
} elseif (Test-Path -LiteralPath README.md) {
    Copy-Item -LiteralPath README.md -Destination (Join-Path $target 'README.md')
}
if (Test-Path -LiteralPath DESIGN.md) {
    Copy-Item -LiteralPath DESIGN.md -Destination (Join-Path $target 'DESIGN.md')
}
if (Test-Path -LiteralPath WORKFLOW.md) {
    Copy-Item -LiteralPath WORKFLOW.md -Destination (Join-Path $target 'WORKFLOW.md')
}
Copy-Item -LiteralPath licenses -Destination (Join-Path $target 'licenses') -Recurse
$report = Join-Path $PSScriptRoot ('build\' + $BuildName + '-selftest.json')
$exe = Join-Path $target ($BuildName + '.exe')
$testProcess = Start-Process -FilePath $exe -ArgumentList @('--self-test', ('"' + $report + '"')) -WindowStyle Hidden -Wait -PassThru
if ($testProcess.ExitCode -ne 0 -or -not (Test-Path -LiteralPath $report)) {
    throw "Packaged offline checks failed. See $report"
}
$result = Get-Content -LiteralPath $report -Raw | ConvertFrom-Json
if (-not $result.passed) { throw "Packaged offline checks failed. See $report" }
foreach ($folder in @('userdata', 'workflow-data', 'profiles', 'monitor')) {
    if (Test-Path -LiteralPath (Join-Path $target $folder)) {
        throw "Unexpected profile data in the new package: $folder"
    }
}
Write-Output "Offline check report: $report"
if ($PreserveProfileFrom) {
    $profileReport = Join-Path $PSScriptRoot ('build\' + $BuildName + '-profile-copy.json')
    & $pythonExe -m craftingexile.profile_copy copy --source $PreserveProfileFrom --destination $target --report $profileReport
    if ($LASTEXITCODE -ne 0) { throw 'Profile preservation failed. The new build is not ready for use; see the error above.' }
    Write-Output "Preserved the explicitly selected profile. Verification: $profileReport"
} else {
    Write-Output 'This is an isolated fresh profile. No saved setup or personal data was copied.'
}
Write-Output "Built $target"
Write-Output 'Existing releases and the installed Duo app were not changed. Future builds remain fresh unless -PreserveProfileFrom is explicitly supplied.'
