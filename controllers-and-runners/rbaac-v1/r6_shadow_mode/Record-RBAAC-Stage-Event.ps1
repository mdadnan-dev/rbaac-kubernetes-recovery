[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)] [string]$EventsFile,
    [Parameter(Mandatory = $true)] [string]$EpisodeId,
    [Parameter(Mandatory = $true)]
    [ValidateSet("T0", "T1", "T2", "T3", "T4", "T5", "T6", "T7", "T8")]
    [string]$Boundary,
    [Parameter(Mandatory = $true)] [string]$OccurredAtUTC,
    [Parameter(Mandatory = $true)]
    [ValidateSet(
        "WORKLOAD_RUNNER_PHASE_TRANSITION",
        "SLO_MONITOR_METRIC_OBSERVATION",
        "KUBERNETES_HPA_SUCCESSFUL_RESCALE_EVENT",
        "KUBERNETES_POD_CREATION_TIMESTAMP",
        "KUBERNETES_POD_SCHEDULED_TRANSITION",
        "KUBERNETES_CONTAINER_STARTED_AT",
        "KUBERNETES_POD_READY_TRANSITION",
        "APPLICATION_REQUEST_TRACE_NEW_POD_ACTIVATION",
        "SLO_MONITOR_FIRST_COMPLETE_COMPLIANT_WINDOW"
    )]
    [string]$SourceType,
    [Parameter(Mandatory = $true)] [string]$SourceIdentity,
    [Parameter(Mandatory = $true)] [string]$NativeEventId,
    [switch]$Attest,
    [string]$Attestation,
    [string]$PythonCommand = "python"
)

$ErrorActionPreference = "Stop"
$scriptRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$arguments = @(
    (Join-Path $scriptRoot "record_stage_event.py"),
    "--events", $EventsFile,
    "--episode-id", $EpisodeId,
    "--boundary", $Boundary,
    "--occurred-at", $OccurredAtUTC,
    "--source-type", $SourceType,
    "--source-identity", $SourceIdentity,
    "--native-event-id", $NativeEventId
)
if ($Attest) {
    $arguments += "--attest"
    $arguments += @("--attestation", $Attestation)
}

& $PythonCommand @arguments
if ($LASTEXITCODE -ne 0) {
    throw "Stage-event recorder failed with exit code $LASTEXITCODE"
}
