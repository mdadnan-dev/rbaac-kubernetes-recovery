[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$RepoRoot,

    [string]$MasterAnalysisDirectory,

    [string]$Python
)

$ErrorActionPreference = 'Stop'

$RepoRoot = (Resolve-Path -LiteralPath $RepoRoot).Path

if ([string]::IsNullOrWhiteSpace($MasterAnalysisDirectory)) {
    $candidate = Get-ChildItem `
      (Join-Path $RepoRoot 'analysis') `
      -Directory `
      -Filter 'rbaac-master-*' |
      Where-Object {
          Test-Path `
            (Join-Path $_.FullName 'master-episode-table.csv')
      } |
      Sort-Object LastWriteTime -Descending |
      Select-Object -First 1

    if ($null -eq $candidate) {
        throw 'No rbaac-master-* analysis directory was found'
    }

    $MasterAnalysisDirectory = $candidate.FullName
}
else {
    $MasterAnalysisDirectory = (
        Resolve-Path -LiteralPath $MasterAnalysisDirectory
    ).Path
}

if ([string]::IsNullOrWhiteSpace($Python)) {
    $venvPython = Join-Path $RepoRoot '.venv\Scripts\python.exe'
    if (Test-Path $venvPython) {
        $Python = $venvPython
    }
    else {
        $Python = (Get-Command python).Source
    }
}

$stamp = (Get-Date).ToUniversalTime().ToString('yyyyMMddTHHmmssZ')
$output = Join-Path $RepoRoot "analysis\professor-metrics-$stamp"
$script = Join-Path $PSScriptRoot 'build_professor_metrics.py'

& $Python $script `
  --repo-root $RepoRoot `
  --master-table (
      Join-Path $MasterAnalysisDirectory 'master-episode-table.csv'
  ) `
  --paired-table (
      Join-Path $MasterAnalysisDirectory 'paired-differences.csv'
  ) `
  --decision-table (
      Join-Path $MasterAnalysisDirectory 'decision-correctness.csv'
  ) `
  --output-dir $output

if ($LASTEXITCODE -ne 0) {
    throw "Professor metrics analysis failed with exit code $LASTEXITCODE"
}

Write-Host 'PROFESSOR_METRICS_RUN=PASS'
Write-Host "OUTPUT_DIRECTORY=$output"
Write-Host (
    'SEND_BACK_FILE=' +
    (Join-Path $output 'professor-metrics-report.json')
)
Write-Host (
    'SEND_BACK_FILE=' +
    (Join-Path $output 'professor-metrics-scenario.csv')
)

