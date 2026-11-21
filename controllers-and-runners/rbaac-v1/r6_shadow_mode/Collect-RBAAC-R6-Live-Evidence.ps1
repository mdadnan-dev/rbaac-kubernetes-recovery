[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$RepoRoot,

    [Parameter(Mandatory = $true)]
    [string]$SloJsonl,

    [Parameter(Mandatory = $true)]
    [string]$StageEventsJsonl,

    [Parameter(Mandatory = $true)]
    [string]$StageChecksJson,

    [Parameter(Mandatory = $true)]
    [string]$ActionEvidenceJson,

    [string]$Context = "net470-v3",
    [string]$Namespace = "net470-v3",
    [string]$HpaName = "processing-hpa",
    [string]$LabelSelector = "app.kubernetes.io/name=processing",
    [int]$MaximumSloWindows = 100,
    [string]$OutputRoot
)

$ErrorActionPreference = "Stop"
if (-not $OutputRoot) {
    $OutputRoot = Join-Path $RepoRoot "data\rbaac-v1"
}

foreach ($required in @($SloJsonl, $StageEventsJsonl, $StageChecksJson, $ActionEvidenceJson)) {
    if (-not (Test-Path -LiteralPath $required -PathType Leaf)) {
        throw "Required evidence file is missing: $required"
    }
}

$currentContext = (& kubectl config current-context).Trim()
if ($LASTEXITCODE -ne 0 -or $currentContext -ne $Context) {
    throw "Expected Kubernetes context '$Context'; current context is '$currentContext'."
}

$stamp = (Get-Date).ToUniversalTime().ToString("yyyyMMddTHHmmssfffZ")
$runDir = Join-Path $OutputRoot "r6-capture-$stamp"
New-Item -ItemType Directory -Path $runDir | Out-Null

# Read-only Kubernetes observations. There are deliberately no patch, apply,
# edit, scale, delete, create or rollout commands in this collector.
$hpaRaw = & kubectl --context $Context -n $Namespace get hpa $HpaName -o json
if ($LASTEXITCODE -ne 0) { throw "Unable to read HPA $Namespace/$HpaName." }
$podsRaw = & kubectl --context $Context -n $Namespace get pods -l $LabelSelector -o json
if ($LASTEXITCODE -ne 0) { throw "Unable to read processing pods." }
$endpointsRaw = & kubectl --context $Context -n $Namespace get endpointslices -l $LabelSelector -o json
if ($LASTEXITCODE -ne 0) { throw "Unable to read processing EndpointSlices." }

$hpa = $hpaRaw | ConvertFrom-Json
$pods = $podsRaw | ConvertFrom-Json
$endpoints = $endpointsRaw | ConvertFrom-Json

$sloWindows = @(
    Get-Content -LiteralPath $SloJsonl |
        Where-Object { -not [string]::IsNullOrWhiteSpace($_) } |
        Select-Object -Last $MaximumSloWindows |
        ForEach-Object { $_ | ConvertFrom-Json }
)
$stageEvents = @(
    Get-Content -LiteralPath $StageEventsJsonl |
        Where-Object { -not [string]::IsNullOrWhiteSpace($_) } |
        ForEach-Object { $_ | ConvertFrom-Json }
)
$stageChecks = Get-Content -LiteralPath $StageChecksJson -Raw | ConvertFrom-Json
$actionEvidence = Get-Content -LiteralPath $ActionEvidenceJson -Raw | ConvertFrom-Json

$readyEndpoints = @(
    $endpoints.items |
        ForEach-Object { $_.endpoints } |
        Where-Object { $_.conditions.ready -eq $true }
).Count
$pendingPods = @(
    $pods.items |
        Where-Object { $_.status.phase -eq "Pending" }
).Count

$cpuUtilization = $null
$cpuMetric = @(
    $hpa.status.currentMetrics |
        Where-Object {
            $_.type -eq "Resource" -and
            $_.resource.name -eq "cpu"
        }
) | Select-Object -First 1
if ($null -ne $cpuMetric.resource.current.averageUtilization) {
    $cpuUtilization = [double]$cpuMetric.resource.current.averageUtilization / 100.0
}

$asof = (Get-Date).ToUniversalTime().ToString("o")
$inputObject = [ordered]@{
    schema = "RBAAC-V1-R6-SHADOW-INPUT-R01"
    asof_utc = $asof
    source_audit = [ordered]@{
        mode = "READ_ONLY_LIVE_CAPTURE"
        context = $Context
        namespace = $Namespace
        hpa_name = $HpaName
        label_selector = $LabelSelector
        captured_at_utc = $asof
        kubernetes_mutations = 0
        live_action_authorized = $false
        stage_event_source = (Resolve-Path -LiteralPath $StageEventsJsonl).Path
        slo_source = (Resolve-Path -LiteralPath $SloJsonl).Path
    }
    slo_windows = $sloWindows
    stage_events = $stageEvents
    supporting_checks = $stageChecks
    hpa = [ordered]@{
        min_replicas = $hpa.spec.minReplicas
        max_replicas = $hpa.spec.maxReplicas
        current_replicas = $hpa.status.currentReplicas
        desired_replicas = $hpa.status.desiredReplicas
        cpu_utilization = $cpuUtilization
        ready_endpoints = $readyEndpoints
        pending_pods = $pendingPods
        resource_version = $hpa.metadata.resourceVersion
        uid = $hpa.metadata.uid
        observed_at_utc = $asof
    }
    action_evidence = $actionEvidence
}

$inputPath = Join-Path $runDir "r6-live-evidence-input.json"
$snapshotPath = Join-Path $runDir "read-only-kubernetes-snapshot.json"
$inputObject | ConvertTo-Json -Depth 100 | Set-Content -LiteralPath $inputPath -Encoding utf8
[ordered]@{
    captured_at_utc = $asof
    hpa = $hpa
    pods = $pods
    endpointslices = $endpoints
    kubernetes_mutations = 0
} | ConvertTo-Json -Depth 100 | Set-Content -LiteralPath $snapshotPath -Encoding utf8

[PSCustomObject]@{
    InputFile = $inputPath
    SnapshotFile = $snapshotPath
    SloWindows = $sloWindows.Count
    StageEvents = $stageEvents.Count
    ReadyEndpoints = $readyEndpoints
    PendingPods = $pendingPods
    KubernetesMutations = 0
} | Format-List

Write-Host "R6_CAPTURE=PASS; INPUT=$inputPath; KUBERNETES_MUTATIONS=0"
