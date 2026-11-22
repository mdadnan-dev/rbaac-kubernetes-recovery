[CmdletBinding()]
param(
    [string]$RepoRoot = (Split-Path $PSScriptRoot -Parent),
    [ValidateRange(0,10)][int]$RetryCount = 2,
    [ValidateRange(0,1800)][int]$CooldownSeconds = 300,
    [switch]$Execute,
    [string]$Confirmation = ''
)

$ErrorActionPreference = 'Stop'
$repo = [IO.Path]::GetFullPath($RepoRoot)
$runner = Join-Path $PSScriptRoot 'tools\Run-RBAAC-36-Block-Series.ps1'
if (-not (Test-Path -LiteralPath $runner)) { throw "FULL_CAMPAIGN_RUNNER_NOT_FOUND: $runner" }

$arguments = @{
    RepoRoot = $repo
    PublicationRepo = $repo
    TargetBlocksPerScenario = 6
    RetryCount = $RetryCount
    CooldownSeconds = $CooldownSeconds
    FreshCampaign = $true
}

if (-not $Execute) {
    & $runner @arguments -DryRun -SkipPackageDryRuns
    if ($LASTEXITCODE -ne 0) { throw 'FULL_CAMPAIGN_DRY_RUN_FAILED' }
    Write-Host 'FULL_CAMPAIGN_EXECUTION_PERFORMED=FALSE'
    Write-Host 'PLANNED_MATCHED_BLOCKS=36'
    Write-Host 'PLANNED_EPISODES=72'
    Write-Host 'KUBERNETES_MUTATIONS=0'
    return
}
if ($Confirmation -ne 'RUN_36_MATCHED_BLOCKS') {
    throw 'CONFIRMATION_REQUIRED: -Confirmation RUN_36_MATCHED_BLOCKS'
}

Write-Warning 'Starting a fresh 36-block / 72-episode campaign. This can require many hours.'
& $runner @arguments
if ($LASTEXITCODE -ne 0) { throw "FULL_CAMPAIGN_FAILED: EXIT=$LASTEXITCODE" }
Write-Host 'FULL_72_EPISODE_REPLICATION=COMPLETE'

