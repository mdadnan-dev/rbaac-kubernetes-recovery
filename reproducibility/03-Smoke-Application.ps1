[CmdletBinding()]
param(
    [string]$RepoRoot = (Split-Path $PSScriptRoot -Parent),
    [switch]$Execute,
    [string]$Confirmation = ''
)

$ErrorActionPreference = 'Stop'
$repo = [IO.Path]::GetFullPath($RepoRoot)
$scripts = @(
    (Join-Path $repo 'application\scripts\00-preflight.ps1'),
    (Join-Path $repo 'application\scripts\01-build-images.ps1'),
    (Join-Path $repo 'application\scripts\02-compose-smoke.ps1')
)
foreach ($script in $scripts) {
    if (-not (Test-Path -LiteralPath $script)) { throw "APPLICATION_SCRIPT_MISSING: $script" }
}

Write-Host 'APPLICATION_SMOKE_PLAN=preflight,build-images,compose-smoke'
$scripts | ForEach-Object { Write-Host "PLANNED_SCRIPT=$_" }

if (-not $Execute) {
    Write-Host 'APPLICATION_SMOKE_DRY_RUN=PASS'
    Write-Host 'DOCKER_MUTATIONS=0'
    Write-Host 'KUBERNETES_MUTATIONS=0'
    Write-Host 'NEXT=RERUN_WITH_EXECUTE_AND_CONFIRMATION'
    return
}
if ($Confirmation -ne 'RUN_APPLICATION_SMOKE') {
    throw 'CONFIRMATION_REQUIRED: -Confirmation RUN_APPLICATION_SMOKE'
}

Push-Location (Join-Path $repo 'application')
try {
    foreach ($script in $scripts) {
        Write-Host "APPLICATION_STEP_START=$([IO.Path]::GetFileName($script))"
        & $script
        if ($LASTEXITCODE -ne 0) { throw "APPLICATION_STEP_FAILED: $script EXIT=$LASTEXITCODE" }
    }
} finally { Pop-Location }

Write-Host 'APPLICATION_REPRODUCTION_SMOKE=PASS'
Write-Host 'KUBERNETES_MUTATIONS=0'

