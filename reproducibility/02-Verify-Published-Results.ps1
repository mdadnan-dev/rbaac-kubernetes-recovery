[CmdletBinding()]
param(
    [string]$RepoRoot = (Split-Path $PSScriptRoot -Parent)
)

$ErrorActionPreference = 'Stop'
$repo = [IO.Path]::GetFullPath($RepoRoot)
$master = Join-Path $repo 'results\rbaac-balanced-72'
$area = Join-Path $repo 'results\rbaac-violation-area'

$paths = [ordered]@{
    master = Join-Path $master 'master-episode-table.csv'
    pairs = Join-Path $master 'paired-differences.csv'
    summary = Join-Path $master 'scenario-arm-summary.csv'
    decisions = Join-Path $master 'decision-correctness.csv'
    validation = Join-Path $master 'validation-report.json'
    area_episodes = Join-Path $area 'violation-area-episodes.csv'
    area_pairs = Join-Path $area 'violation-area-paired-differences.csv'
    area_summary = Join-Path $area 'violation-area-report.json'
}
foreach ($entry in $paths.GetEnumerator()) {
    if (-not (Test-Path -LiteralPath $entry.Value)) { throw "PUBLISHED_RESULT_MISSING: $($entry.Key)=$($entry.Value)" }
}

$masterRows = @(Import-Csv -LiteralPath $paths.master)
$pairs = @(Import-Csv -LiteralPath $paths.pairs)
$summary = @(Import-Csv -LiteralPath $paths.summary)
$decisions = @(Import-Csv -LiteralPath $paths.decisions)
$validation = Get-Content -LiteralPath $paths.validation -Raw | ConvertFrom-Json
$areaEpisodes = @(Import-Csv -LiteralPath $paths.area_episodes)
$areaPairs = @(Import-Csv -LiteralPath $paths.area_pairs)
$areaReport = Get-Content -LiteralPath $paths.area_summary -Raw | ConvertFrom-Json

$checks = [ordered]@{
    master_episodes_72 = $masterRows.Count -eq 72
    matched_pairs_36 = $pairs.Count -eq 36
    scenario_arm_rows_12 = $summary.Count -eq 12
    decision_rows_72 = $decisions.Count -eq 72
    violation_area_episodes_72 = $areaEpisodes.Count -eq 72
    violation_area_pairs_36 = $areaPairs.Count -eq 36
    report_episodes_72 = [int]$areaReport.episodes -eq 72
    report_matched_pairs_36 = [int]$areaReport.matched_pairs -eq 36
    report_exact_pairs_31 = [int]$areaReport.exact_matched_pairs -eq 31
}

$identityGroups = @($masterRows | Group-Object scenario, block, arm)
$checks['unique_episode_identities_72'] = ($identityGroups.Count -eq 72 -and @($identityGroups | Where-Object Count -ne 1).Count -eq 0)
$checks['six_scenarios'] = @($masterRows.scenario | Sort-Object -Unique).Count -eq 6
$checks['two_arms'] = (@($masterRows.arm | Sort-Object -Unique) -join ',') -eq 'C2,RBAAC'

$figures = @(Get-ChildItem -LiteralPath (Join-Path $master 'figures') -File -Filter '*.png' -ErrorAction SilentlyContinue)
$areaFigures = @(Get-ChildItem -LiteralPath $area -File -Filter '*.png' -ErrorAction SilentlyContinue)
$checks['master_figures_at_least_5'] = $figures.Count -ge 5
$checks['violation_area_figure_present'] = $areaFigures.Count -ge 1

$rows = foreach ($entry in $checks.GetEnumerator()) {
    [PSCustomObject]@{ check=$entry.Key; status=if ($entry.Value) {'PASS'} else {'FAIL'} }
}
$rows | Format-Table -AutoSize
$failed = @($rows | Where-Object status -eq 'FAIL')

[PSCustomObject]@{
    master_episodes = $masterRows.Count
    matched_pairs = $pairs.Count
    scenarios = @($masterRows.scenario | Sort-Object -Unique).Count
    arms = @($masterRows.arm | Sort-Object -Unique).Count
    exact_violation_area_pairs = [int]$areaReport.exact_matched_pairs
    master_figures = $figures.Count
    violation_area_figures = $areaFigures.Count
} | Format-List

Write-Host 'FILES_WRITTEN=0'
Write-Host 'KUBERNETES_MUTATIONS=0'
if ($failed.Count -gt 0) { throw 'PUBLISHED_RESULT_VERIFICATION_FAILED' }
Write-Host 'PUBLISHED_72_EPISODE_RESULTS=VERIFIED'
Write-Host 'PUBLISHED_36_MATCHED_BLOCKS=VERIFIED'
Write-Host 'SLO_VIOLATION_AREA=VERIFIED'

