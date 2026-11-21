[CmdletBinding()]
param(
    [string]$RepoRoot = (Join-Path $env:USERPROFILE 'Documents\slo-aware-kubernetes-recovery'),
    [string]$Manifest = (Join-Path $PSScriptRoot 'episode_manifest.json'),
    [switch]$DryRun
)

$ErrorActionPreference = 'Stop'
$repo = [IO.Path]::GetFullPath($RepoRoot)
$python = Join-Path $repo 'controllers-and-runners\rbaac-v1\.venv\Scripts\python.exe'
$analyzer = Join-Path $PSScriptRoot 'analyze_rbaac_master.py'

foreach ($required in @($python, $analyzer, $Manifest)) {
    if (-not (Test-Path -LiteralPath $required)) {
        throw "REQUIRED_FILE_MISSING=$required"
    }
}

& $python -c 'import matplotlib'
if ($LASTEXITCODE -ne 0) {
    throw 'MATPLOTLIB_NOT_AVAILABLE_IN_RBAAC_VENV'
}

if ($DryRun) {
    & $python $analyzer `
        --repo-root $repo `
        --manifest $Manifest `
        --validate-only
    if ($LASTEXITCODE -ne 0) { throw 'MASTER_ANALYSIS_PREFLIGHT_FAILED' }
    Write-Host 'MASTER_ANALYSIS_DRY_RUN=PASS; KUBERNETES_MUTATIONS=0; FILES_WRITTEN=0'
    return
}

$stamp = (Get-Date).ToUniversalTime().ToString('yyyyMMddTHHmmssZ')
$output = Join-Path $repo "analysis\rbaac-master-$stamp"

& $python $analyzer `
    --repo-root $repo `
    --manifest $Manifest `
    --output $output

if ($LASTEXITCODE -ne 0) { throw 'MASTER_ANALYSIS_FAILED' }

Write-Host 'RBAAC_MASTER_ANALYSIS=PASS'
Write-Host "OUTPUT_DIRECTORY=$output"
Write-Host "VALIDATION_REPORT=$(Join-Path $output 'validation-report.json')"
Write-Host "MASTER_TABLE=$(Join-Path $output 'master-episode-table.csv')"
Write-Host "PAIR_TABLE=$(Join-Path $output 'paired-differences.csv')"
Write-Host "SUMMARY_TABLE=$(Join-Path $output 'scenario-arm-summary.csv')"
Write-Host "FIGURE_DIRECTORY=$(Join-Path $output 'figures')"
