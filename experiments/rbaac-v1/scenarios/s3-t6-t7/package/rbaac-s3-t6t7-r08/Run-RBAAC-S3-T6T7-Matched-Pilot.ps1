# Frozen matched S3 experiment: delayed T6-T7 traffic activation.
[CmdletBinding()]
param(
    [string]$RepoRoot = (Join-Path $env:USERPROFILE 'Documents\slo-aware-kubernetes-recovery'),
    [string]$Endpoint = 'http://127.0.0.1:18001/api/v1/namespaces/net470-v3/services/http:ingestion:8000/proxy',
    [ValidateSet('C2','RBAAC')][string]$Arm = 'RBAAC',
    [ValidateRange(10,60)][double]$T6T7BudgetSeconds = 20,
    [ValidateRange(30,120)][double]$BaselineReleaseSeconds = 60,
    [switch]$DryRun
)
$ErrorActionPreference='Stop'
$repo=[IO.Path]::GetFullPath($RepoRoot)
$rbaac=Join-Path $repo 'controllers-and-runners\rbaac-v1'
$python=Join-Path $rbaac '.venv\Scripts\python.exe'
$client=Join-Path $rbaac 'recovered-client\guide8\g8_streaming_workload_client_v2.py'
$g7=Join-Path $rbaac 'recovered-client\guide7\Invoke-G7-ServiceProxyWorkloadClient-v1.py'
$stageRecorder=Join-Path $rbaac 'r6_shadow_mode\Record-RBAAC-Stage-Event.ps1'
$stageWatcher=Join-Path $PSScriptRoot 'online_t2t8_watcher.py'
$stageAudit=Join-Path $PSScriptRoot 'audit_stage_capture.py'
$outcomeReconciler=Join-Path $PSScriptRoot 'reconcile_episode_outcome_aware.py'
if (-not (Test-Path -LiteralPath $python)) { throw 'VENV_PYTHON_MISSING' }
if (-not (Test-Path -LiteralPath $client)) { throw 'GUIDE8_MISSING' }
if (-not (Test-Path -LiteralPath $g7)) { throw 'GUIDE7_MISSING' }
if (-not (Test-Path -LiteralPath $stageRecorder)) { throw 'R6_STAGE_RECORDER_MISSING' }
if (-not (Test-Path -LiteralPath $stageWatcher)) { throw 'ONLINE_T2T8_WATCHER_MISSING' }
if (-not (Test-Path -LiteralPath $stageAudit)) { throw 'ONLINE_T0T8_AUDIT_MISSING' }
if (-not (Test-Path -LiteralPath $outcomeReconciler)) { throw 'OUTCOME_AWARE_RECONCILER_MISSING' }
$h7='750F1935B1D60821ED5E42A976A6152CD40AFA31423EF1A1D1FDE795167B08D7'
$h8='BFD520CD0B9EF83D97AA9FDB72FFBF45CA6B688FAD53AF2BDC8DFF0BD888CB15'
if ((Get-FileHash -LiteralPath $g7 -Algorithm SHA256).Hash -ne $h7) { throw 'GUIDE7_HASH_MISMATCH' }
if ((Get-FileHash -LiteralPath $client -Algorithm SHA256).Hash -ne $h8) { throw 'GUIDE8_HASH_MISMATCH' }
if ((kubectl config current-context).Trim() -ne 'net470-v3') { throw 'INCORRECT_KUBERNETES_CONTEXT' }
$patchHelp=(kubectl patch --help | Out-String)
if ($LASTEXITCODE -ne 0 -or $patchHelp -notmatch '--patch-file') {throw 'KUBECTL_PATCH_FILE_NOT_SUPPORTED'}
$health=Invoke-RestMethod -Uri "$Endpoint/health/ready" -TimeoutSec 15
if ($health.status -ne 'ready') { throw 'INGESTION_NOT_READY' }
$hpa=kubectl --context net470-v3 -n net470-v3 get hpa processing-hpa -o json | ConvertFrom-Json
if ([int]$hpa.spec.minReplicas -ne 1 -or [int]$hpa.spec.maxReplicas -ne 5) {throw 'HPA_REPLICA_LIMITS_CHANGED'}
if ([int]$hpa.status.currentReplicas -ne 1) { throw 'HPA_NOT_AT_ONE_REPLICA_BASELINE' }
if ([int]$hpa.status.desiredReplicas -ne 1) { throw 'HPA_DESIRED_NOT_AT_ONE_REPLICA_BASELINE' }
$cpu=@($hpa.spec.metrics | Where-Object { $_.type -eq 'Resource' -and $_.resource.name -eq 'cpu' })
if ($cpu.Count -ne 1 -or [int]$cpu[0].resource.target.averageUtilization -ne 55) {throw 'HPA_CPU_TARGET_CHANGED'}
$deployment=kubectl --context net470-v3 -n net470-v3 get deployment processing -o json | ConvertFrom-Json
$service=kubectl --context net470-v3 -n net470-v3 get service processing -o json | ConvertFrom-Json
$deploymentSelectorProperties=@(
    $deployment.spec.selector.matchLabels.PSObject.Properties
)
if ($deploymentSelectorProperties.Count -eq 0) {throw 'PROCESSING_DEPLOYMENT_SELECTOR_MISSING'}
$processingPodSelector=(
    $deploymentSelectorProperties |
    ForEach-Object {"$($_.Name)=$($_.Value)"}
) -join ','
$gateLabelKey='rbaac.net470/traffic-active'
$annotationKey='rbaac.net470/scenario'
$originalTemplateLabels=$deployment.spec.template.metadata.labels
$originalServiceSelector=$service.spec.selector
$originalServiceSelectorJson=$originalServiceSelector | ConvertTo-Json -Depth 12 -Compress
$originalAnnotations=$deployment.spec.template.metadata.annotations
$originalScenarioAnnotationPresent=(
    $null -ne $originalAnnotations -and
    @($originalAnnotations.PSObject.Properties.Name) -contains $annotationKey
)
if ($originalScenarioAnnotationPresent) {throw 'S3_SCENARIO_ANNOTATION_ALREADY_PRESENT'}
$originalGateTemplatePresent=(
    $null -ne $originalTemplateLabels -and
    @($originalTemplateLabels.PSObject.Properties.Name) -contains $gateLabelKey
)
if ($originalGateTemplatePresent) {throw 'S3_GATE_TEMPLATE_LABEL_ALREADY_PRESENT'}
$originalGateSelectorPresent=(
    $null -ne $originalServiceSelector -and
    @($originalServiceSelector.PSObject.Properties.Name) -contains $gateLabelKey
)
if ($originalGateSelectorPresent) {throw 'S3_GATE_SERVICE_SELECTOR_ALREADY_PRESENT'}
$baselinePods=@(
    kubectl --context net470-v3 -n net470-v3 get pods -l $processingPodSelector -o json |
    ConvertFrom-Json |
    Select-Object -ExpandProperty items |
    Where-Object {$_.status.phase -eq 'Running'}
)
if ($baselinePods.Count -ne 1) {throw "S3_EXPECTED_ONE_BASELINE_PROCESSING_POD_FOUND_$($baselinePods.Count)"}
$baselinePodName=[string]$baselinePods[0].metadata.name
$env:PYTHONPATH="$rbaac;$(Join-Path $repo 'application')"
& $python -c 'from telemetry.run_recorders import WorkloadPhaseRecorder,RequestResultRecorder'
if ($LASTEXITCODE -ne 0) { throw 'PROJECT_TELEMETRY_IMPORT_FAILED' }
$phases=@(
    @{name='high-challenge'; rate=20; duration=300; sequence=2},
    @{name='low-recovery'; rate=5; duration=300; sequence=3},
    @{name='post-observation'; rate=5; duration=30; sequence=4}
)
$preflightRoot=Join-Path ([IO.Path]::GetTempPath()) ("rbaac-r08-"+[guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $preflightRoot -ErrorAction Stop | Out-Null
$savedErrorActionPreference=$ErrorActionPreference
$ErrorActionPreference='Continue'
try {
    $utf8NoBom=New-Object Text.UTF8Encoding($false)
    $preflightInjection=@{
        spec=@{template=@{
            metadata=@{
                annotations=@{$annotationKey='s3-t6t7-delay-r08'}
                labels=@{$gateLabelKey='false'}
            }
        }}
    } | ConvertTo-Json -Depth 20 -Compress
    $preflightInjectionFile=Join-Path $preflightRoot 'injection.json'
    [IO.File]::WriteAllText($preflightInjectionFile,$preflightInjection,$utf8NoBom)
    $preflightOutput=kubectl --context net470-v3 -n net470-v3 patch deployment processing `
        --type merge --patch-file $preflightInjectionFile --dry-run=server -o name 2>&1 | Out-String
    if ($LASTEXITCODE -ne 0) {throw "INJECTION_PATCH_PREFLIGHT_FAILED: $preflightOutput"}

    $preflightDeploymentRestore=@{
        spec=@{template=@{
            metadata=@{
                annotations=@{$annotationKey=$null}
                labels=@{$gateLabelKey=$null}
            }
        }}
    } | ConvertTo-Json -Depth 20 -Compress
    $preflightRestoreFile=Join-Path $preflightRoot 'restore-deployment.json'
    [IO.File]::WriteAllText($preflightRestoreFile,$preflightDeploymentRestore,$utf8NoBom)
    $preflightOutput=kubectl --context net470-v3 -n net470-v3 patch deployment processing `
        --type merge --patch-file $preflightRestoreFile --dry-run=server -o name 2>&1 | Out-String
    if ($LASTEXITCODE -ne 0) {throw "RESTORE_PATCH_PREFLIGHT_FAILED: $preflightOutput"}

    $preflightServiceGate=@{spec=@{selector=@{$gateLabelKey='true'}}} | ConvertTo-Json -Depth 12 -Compress
    $preflightServiceGateFile=Join-Path $preflightRoot 'gate-service.json'
    [IO.File]::WriteAllText($preflightServiceGateFile,$preflightServiceGate,$utf8NoBom)
    $preflightOutput=kubectl --context net470-v3 -n net470-v3 patch service processing `
        --type merge --patch-file $preflightServiceGateFile --dry-run=server -o name 2>&1 | Out-String
    if ($LASTEXITCODE -ne 0) {throw "SERVICE_GATE_PREFLIGHT_FAILED: $preflightOutput"}

    $preflightServiceRestore=@{spec=@{selector=@{$gateLabelKey=$null}}} | ConvertTo-Json -Depth 12 -Compress
    $preflightServiceRestoreFile=Join-Path $preflightRoot 'restore-service.json'
    [IO.File]::WriteAllText($preflightServiceRestoreFile,$preflightServiceRestore,$utf8NoBom)
    $preflightOutput=kubectl --context net470-v3 -n net470-v3 patch service processing `
        --type merge --patch-file $preflightServiceRestoreFile --dry-run=server -o name 2>&1 | Out-String
    if ($LASTEXITCODE -ne 0) {throw "SERVICE_RESTORE_PREFLIGHT_FAILED: $preflightOutput"}

    $preflightPodGate=@{metadata=@{labels=@{$gateLabelKey='true'}}} | ConvertTo-Json -Depth 12 -Compress
    $preflightPodGateFile=Join-Path $preflightRoot 'activate-pod.json'
    [IO.File]::WriteAllText($preflightPodGateFile,$preflightPodGate,$utf8NoBom)
    $preflightOutput=kubectl --context net470-v3 -n net470-v3 patch pod $baselinePodName `
        --type merge --patch-file $preflightPodGateFile --dry-run=server -o name 2>&1 | Out-String
    if ($LASTEXITCODE -ne 0) {throw "POD_ACTIVATION_PREFLIGHT_FAILED: $preflightOutput"}
} finally {
    $ErrorActionPreference=$savedErrorActionPreference
    Remove-Item -LiteralPath $preflightRoot -Recurse -Force -ErrorAction SilentlyContinue
}
Write-Host 'KUBERNETES_PATCH_PREFLIGHT=PASS MUTATIONS=0'
if ($DryRun) {
    Write-Host "DRY_RUN=PASS; CONTRACT=RBAAC_S3_T6T7_TRAFFIC_GATE_R08B; ARM=$Arm; PROCESSING_POD_SELECTOR=$processingPodSelector; T6_T7_BUDGET_SECONDS=$T6T7BudgetSeconds; BASELINE_RELEASE_SECONDS=$BaselineReleaseSeconds; WATCHER_MAX_SECONDS=720; CROSS_PHASE_T8=ENABLED; RBAAC_ACTION=ACTIVATE_SELECTED_READY_POD; MATCHED_TRAFFIC_GATE=ENABLED; OUTCOME_AWARE_RECONCILIATION=ENABLED; CANONICAL_T0_T8_WATCHER=ENABLED; NO_WORKLOAD_LAUNCHED; NO_EXPERIMENT_FILES_WRITTEN"
    $phases | Format-Table
    return
}
$stamp=(Get-Date).ToUniversalTime().ToString('yyyyMMddTHHmmssfffZ')
$episodeId="S3-T6T7-$Arm-MATCHED-$stamp"
$root=Join-Path $repo "data\rbaac-v1\s3-t6t7-$($Arm.ToLower())-$stamp"
if (Test-Path -LiteralPath $root) { throw 'RUN_DIRECTORY_EXISTS' }
New-Item -ItemType Directory -Path $root -ErrorAction Stop | Out-Null
$stageEvents=Join-Path $root 'canonical-stage-events.jsonl'
$rawCapture=Join-Path $PSScriptRoot 'Capture-T2T8-Raw.ps1'
if (-not (Test-Path -LiteralPath $rawCapture)) {throw 'RAW_CAPTURE_SCRIPT_MISSING'}
$rawDir=Join-Path $root 'k8s-raw'
$actionRecord=Join-Path $root 'rbaac-action-record.json'
$outcomeRecord=Join-Path $root 'workload-outcomes.json'
$watcherStatus=Join-Path $root 'online-t0t8-watcher-status.json'
$watcherStdout=Join-Path $root 'online-t0t8-watcher.stdout.txt'
$watcherStderr=Join-Path $root 'online-t0t8-watcher.stderr.txt'
$auditOutput=Join-Path $root 'online-t0t8-audit.json'
$rawJob=$null
$watcherProcess=$null
$monitors=@();$phaseOutcomes=@();$failure=$null
$scenarioInjected=$false;$serviceGateApplied=$false;$restorationComplete=$false
try {
    $scenarioPatchBody=$preflightInjection
    $scenarioPatchFile=Join-Path $root 's3-deployment-gate-patch.json'
    $utf8NoBom=New-Object Text.UTF8Encoding($false)
    [IO.File]::WriteAllText($scenarioPatchFile,$scenarioPatchBody,$utf8NoBom)
    $savedNativeErrorPreference=$ErrorActionPreference
    $ErrorActionPreference='Continue'
    try {
        $scenarioPatchOutput=kubectl --context net470-v3 -n net470-v3 patch deployment processing `
            --type merge --patch-file $scenarioPatchFile 2>&1 | Out-String
        $scenarioPatchExitCode=$LASTEXITCODE
    } finally {
        $ErrorActionPreference=$savedNativeErrorPreference
    }
    if ($scenarioPatchExitCode -ne 0) {throw "S3_TEMPLATE_GATE_INJECTION_FAILED: $scenarioPatchOutput"}
    $scenarioInjected=$true
    $rolloutOutput=kubectl --context net470-v3 -n net470-v3 rollout status deployment/processing --timeout=180s 2>&1 | Out-String
    if ($LASTEXITCODE -ne 0) {throw "S3_TEMPLATE_GATE_ROLLOUT_FAILED: $rolloutOutput"}
    $injectedDeployment=kubectl --context net470-v3 -n net470-v3 get deployment processing -o json | ConvertFrom-Json
    $injectedGateValue=$injectedDeployment.spec.template.metadata.labels.PSObject.Properties[$gateLabelKey].Value
    if ([string]$injectedGateValue -ne 'false') {throw 'S3_TEMPLATE_GATE_INJECTION_NOT_VERIFIED'}
    $currentPods=@(
        kubectl --context net470-v3 -n net470-v3 get pods -l $processingPodSelector -o json |
        ConvertFrom-Json |
        Select-Object -ExpandProperty items |
        Where-Object {
            $_.status.phase -eq 'Running' -and
            $null -eq $_.metadata.deletionTimestamp -and
            [string]$_.metadata.labels.PSObject.Properties[$gateLabelKey].Value -eq 'false'
        }
    )
    if ($currentPods.Count -ne 1) {throw "S3_EXPECTED_ONE_POST_ROLLOUT_POD_FOUND_$($currentPods.Count)"}
    $baselinePodName=[string]$currentPods[0].metadata.name
    $podGateFile=Join-Path $root 's3-baseline-pod-active-patch.json'
    [IO.File]::WriteAllText($podGateFile,$preflightPodGate,$utf8NoBom)
    $podGateOutput=kubectl --context net470-v3 -n net470-v3 patch pod $baselinePodName `
        --type merge --patch-file $podGateFile 2>&1 | Out-String
    if ($LASTEXITCODE -ne 0) {throw "S3_BASELINE_POD_ACTIVATION_FAILED: $podGateOutput"}
    $serviceGateFile=Join-Path $root 's3-service-gate-patch.json'
    [IO.File]::WriteAllText($serviceGateFile,$preflightServiceGate,$utf8NoBom)
    $serviceGateOutput=kubectl --context net470-v3 -n net470-v3 patch service processing `
        --type merge --patch-file $serviceGateFile 2>&1 | Out-String
    if ($LASTEXITCODE -ne 0) {throw "S3_SERVICE_GATE_INJECTION_FAILED: $serviceGateOutput"}
    $serviceGateApplied=$true
    $baselineDeadline=(Get-Date).AddSeconds(300)
    do {
        $baselineHpa=kubectl --context net470-v3 -n net470-v3 get hpa processing-hpa -o json | ConvertFrom-Json
        $baselineDeployment=kubectl --context net470-v3 -n net470-v3 get deployment processing -o json | ConvertFrom-Json
        $endpointSlices=kubectl --context net470-v3 -n net470-v3 get endpointslice `
            -l kubernetes.io/service-name=processing -o json | ConvertFrom-Json
        $readyProcessingEndpoints=@(
            $endpointSlices.items |
            ForEach-Object {$_.endpoints} |
            Where-Object {$_.conditions.ready -eq $true}
        ).Count
        $baselineReady=(
            [int]$baselineHpa.status.currentReplicas -eq 1 -and
            [int]$baselineHpa.status.desiredReplicas -eq 1 -and
            [int]$baselineDeployment.status.readyReplicas -eq 1 -and
            $readyProcessingEndpoints -eq 1
        )
        if (-not $baselineReady) {Start-Sleep -Seconds 2}
    } while (-not $baselineReady -and (Get-Date) -lt $baselineDeadline)
    if (-not $baselineReady) {throw 'S3_BASELINE_NOT_REESTABLISHED_AFTER_GATE_INJECTION'}
    Write-Host "S3_TRAFFIC_GATE_INJECTED=TRUE BASELINE_POD=$baselinePodName READY_ENDPOINTS=1"
    $rawJob=Start-Job -ScriptBlock {param($scriptPath,$outPath) & $scriptPath -OutputDirectory $outPath} -ArgumentList $rawCapture,$rawDir
    $ready=Join-Path $rawDir 'ready.txt'
    $waitUntil=(Get-Date).AddSeconds(30)
    while (-not (Test-Path -LiteralPath $ready) -and (Get-Date) -lt $waitUntil) {
        if ($rawJob.State -eq 'Failed') {Receive-Job $rawJob; throw 'RAW_CAPTURE_JOB_FAILED'}
        Start-Sleep -Milliseconds 250
    }
    if (-not (Test-Path -LiteralPath $ready)) {throw 'RAW_CAPTURE_NOT_READY'}
    foreach ($phase in $phases) {
        $name=$phase.name
        $phaseRoot=Join-Path $root "phases\$name"
        $logs=Join-Path $phaseRoot 'logs'
        $workload=Join-Path $phaseRoot 'workload'
        $telemetry=Join-Path $phaseRoot 'telemetry\canonical'
        $observation=Join-Path $phaseRoot 'observation'
        New-Item -ItemType Directory -Path $logs,$workload,$telemetry -Force | Out-Null
        $runId="V3-K-RBAAC-OBS-$stamp-$($phase.sequence)"
        $runDir=Join-Path $telemetry $runId
        $stream=Join-Path $runDir 'live_request_results.jsonl'
        $phaseFile=Join-Path $runDir 'workload_phase.jsonl'
        $mArgs=@('-m','rbaac_v1.live_episode_v2','--stream',$stream,'--phase-file',$phaseFile,
            '--run-id',$runId,'--phase',$name,'--rate-rps',[string]$phase.rate,
            '--duration-seconds',[string]$phase.duration,'--drain-seconds','90',
            '--output',$observation,'--context','net470-v3','--namespace','net470-v3')
        $lArgs=@($client,'--url',$Endpoint,'--run-id',$runId,'--episode-id',$episodeId,
            '--phase-id',$name,'--phase-sequence',[string]$phase.sequence,
            '--rate-rps',[string]$phase.rate,'--duration-seconds',[string]$phase.duration,
            '--concurrency','64','--work-units','50000','--timeout-seconds','30',
            '--out',(Join-Path $workload "$name.csv"),'--telemetry-root',$telemetry,
            '--dataset-class','RBAAC-V1-DEV','--source-version',"RBAAC-S3-T6T7-$Arm-R08B",
            '--workload-writer-instance-id',"rbaac-workload-$($phase.sequence)",
            '--result-writer-instance-id',"rbaac-results-$($phase.sequence)")
        Write-Host "STARTING_PHASE=$name RUN_ID=$runId"
        $monitor=Start-Process -FilePath $python -ArgumentList $mArgs -WorkingDirectory $rbaac `
            -RedirectStandardOutput (Join-Path $logs 'monitor.stdout.txt') `
            -RedirectStandardError (Join-Path $logs 'monitor.stderr.txt') -PassThru
        $monitors+=@{process=$monitor;name=$name;phaseRoot=$phaseRoot;runId=$runId;rate=$phase.rate;duration=$phase.duration}
        $load=Start-Process -FilePath $python -ArgumentList $lArgs -WorkingDirectory $rbaac `
            -RedirectStandardOutput (Join-Path $logs 'workload.stdout.txt') `
            -RedirectStandardError (Join-Path $logs 'workload.stderr.txt') -PassThru
        if ($name -eq 'high-challenge') {
            $phaseDeadline=(Get-Date).AddSeconds(15)
            $phaseRows=@()
            while ((Get-Date) -lt $phaseDeadline -and $phaseRows.Count -eq 0) {
                if (Test-Path -LiteralPath $phaseFile) {
                    try {
                        $phaseRows=@(
                            Get-Content -LiteralPath $phaseFile -ErrorAction Stop |
                            Where-Object { -not [string]::IsNullOrWhiteSpace($_) } |
                            ForEach-Object { $_ | ConvertFrom-Json } |
                            Where-Object {
                                $_.phase_id -eq 'high-challenge' -and
                                [int]$_.sequence -eq 2 -and
                                $_.run_id -eq $runId
                            }
                        )
                    } catch {
                        $phaseRows=@()
                    }
                }
                if ($phaseRows.Count -eq 0) {
                    Start-Sleep -Milliseconds 100
                }
            }
            if ($phaseRows.Count -ne 1) {
                throw "HIGH_CHALLENGE_PHASE_RECORD_NOT_UNIQUE: $($phaseRows.Count)"
            }
            $phaseRecord=$phaseRows[0]
            $phaseHash=(Get-FileHash -LiteralPath $phaseFile -Algorithm SHA256).Hash
            $nativeEventId="$($phaseRecord.run_id):phase-start:$($phaseRecord.actual_start_utc)"
            $sourceIdentity="$($phaseRecord.run_id)|$($phaseRecord.writer_instance_id)|sha256=$phaseHash"
            & $stageRecorder `
                -EventsFile $stageEvents `
                -EpisodeId $episodeId `
                -Boundary 'T0' `
                -OccurredAtUTC $phaseRecord.actual_start_utc `
                -SourceType 'WORKLOAD_RUNNER_PHASE_TRANSITION' `
                -SourceIdentity $sourceIdentity `
                -NativeEventId $nativeEventId `
                -Attest `
                -Attestation 'Canonical high-challenge workload phase record; exact actual_start_utc; source file SHA256 verified at capture.' `
                -PythonCommand $python
            if ($LASTEXITCODE -ne 0) {
                throw 'R6_T0_RECORDING_FAILED'
            }
            Write-Host "R6_T0_RECORDED=$($phaseRecord.actual_start_utc) RUN_ID=$runId"
            $sloFile=Join-Path $observation 'online-slo.jsonl'
            $metricDeadline=(Get-Date).AddSeconds(45)
            $metricRows=@()
            while ((Get-Date) -lt $metricDeadline -and $metricRows.Count -eq 0) {
                if (Test-Path -LiteralPath $sloFile) {
                    $metricRows=@(
                        Get-Content -LiteralPath $sloFile -ErrorAction SilentlyContinue |
                        ForEach-Object {
                            $rawLine=[string]$_
                            if (-not [string]::IsNullOrWhiteSpace($rawLine)) {
                                try {
                                    $parsed=$rawLine | ConvertFrom-Json
                                    if ($parsed.phase_id -eq 'high-challenge' -and
                                        $parsed.complete_asof -eq $true -and
                                        $null -ne $parsed.p95_ms) {
                                        [PSCustomObject]@{
                                            Raw=$rawLine
                                            Parsed=$parsed
                                        }
                                    }
                                } catch {
                                }
                            }
                        }
                    )
                }
                if ($metricRows.Count -eq 0) {
                    Start-Sleep -Milliseconds 100
                }
            }
            if ($metricRows.Count -eq 0) {
                throw 'R6_T1_COMPLETE_SLO_OBSERVATION_NOT_FOUND'
            }
            $metricRow=$metricRows |
                Sort-Object { [int]$_.Parsed.window_index_in_phase } |
                Select-Object -First 1
            $metric=$metricRow.Parsed
            if ([string]$metric.window_start_utc -ne
                [string]$phaseRecord.actual_start_utc) {
                throw 'R6_T1_WINDOW_START_DOES_NOT_MATCH_T0'
            }
            $sha256=[Security.Cryptography.SHA256]::Create()
            try {
                $metricHashBytes=$sha256.ComputeHash(
                    [Text.Encoding]::UTF8.GetBytes($metricRow.Raw)
                )
                $metricHash=-join(
                    $metricHashBytes |
                    ForEach-Object { $_.ToString('x2') }
                )
            } finally {
                $sha256.Dispose()
            }
            $metricNativeId="$($runId):slo-observation:$($metric.window_index_in_phase):$($metric.observed_at_utc)"
            $metricSource="$runId|$($metric.schema)|window=$($metric.window_index_in_phase)|raw-sha256=$metricHash"
            & $stageRecorder `
                -EventsFile $stageEvents `
                -EpisodeId $episodeId `
                -Boundary 'T1' `
                -OccurredAtUTC $metric.observed_at_utc `
                -SourceType 'SLO_MONITOR_METRIC_OBSERVATION' `
                -SourceIdentity $metricSource `
                -NativeEventId $metricNativeId `
                -Attest `
                -Attestation 'First complete high-challenge SLO metric observation; raw JSONL record SHA256 verified; window start matched canonical T0.' `
                -PythonCommand $python
            if ($LASTEXITCODE -ne 0) {
                throw 'R6_T1_RECORDING_FAILED'
            }
            Write-Host "R6_T1_RECORDED=$($metric.observed_at_utc) WINDOW=$($metric.window_index_in_phase) P95_MS=$($metric.p95_ms)"
            $watcherArgs=@(
                $stageWatcher,
                '--episode-root',$root,
                '--events-file',$stageEvents,
                '--episode-id',$episodeId,
                '--context','net470-v3',
                '--namespace','net470-v3',
                '--poll-seconds','1',
                '--max-seconds','720',
                '--status-output',$watcherStatus
            )
            $watcherProcess=Start-Process -FilePath $python `
                -ArgumentList $watcherArgs `
                -WorkingDirectory $PSScriptRoot `
                -RedirectStandardOutput $watcherStdout `
                -RedirectStandardError $watcherStderr `
                -PassThru
            $watcherHandle=$watcherProcess.Handle
            Write-Host "ONLINE_T2T8_WATCHER_STARTED=TRUE PID=$($watcherProcess.Id) MAX_SECONDS=720"
        }
        if ($name -eq 'high-challenge') {
            while (-not $load.HasExited -and -not (Test-Path -LiteralPath $actionRecord)) {
                $stageRows=@(
                    Get-Content -LiteralPath $stageEvents -ErrorAction SilentlyContinue |
                    ForEach-Object {try {$_ | ConvertFrom-Json} catch {$null}} |
                    Where-Object {$null -ne $_}
                )
                $t6Row=$stageRows | Where-Object {$_.boundary -eq 'T6'} | Select-Object -First 1
                $t7Observed=@($stageRows | Where-Object {$_.boundary -eq 'T7'}).Count -gt 0
                $confirmedBreach=$false
                if (Test-Path -LiteralPath $sloFile) {
                    $confirmedBreach=@(
                        Get-Content -LiteralPath $sloFile -ErrorAction SilentlyContinue |
                        ForEach-Object {try {$_ | ConvertFrom-Json} catch {$null}} |
                        Where-Object {
                            $null -ne $_ -and $_.phase_id -eq 'high-challenge' -and
                            $_.complete_asof -eq $true -and $_.breach_confirmed_in_phase -eq $true
                        }
                    ).Count -gt 0
                }
                $now=(Get-Date).ToUniversalTime()
                $decisionReady=$false
                $budgetDeadline=$null
                $baselineReleaseDeadline=$null
                if ($null -ne $t6Row) {
                    $t6Occurred=[DateTimeOffset]::Parse([string]$t6Row.occurred_at_utc).UtcDateTime
                    $budgetDeadline=$t6Occurred.AddSeconds($T6T7BudgetSeconds)
                    $baselineReleaseDeadline=$t6Occurred.AddSeconds($BaselineReleaseSeconds)
                    $decisionReady=(
                        $t7Observed -or
                        ($Arm -eq 'RBAAC' -and $now -ge $budgetDeadline) -or
                        ($Arm -eq 'C2' -and $now -ge $baselineReleaseDeadline)
                    )
                }
                if ($decisionReady) {
                    $hpaNow=kubectl --context net470-v3 -n net470-v3 get hpa processing-hpa -o json | ConvertFrom-Json
                    $eligibleAt=$now.ToString('o')
                    $actionAt=$null
                    $selectedPodName=$null
                    $controllerMutations=0
                    if ($t7Observed) {
                        $decision='MANIPULATION_NOT_ESTABLISHED_T7_WITHIN_BUDGET'
                        $actionType='NO_MUTATION'
                    } else {
                        $selectedUid=([string]$t6Row.native_event_id -split ':')[1]
                        $selectedPod=kubectl --context net470-v3 -n net470-v3 get pods -o json |
                            ConvertFrom-Json |
                            Select-Object -ExpandProperty items |
                            Where-Object {$_.metadata.uid -eq $selectedUid} |
                            Select-Object -First 1
                        if ($null -eq $selectedPod) {throw "S3_SELECTED_T6_POD_NOT_FOUND_UID_$selectedUid"}
                        $selectedPodName=[string]$selectedPod.metadata.name
                        $activateBody=@{metadata=@{labels=@{$gateLabelKey='true'}}} | ConvertTo-Json -Depth 12 -Compress
                        $activateFile=Join-Path $root "s3-activate-$selectedPodName.json"
                        [IO.File]::WriteAllText($activateFile,$activateBody,$utf8NoBom)
                        $activateOutput=kubectl --context net470-v3 -n net470-v3 patch pod $selectedPodName `
                            --type merge --patch-file $activateFile 2>&1 | Out-String
                        if ($LASTEXITCODE -ne 0) {throw "S3_SELECTED_POD_ACTIVATION_FAILED: $activateOutput"}
                        $actionAt=(Get-Date).ToUniversalTime().ToString('o')
                        if ($Arm -eq 'RBAAC') {
                            $decision='ACTION_EXECUTED_TARGETED_READY_POD_ACTIVATION'
                            $actionType='TARGETED_POD_SERVICE_ACTIVATION'
                            $controllerMutations=1
                        } else {
                            $decision='BASELINE_FIXED_DELAY_SCENARIO_RELEASE'
                            $actionType='EXPERIMENTAL_GATE_RELEASE_NOT_CONTROLLER_ACTION'
                        }
                    }
                    [ordered]@{
                        schema='NET470-RBAAC-S3-T6T7-ACTION-R01'
                        qualification='FROZEN_MATCHED_SCENARIO_ACTION_RECORD'
                        episode_id=$episodeId
                        scenario='S3_T6_T7_TRAFFIC_ACTIVATION_DELAY'
                        arm=$Arm
                        decision=$decision
                        t6_t7_budget_seconds=$T6T7BudgetSeconds
                        baseline_release_seconds=$BaselineReleaseSeconds
                        t6_observed=$true
                        t7_observed_before_decision=$t7Observed
                        confirmed_online_breach=$confirmedBreach
                        eligible_at_utc=$eligibleAt
                        action_at_utc=$actionAt
                        selected_processing_pod=$selectedPodName
                        pre_state=@{
                            min_replicas=[int]$hpaNow.spec.minReplicas
                            max_replicas=[int]$hpaNow.spec.maxReplicas
                            current_replicas=[int]$hpaNow.status.currentReplicas
                            desired_replicas=[int]$hpaNow.status.desiredReplicas
                        }
                        action=@{
                            type=$actionType
                            label_key=$gateLabelKey
                            label_value=$(if ($null -ne $actionAt) {'true'} else {$null})
                        }
                        restoration_required=$false
                        kubernetes_mutations_by_rbaac=$controllerMutations
                    } | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $actionRecord -Encoding UTF8
                    Write-Host "RBAAC_S3_DECISION=$decision ARM=$Arm SELECTED_POD=$selectedPodName T6_T7_BUDGET_SECONDS=$T6T7BudgetSeconds"
                }
                if (-not (Test-Path -LiteralPath $actionRecord)) {Start-Sleep -Seconds 1}
                $load.Refresh()
            }
        }
        $load.WaitForExit(); $load.Refresh()
        if ($null -ne $load.ExitCode -and [int]$load.ExitCode -notin @(0,2)) {
            $phaseError=Get-Content (Join-Path $logs 'workload.stderr.txt') -Raw -ErrorAction SilentlyContinue
            throw "WORKLOAD_EXIT_NONZERO_${name}: $($load.ExitCode); $phaseError"
        }
        $stdErr=Get-Content (Join-Path $logs 'workload.stderr.txt') -Raw
        if (-not [string]::IsNullOrWhiteSpace([string]$stdErr)) {throw "WORKLOAD_STDERR_${name}: $stdErr"}
        $source=Get-Content (Join-Path $logs 'workload.stdout.txt') -Raw
        if ([string]::IsNullOrWhiteSpace([string]$source)) { throw "WORKLOAD_STDOUT_EMPTY_$name" }
        $result=$source.Trim() | ConvertFrom-Json
        $expected=[int]($phase.rate*$phase.duration)
        $accounted=[int]$result.completed+[int]$result.failed
        if ([int]$result.scheduled -ne $expected -or $accounted -ne $expected) {
            throw "WORKLOAD_OUTCOME_COVERAGE_FAILED_${name}: $source"
        }
        $completionRate=[math]::Round(([double]$result.completed/$expected),6)
        $phaseOutcomes+=@([ordered]@{
            phase=$name; scheduled=[int]$result.scheduled
            successful=[int]$result.completed; failed=[int]$result.failed
            completion_rate=$completionRate
        })
        $phaseOutcomes | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $outcomeRecord -Encoding UTF8
        Write-Host "WORKLOAD_PHASE_RECORDED=$name SUCCESSFUL=$($result.completed) FAILED=$($result.failed) COMPLETION_RATE=$completionRate"
        # Do not wait for monitor drain here: start the next workload phase promptly.
    }
    foreach ($m in $monitors) {
        $m.process.WaitForExit();$m.process.Refresh()
        if ($null -ne $m.process.ExitCode -and [int]$m.process.ExitCode -ne 0) {
            $monitorErr=Get-Content (Join-Path $m.phaseRoot 'logs\monitor.stderr.txt') -Raw -ErrorAction SilentlyContinue
            throw "MONITOR_EXIT_NONZERO_$($m.name): $($m.process.ExitCode); $monitorErr"
        }
        $sumPath=Join-Path $m.phaseRoot 'observation\summary.json'
        if (-not (Test-Path -LiteralPath $sumPath)) {throw "MONITOR_SUMMARY_MISSING_$($m.name)"}
        $sum=Get-Content $sumPath -Raw | ConvertFrom-Json
        if ($sum.status -ne 'COMPLETE_FINAL_COVERAGE' -or $sum.request_records_first_seen -ne ($m.rate*$m.duration) -or @($sum.collector_errors).Count -ne 0) {
            throw "MONITOR_FINAL_COVERAGE_FAILED_$($m.name): $(Get-Content $sumPath -Raw)"
        }
        Write-Host "MONITOR_PHASE_PASS=$($m.name) FIRST_SEEN=$($sum.request_records_first_seen)"
    }
    if ($null -eq $watcherProcess) {throw 'ONLINE_T2T8_WATCHER_NOT_STARTED'}
    $watcherProcess.WaitForExit()
    $watcherProcess.Refresh()
    $watcherExitCode=$null
    try {$watcherExitCode=$watcherProcess.ExitCode} catch {$watcherExitCode=$null}
    if (-not (Test-Path -LiteralPath $watcherStatus)) {throw 'ONLINE_T2T8_WATCHER_STATUS_MISSING'}
    $watcherResult=Get-Content -LiteralPath $watcherStatus -Raw | ConvertFrom-Json
    if ($null -eq $watcherExitCode) {
        Write-Warning 'WATCHER_EXIT_CODE_UNAVAILABLE_STATUS_EVIDENCE_USED'
    }
    $observedBoundaries=@($watcherResult.observed_boundaries)
    $lastBoundary=$(if ($observedBoundaries.Count -gt 0) {$observedBoundaries[-1]} else {'NONE'})
    Write-Host "ONLINE_T0_T8_COMPLETE=$($watcherResult.complete) LAST_BOUNDARY=$lastBoundary MISSING=$(@($watcherResult.missing_boundaries) -join ',')"
    if (@($watcherResult.errors).Count -gt 0) {throw "ONLINE_T2T8_WATCHER_DIAGNOSTICS=$(@($watcherResult.errors) -join ' | ')"}
    if ($watcherResult.complete -ne $true -or @($watcherResult.missing_boundaries).Count -ne 0) {
        throw "ONLINE_T0_T8_INCOMPLETE: MISSING=$(@($watcherResult.missing_boundaries) -join ',')"
    }
    & $python $stageAudit --events-root $root --output $auditOutput
    if ($LASTEXITCODE -ne 0) {throw 'ONLINE_T0T8_AUDIT_FAILED'}
    if ($rawJob.State -eq 'Failed' -or @(Get-ChildItem -LiteralPath $rawDir -Directory -Filter 'sample-*').Count -lt 2) {
        Receive-Job $rawJob -ErrorAction SilentlyContinue | Out-Host
        throw 'RAW_CAPTURE_INCOMPLETE'
    }
    if (-not (Test-Path -LiteralPath $actionRecord)) {
        [ordered]@{
            schema='NET470-RBAAC-S3-T6T7-ACTION-R01'
            qualification='FROZEN_MATCHED_SCENARIO_ACTION_RECORD'
            episode_id=$episodeId
            arm=$Arm
            scenario='S3_T6_T7_TRAFFIC_ACTIVATION_DELAY'
            decision='GATE_NOT_REACHED_NO_MUTATION'
            eligible_at_utc=$null
            action_at_utc=$null
            action=@{
                type='NO_KUBERNETES_MUTATION'
                rationale='T6-T7 diagnosis gate was not reached.'
            }
            restoration_required=$false
            restoration_verified=$true
            kubernetes_mutations_by_rbaac=0
        } | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $actionRecord -Encoding UTF8
    }
    $reconcile=Join-Path $root 'episode-final-reconciliation.json'
    & $python $outcomeReconciler --root $root --output $reconcile
    if ($LASTEXITCODE -ne 0) {throw 'EPISODE_RECONCILIATION_FAILED'}
    $serviceRestoreFile=Join-Path $root 's3-restore-service-patch.json'
    $utf8NoBom=New-Object Text.UTF8Encoding($false)
    [IO.File]::WriteAllText($serviceRestoreFile,$preflightServiceRestore,$utf8NoBom)
    $serviceRestoreOutput=kubectl --context net470-v3 -n net470-v3 patch service processing `
        --type merge --patch-file $serviceRestoreFile 2>&1 | Out-String
    if ($LASTEXITCODE -ne 0) {throw "S3_SERVICE_RESTORE_FAILED: $serviceRestoreOutput"}
    $restoreFile=Join-Path $root 's3-restore-deployment-patch.json'
    [IO.File]::WriteAllText($restoreFile,$preflightDeploymentRestore,$utf8NoBom)
    $restoreOutput=kubectl --context net470-v3 -n net470-v3 patch deployment processing `
        --type merge --patch-file $restoreFile 2>&1 | Out-String
    if ($LASTEXITCODE -ne 0) {throw "S3_DEPLOYMENT_RESTORE_FAILED: $restoreOutput"}
    $restoreRollout=kubectl --context net470-v3 -n net470-v3 rollout status deployment/processing --timeout=180s 2>&1 | Out-String
    if ($LASTEXITCODE -ne 0) {throw "S3_RESTORE_ROLLOUT_FAILED: $restoreRollout"}
    $restoredDeployment=kubectl --context net470-v3 -n net470-v3 get deployment processing -o json | ConvertFrom-Json
    $restoredService=kubectl --context net470-v3 -n net470-v3 get service processing -o json | ConvertFrom-Json
    $restoredAnnotations=$restoredDeployment.spec.template.metadata.annotations
    $scenarioAnnotationStillPresent=(
        $null -ne $restoredAnnotations -and
        @($restoredAnnotations.PSObject.Properties.Name) -contains $annotationKey
    )
    $restoredTemplateLabels=$restoredDeployment.spec.template.metadata.labels
    $gateTemplateStillPresent=(
        $null -ne $restoredTemplateLabels -and
        @($restoredTemplateLabels.PSObject.Properties.Name) -contains $gateLabelKey
    )
    $restoredSelector=$restoredService.spec.selector
    $gateSelectorStillPresent=(
        $null -ne $restoredSelector -and
        @($restoredSelector.PSObject.Properties.Name) -contains $gateLabelKey
    )
    $restoredSelectorJson=$restoredSelector | ConvertTo-Json -Depth 12 -Compress
    if ($scenarioAnnotationStillPresent -or $gateTemplateStillPresent -or $gateSelectorStillPresent -or $restoredSelectorJson -ne $originalServiceSelectorJson) {
        throw 'S3_ORIGINAL_TRAFFIC_CONFIGURATION_RESTORE_NOT_VERIFIED'
    }
    $restorationComplete=$true
    $record=Get-Content -LiteralPath $actionRecord -Raw | ConvertFrom-Json
    $record | Add-Member -NotePropertyName scenario_restored_at_utc `
        -NotePropertyValue ((Get-Date).ToUniversalTime().ToString('o')) -Force
    $record | Add-Member -NotePropertyName scenario_restoration_verified `
        -NotePropertyValue $true -Force
    $record | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $actionRecord -Encoding UTF8
    Write-Host 'S3_CONFIGURATION_RESTORED=TRUE DEPLOYMENT=processing SERVICE=processing'
    Write-Host "RECOVERY_OBSERVATION=PASS RUN_DIRECTORY=$root"
} catch {
    $failure=$_.Exception.Message
    try {
        if ((Test-Path -LiteralPath $stageEvents) -and -not (Test-Path -LiteralPath $auditOutput)) {
            & $python $stageAudit --events-root $root --output $auditOutput
            if ($LASTEXITCODE -eq 0) {Write-Warning 'RECOVERED_STAGE_AUDIT_AFTER_RUN_FAILURE=TRUE'}
        }
    } catch {Write-Warning "RECOVERED_STAGE_AUDIT_FAILED=$($_.Exception.Message)"}
    try {
        $recoverReconcile=Join-Path $root 'episode-final-reconciliation.json'
        $summaryCount=@(Get-ChildItem -LiteralPath (Join-Path $root 'phases') -Recurse -File -Filter 'summary.json' -ErrorAction SilentlyContinue).Count
        if ($summaryCount -ge 3 -and -not (Test-Path -LiteralPath $recoverReconcile)) {
            & $python $outcomeReconciler --root $root --output $recoverReconcile
            if ($LASTEXITCODE -eq 0) {Write-Warning 'RECOVERED_RECONCILIATION_AFTER_RUN_FAILURE=TRUE'}
        }
    } catch {Write-Warning "RECOVERED_RECONCILIATION_FAILED=$($_.Exception.Message)"}
    Write-Error "RECOVERY_OBSERVATION_FAILED: $failure; RUN_DIRECTORY=$root" -ErrorAction Continue
    throw
} finally {
    if ($null -ne $watcherProcess -and -not $watcherProcess.HasExited) {
        Stop-Process -Id $watcherProcess.Id -Force -ErrorAction SilentlyContinue
    }
    $finalDeploymentRestored=$null
    try {
        $finalDeployment=kubectl --context net470-v3 -n net470-v3 get deployment processing -o json | ConvertFrom-Json
        $finalService=kubectl --context net470-v3 -n net470-v3 get service processing -o json | ConvertFrom-Json
        $finalAnnotations=$finalDeployment.spec.template.metadata.annotations
        $finalScenarioPresent=(
            $null -ne $finalAnnotations -and
            @($finalAnnotations.PSObject.Properties.Name) -contains $annotationKey
        )
        $finalTemplateLabels=$finalDeployment.spec.template.metadata.labels
        $finalGateTemplatePresent=(
            $null -ne $finalTemplateLabels -and
            @($finalTemplateLabels.PSObject.Properties.Name) -contains $gateLabelKey
        )
        $finalSelector=$finalService.spec.selector
        $finalGateSelectorPresent=(
            $null -ne $finalSelector -and
            @($finalSelector.PSObject.Properties.Name) -contains $gateLabelKey
        )
        $finalSelectorJson=$finalSelector | ConvertTo-Json -Depth 12 -Compress
        $finalDeploymentRestored=(
            -not $finalScenarioPresent -and
            -not $finalGateTemplatePresent -and
            -not $finalGateSelectorPresent -and
            $finalSelectorJson -eq $originalServiceSelectorJson
        )
    } catch {
        $finalDeploymentRestored=$null
    }
    if ((Test-Path -LiteralPath $root) -and -not (Test-Path -LiteralPath $actionRecord)) {
        [ordered]@{
            schema='NET470-RBAAC-S3-T6T7-ACTION-R01'
            qualification='INCOMPLETE_PILOT_DIAGNOSTIC_RECORD_NOT_EFFICACY_PROOF'
            episode_id=$episodeId
            arm=$Arm
            scenario='S3_T6_T7_TRAFFIC_ACTIVATION_DELAY'
            decision='NO_ACTION_RECORD_BEFORE_RUN_TERMINATION'
            eligible_at_utc=$null
            action_at_utc=$null
            restoration_required=$false
            restoration_verified=$finalDeploymentRestored
            kubernetes_mutations_by_rbaac=0
            run_failure=$failure
        } | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $actionRecord -Encoding UTF8
    }
    if ($scenarioInjected -and -not $restorationComplete) {
        # Safety restoration is attempted even if collection or reconciliation fails.
        $utf8NoBom=New-Object Text.UTF8Encoding($false)
        $safetyServiceFile=Join-Path $root 's3-safety-restore-service-patch.json'
        [IO.File]::WriteAllText($safetyServiceFile,$preflightServiceRestore,$utf8NoBom)
        $safetyServiceOutput=kubectl --context net470-v3 -n net470-v3 patch service processing `
            --type merge --patch-file $safetyServiceFile 2>&1 | Out-String
        $safetyServiceExit=$LASTEXITCODE
        $safetyFile=Join-Path $root 's3-safety-restore-deployment-patch.json'
        [IO.File]::WriteAllText($safetyFile,$preflightDeploymentRestore,$utf8NoBom)
        $safetyOutput=kubectl --context net470-v3 -n net470-v3 patch deployment processing `
            --type merge --patch-file $safetyFile 2>&1 | Out-String
        if ($LASTEXITCODE -eq 0 -and $safetyServiceExit -eq 0) {
            $safetyRollout=kubectl --context net470-v3 -n net470-v3 rollout status deployment/processing --timeout=180s 2>&1 | Out-String
            $safetyRolloutExit=$LASTEXITCODE
            $safetyVerify=kubectl --context net470-v3 -n net470-v3 get deployment processing -o json | ConvertFrom-Json
            $safetyService=kubectl --context net470-v3 -n net470-v3 get service processing -o json | ConvertFrom-Json
            $safetyAnnotations=$safetyVerify.spec.template.metadata.annotations
            $safetyScenarioPresent=(
                $null -ne $safetyAnnotations -and
                @($safetyAnnotations.PSObject.Properties.Name) -contains $annotationKey
            )
            $safetyLabels=$safetyVerify.spec.template.metadata.labels
            $safetyGateTemplatePresent=(
                $null -ne $safetyLabels -and
                @($safetyLabels.PSObject.Properties.Name) -contains $gateLabelKey
            )
            $safetySelector=$safetyService.spec.selector
            $safetyGateSelectorPresent=(
                $null -ne $safetySelector -and
                @($safetySelector.PSObject.Properties.Name) -contains $gateLabelKey
            )
            $safetySelectorJson=$safetySelector | ConvertTo-Json -Depth 12 -Compress
            if ($safetyRolloutExit -eq 0 -and -not $safetyScenarioPresent -and -not $safetyGateTemplatePresent -and -not $safetyGateSelectorPresent -and $safetySelectorJson -eq $originalServiceSelectorJson) {
                $restorationComplete=$true
                Write-Host 'S3_SAFETY_RESTORE_VERIFIED=TRUE DEPLOYMENT=processing SERVICE=processing'
            } else {
                Write-Error 'URGENT_MANUAL_RESTORE_REQUIRED: TRAFFIC_CONFIGURATION_NOT_RESTORED' -ErrorAction Continue
            }
        } else {
            Write-Error "URGENT_MANUAL_RESTORE_REQUIRED: $safetyOutput" -ErrorAction Continue
        }
    }
    if ($null -ne $rawJob) {
        if ($rawJob.State -eq 'Running') {Stop-Job $rawJob -ErrorAction SilentlyContinue}
        Receive-Job $rawJob -ErrorAction SilentlyContinue | Out-Host
        Remove-Job $rawJob -Force -ErrorAction SilentlyContinue
    }
    # Stop observation workers without erasing evidence.
    foreach ($m in $monitors) {
        if (-not $m.process.HasExited) {
            Stop-Process -Id $m.process.Id -ErrorAction SilentlyContinue
        }
    }
    Write-Host "EVIDENCE_DIRECTORY=$root"
}
