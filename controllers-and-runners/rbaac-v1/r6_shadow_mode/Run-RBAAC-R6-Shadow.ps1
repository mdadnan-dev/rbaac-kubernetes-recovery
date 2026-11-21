[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$RepoRoot,

    [Parameter(Mandatory = $true)]
    [string]$EvidenceInput,

    [string]$PythonCommand = "python",

    [string]$OutputRoot
)

$ErrorActionPreference = "Stop"
$scriptRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$config = Join-Path $scriptRoot "config\r6-shadow-config.json"
$budgets = Join-Path $RepoRoot "controllers-and-runners\part2-multistage-controller\config\stage-budgets.json"

if (-not $OutputRoot) {
    $OutputRoot = Join-Path $RepoRoot "data\rbaac-v1"
}

foreach ($required in @($EvidenceInput, $config, $budgets)) {
    if (-not (Test-Path -LiteralPath $required -PathType Leaf)) {
        throw "Required file is missing: $required"
    }
}

$stamp = (Get-Date).ToUniversalTime().ToString("yyyyMMddTHHmmssfffZ")
$runDir = Join-Path $OutputRoot "r6-shadow-$stamp"
New-Item -ItemType Directory -Path $runDir | Out-Null

$copiedInput = Join-Path $runDir "live-evidence-input.json"
$decision = Join-Path $runDir "live-shadow-decision.json"
Copy-Item -LiteralPath $EvidenceInput -Destination $copiedInput

& $PythonCommand `
    (Join-Path $scriptRoot "r6_shadow_controller.py") `
    --input $copiedInput `
    --config $config `
    --budgets $budgets `
    --output $decision

if ($LASTEXITCODE -ne 0) {
    throw "R6 shadow controller failed with exit code $LASTEXITCODE"
}

$result = Get-Content -LiteralPath $decision -Raw | ConvertFrom-Json
if ($result.authorized_live -ne $false -or
    $result.live_action_authorized -ne $false -or
    $result.kubernetes_mutations -ne 0) {
    throw "R6 safety invariant failed."
}

[PSCustomObject]@{
    Recommendation = $result.recommendation
    QualifiedBreach = $result.qualified_breach
    DiagnosedStage = $result.algorithm1_diagnosis.stage
    DiagnosisQualified = $result.algorithm1_diagnosis.qualified_live_diagnosis
    TargetMinReplicas = $result.target_min_replicas
    KubernetesMutations = $result.kubernetes_mutations
    RunDirectory = $runDir
} | Format-List

Write-Host "R6_SHADOW=PASS; RECOMMENDATION=$($result.recommendation); KUBERNETES_MUTATIONS=0"
