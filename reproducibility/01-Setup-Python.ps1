[CmdletBinding()]
param(
    [string]$RepoRoot = (Split-Path $PSScriptRoot -Parent),
    [switch]$Execute
)

$ErrorActionPreference = 'Stop'
$repo = [IO.Path]::GetFullPath($RepoRoot)
$python = Get-Command python -ErrorAction SilentlyContinue
if ($null -eq $python) { throw 'PYTHON_COMMAND_NOT_FOUND' }
$runningOnWindows = $env:OS -eq 'Windows_NT'

$venvRoot = Join-Path $repo 'controllers-and-runners\rbaac-v1\.venv'
$venvPython = Join-Path $venvRoot 'Scripts\python.exe'
$runtimeLock = Join-Path $repo 'application\requirements\runtime-lock.txt'
$requirements = @(
    $runtimeLock,
    (Join-Path $repo 'analysis\requirements-analysis.txt'),
    (Join-Path $PSScriptRoot 'requirements-reproducibility.txt')
)
foreach ($file in $requirements) {
    if (-not (Test-Path -LiteralPath $file)) { throw "REQUIREMENTS_FILE_MISSING: $file" }
}

Write-Host "VENV=$venvRoot"
Write-Host "SYSTEM_PYTHON=$($python.Source)"
$requirements | ForEach-Object { Write-Host "REQUIREMENTS=$_" }

if (-not $Execute) {
    Write-Host 'PYTHON_SETUP_DRY_RUN=PASS'
    Write-Host 'FILES_WRITTEN=0'
    Write-Host 'NEXT=RERUN_WITH_EXECUTE'
    return
}

if (-not (Test-Path -LiteralPath $venvPython)) {
    & $python.Source -m venv $venvRoot
    if ($LASTEXITCODE -ne 0) { throw 'PYTHON_VENV_CREATION_FAILED' }
}

& $venvPython -m pip install --upgrade pip
if ($LASTEXITCODE -ne 0) { throw 'PIP_UPGRADE_FAILED' }

$temporaryLock = Join-Path ([IO.Path]::GetTempPath()) "net470-runtime-lock-$PID.txt"
try {
    Get-Content -LiteralPath $runtimeLock |
        Where-Object {
            -not ($runningOnWindows -and $_ -match '^uvloop==')
        } |
        Set-Content -LiteralPath $temporaryLock -Encoding UTF8

    & $venvPython -m pip install -r $temporaryLock
    if ($LASTEXITCODE -ne 0) { throw "DEPENDENCY_INSTALL_FAILED: $runtimeLock" }

    foreach ($file in $requirements | Where-Object { $_ -ne $runtimeLock }) {
        & $venvPython -m pip install -r $file
        if ($LASTEXITCODE -ne 0) { throw "DEPENDENCY_INSTALL_FAILED: $file" }
    }
} finally {
    Remove-Item -LiteralPath $temporaryLock -Force -ErrorAction SilentlyContinue
}

& $venvPython -c "import fastapi,httpx,matplotlib,numpy,pandas,prometheus_client; print('PYTHON_IMPORTS=PASS')"
if ($LASTEXITCODE -ne 0) { throw 'REQUIRED_PYTHON_IMPORT_FAILED' }

Write-Host 'PYTHON_REPRODUCIBILITY_ENVIRONMENT=PASS'
Write-Host "PYTHON=$venvPython"
Write-Host 'KUBERNETES_MUTATIONS=0'

