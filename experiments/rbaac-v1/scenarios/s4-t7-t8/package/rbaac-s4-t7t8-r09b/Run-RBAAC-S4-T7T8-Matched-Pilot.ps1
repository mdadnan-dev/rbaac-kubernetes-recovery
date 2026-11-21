# Frozen matched S4 experiment R09B: T7-T8 application-stabilization pressure.
[CmdletBinding()]
param(
    [string]$RepoRoot = (Join-Path $env:USERPROFILE 'Documents\slo-aware-kubernetes-recovery'),
    [string]$Endpoint = 'http://127.0.0.1:18001/api/v1/namespaces/net470-v3/services/http:ingestion:8000/proxy',
    [ValidateSet('C2','RBAAC')][string]$Arm = 'RBAAC',
    [ValidateRange(6,8)][int]$TargetReplicas = 7,
    [ValidateRange(15,90)][int]$StabilizationBudgetSeconds = 30,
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
$node=kubectl --context net470-v3 get node net470-v3 -o json | ConvertFrom-Json
if ([int]$node.status.allocatable.cpu -lt 8) {throw 'INSUFFICIENT_ALLOCATABLE_CPU_FOR_CAPACITY_BURST'}
$preflightRoot=Join-Path ([IO.Path]::GetTempPath()) ("rbaac-r09-"+[guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $preflightRoot -ErrorAction Stop | Out-Null
try {
    $utf8NoBom=New-Object Text.UTF8Encoding($false)
    $preflightAction=@{spec=@{minReplicas=$TargetReplicas;maxReplicas=$TargetReplicas}} | ConvertTo-Json -Compress
    $preflightActionFile=Join-Path $preflightRoot 'action.json'
    [IO.File]::WriteAllText($preflightActionFile,$preflightAction,$utf8NoBom)
    $preflightOutput=kubectl --context net470-v3 -n net470-v3 patch hpa processing-hpa `
        --type merge --patch-file $preflightActionFile --dry-run=server -o name 2>&1 | Out-String
    if ($LASTEXITCODE -ne 0) {throw "S4_ACTION_PATCH_PREFLIGHT_FAILED: $preflightOutput"}
    $preflightRestore=@{spec=@{minReplicas=1;maxReplicas=5}} | ConvertTo-Json -Compress
    $preflightRestoreFile=Join-Path $preflightRoot 'restore.json'
    [IO.File]::WriteAllText($preflightRestoreFile,$preflightRestore,$utf8NoBom)
    $preflightOutput=kubectl --context net470-v3 -n net470-v3 patch hpa processing-hpa `
        --type merge --patch-file $preflightRestoreFile --dry-run=server -o name 2>&1 | Out-String
    if ($LASTEXITCODE -ne 0) {throw "S4_RESTORE_PATCH_PREFLIGHT_FAILED: $preflightOutput"}
} finally {
    Remove-Item -LiteralPath $preflightRoot -Recurse -Force -ErrorAction SilentlyContinue
}
Write-Host 'KUBERNETES_PATCH_PREFLIGHT=PASS MUTATIONS=0'
$env:PYTHONPATH="$rbaac;$(Join-Path $repo 'application')"
& $python -c 'from telemetry.run_recorders import WorkloadPhaseRecorder,RequestResultRecorder'
if ($LASTEXITCODE -ne 0) { throw 'PROJECT_TELEMETRY_IMPORT_FAILED' }
$phases=@(
    @{name='high-challenge'; rate=20; duration=300; sequence=2},
    @{name='low-recovery'; rate=5; duration=300; sequence=3},
    @{name='post-observation'; rate=5; duration=30; sequence=4}
)
if ($DryRun) {
    Write-Host "DRY_RUN=PASS; CONTRACT=RBAAC_S4_T7T8_QUEUE_AWARE_STABILIZATION_R09B; ARM=$Arm; SCENARIO=T7T8_PROCESSING_PRESSURE; WORK_UNITS=50000; STABILIZATION_BUDGET_SECONDS=$StabilizationBudgetSeconds; TARGET_REPLICAS=$TargetReplicas; QUEUE_PROXY=EXPECTED_SCHEDULED_MINUS_COMPLETED; BACKLOG_THRESHOLD_SECONDS_OF_OFFERED_LOAD=2; THROUGHPUT_WINDOW_SECONDS=15; PRESSURE_POLLS_REQUIRED=2; COMPLETE_SLO_BAD_GATE=ENABLED; PROVISIONAL_P95_DIAGNOSTIC_ONLY=TRUE; WATCHER_MAX_SECONDS=720; CROSS_PHASE_T8=ENABLED; ACTION=PROVISIONAL_BOUNDED_CAPACITY_BURST_NOT_APPLICATION_CONCURRENCY_CONTROL; NO_WORKLOAD_LAUNCHED; NO_EXPERIMENT_FILES_WRITTEN"
    $phases | Format-Table
    return
}
$stamp=(Get-Date).ToUniversalTime().ToString('yyyyMMddTHHmmssfffZ')
$episodeId="S4-T7T8-$Arm-MATCHED-$stamp"
$root=Join-Path $repo "data\rbaac-v1\s4-t7t8-$($Arm.ToLower())-$stamp"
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
$monitors=@();$phaseOutcomes=@();$failure=$null;$actionApplied=$false;$restorationComplete=$false
$lastQueueEvidence=$null;$lastPreState=$null;$lastConfirmedBreach=$false;$lastCompleteSloViolation=$false
try {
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
            '--dataset-class','RBAAC-V1-DEV','--source-version',"RBAAC-S4-T7T8-$Arm-R09B",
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
            # Queue-aware online guard. The live stream is completion telemetry, so
            # expected scheduled minus completed is explicitly a backlog proxy.
            # Under sustained pressure, later SLO windows can remain incomplete;
            # provisional p95 is diagnostic only. Authorization uses at least
            # one complete SLO-bad window plus consecutive post-T7 pressure polls.
            $consecutivePressurePolls=0
            while (-not $load.HasExited -and -not (Test-Path -LiteralPath $actionRecord)) {
                $allSloRows=@()
                if (Test-Path -LiteralPath $sloFile) {
                    $allSloRows=@(
                        Get-Content -LiteralPath $sloFile -ErrorAction SilentlyContinue |
                        ForEach-Object {try {$_ | ConvertFrom-Json} catch {$null}} |
                        Where-Object {
                            $null -ne $_ -and $_.phase_id -eq 'high-challenge'
                        }
                    )
                }
                $sloRows=@($allSloRows | Where-Object {$_.complete_asof -eq $true})
                $confirmedBreach=@($sloRows | Where-Object {$_.breach_confirmed_in_phase -eq $true}).Count -gt 0
                $completeSloViolation=@(
                    $sloRows | Where-Object {
                        $null -ne $_.p95_ms -and
                        [double]$_.p95_ms -gt 123.472
                    }
                ).Count -gt 0
                $stageRows=@(
                    Get-Content -LiteralPath $stageEvents -ErrorAction SilentlyContinue |
                    ForEach-Object {try {$_ | ConvertFrom-Json} catch {$null}} |
                    Where-Object {$null -ne $_}
                )
                $t7Row=$stageRows | Where-Object {$_.boundary -eq 'T7'} | Select-Object -First 1
                $t8Observed=@($stageRows | Where-Object {$_.boundary -eq 'T8'}).Count -gt 0
                $hpaNow=kubectl --context net470-v3 -n net470-v3 get hpa processing-hpa -o json | ConvertFrom-Json
                $slices=kubectl --context net470-v3 -n net470-v3 get endpointslices.discovery.k8s.io `
                    -l kubernetes.io/service-name=processing -o json | ConvertFrom-Json
                $readyEndpoints=@(
                    $slices.items |
                    ForEach-Object { $_.endpoints } |
                    Where-Object { $_.conditions.ready -eq $true }
                ).Count
                $atBaselineCeiling=(
                    [int]$hpaNow.spec.maxReplicas -eq 5 -and
                    [int]$hpaNow.status.currentReplicas -eq 5 -and
                    [int]$hpaNow.status.desiredReplicas -eq 5 -and
                    $readyEndpoints -ge 5
                )
                $lastPreState=[ordered]@{
                    min_replicas=[int]$hpaNow.spec.minReplicas
                    max_replicas=[int]$hpaNow.spec.maxReplicas
                    current_replicas=[int]$hpaNow.status.currentReplicas
                    desired_replicas=[int]$hpaNow.status.desiredReplicas
                    ready_processing_endpoints=$readyEndpoints
                    at_baseline_ceiling=$atBaselineCeiling
                }
                $lastConfirmedBreach=$confirmedBreach
                $lastCompleteSloViolation=$completeSloViolation
                $now=(Get-Date).ToUniversalTime()
                $decisionReady=$false
                $queueEvidence=$null
                if ($null -ne $t7Row) {
                    $t7Time=[DateTimeOffset]::Parse([string]$t7Row.occurred_at_utc).UtcDateTime
                    $elapsedAfterT7=($now-$t7Time).TotalSeconds
                    $windowsAfterT7=@(
                        $allSloRows |
                        Where-Object {
                            $null -ne $_.window_end_utc -and
                            [DateTimeOffset]::Parse([string]$_.window_end_utc).UtcDateTime -gt $t7Time
                        } |
                        Sort-Object {[DateTimeOffset]::Parse([string]$_.window_end_utc)}
                    )
                    $latestWindow=$windowsAfterT7 | Select-Object -Last 1
                    $latestP95=$(if ($null -ne $latestWindow) {[double]$latestWindow.p95_ms} else {$null})
                    $latestP95Complete=$(if ($null -ne $latestWindow) {[bool]$latestWindow.complete_asof} else {$false})
                    $completeWindowsAfterT7=@($windowsAfterT7 | Where-Object {$_.complete_asof -eq $true}).Count
                    $incompleteWindowsAfterT7=@($windowsAfterT7 | Where-Object {$_.complete_asof -ne $true}).Count
                    $completedRows=@()
                    if (Test-Path -LiteralPath $stream) {
                        $completedRows=@(
                            Get-Content -LiteralPath $stream -ErrorAction SilentlyContinue |
                            ForEach-Object {try {$_ | ConvertFrom-Json} catch {$null}} |
                            Where-Object {$null -ne $_}
                        )
                    }
                    $t0Time=[DateTimeOffset]::Parse([string]$phaseRecord.actual_start_utc).UtcDateTime
                    $elapsedFromT0=[math]::Max(0,($now-$t0Time).TotalSeconds)
                    $scheduledExpected=[math]::Min(
                        [int]($phase.rate*$phase.duration),
                        [int][math]::Floor($elapsedFromT0*[double]$phase.rate)+1
                    )
                    $completedObserved=$completedRows.Count
                    $backlogProxy=[math]::Max(0,$scheduledExpected-$completedObserved)
                    $recentCutoff=$now.AddSeconds(-15)
                    $recentCompleted=@(
                        $completedRows | Where-Object {
                            $null -ne $_.client_completed_at_utc -and
                            [DateTimeOffset]::Parse([string]$_.client_completed_at_utc).UtcDateTime -ge $recentCutoff
                        }
                    ).Count
                    $throughputRps=[math]::Round($recentCompleted/15.0,6)
                    $throughputDeficit=(
                        $throughputRps -lt ([double]$phase.rate-0.5)
                    )
                    $backlogThreshold=[int][math]::Ceiling(
                        [double]$phase.rate*2.0
                    )
                    $pressurePollQualifies=(
                        $elapsedAfterT7 -ge $StabilizationBudgetSeconds -and
                        $completeSloViolation -and
                        $backlogProxy -ge $backlogThreshold -and
                        $throughputDeficit -and $atBaselineCeiling
                    )
                    if ($pressurePollQualifies) {
                        $consecutivePressurePolls++
                    } else {
                        $consecutivePressurePolls=0
                    }
                    $twoPressurePolls=($consecutivePressurePolls -ge 2)
                    $queueEvidence=[ordered]@{
                        t7_utc=[string]$t7Row.occurred_at_utc
                        evaluated_at_utc=$now.ToString('o')
                        elapsed_after_t7_seconds=[math]::Round($elapsedAfterT7,6)
                        scheduled_expected=$scheduledExpected
                        completions_observed=$completedObserved
                        backlog_proxy=$backlogProxy
                        backlog_threshold=$backlogThreshold
                        backlog_threshold_seconds_of_offered_load=2
                        throughput_last_15s_rps=$throughputRps
                        offered_rate_rps=[double]$phase.rate
                        throughput_deficit_threshold_rps=([double]$phase.rate-0.5)
                        throughput_deficit=$throughputDeficit
                        consecutive_pressure_polls=$consecutivePressurePolls
                        pressure_polls_required=2
                        latest_post_t7_p95_ms=$latestP95
                        latest_post_t7_p95_complete=$latestP95Complete
                        complete_windows_after_t7=$completeWindowsAfterT7
                        incomplete_windows_after_t7=$incompleteWindowsAfterT7
                        slo_threshold_ms=123.472
                        note='Backlog is an online schedule-minus-completion proxy. Incomplete-window p95 is diagnostic only and cannot authorize action.'
                    }
                    $lastQueueEvidence=$queueEvidence
                    $decisionReady=(
                        $t8Observed -or
                        $twoPressurePolls
                    )
                }
                if ($decisionReady) {
                    $eligibleAt=(Get-Date).ToUniversalTime().ToString('o')
                    $preState=$lastPreState
                    if ($t8Observed) {
                        $decision='PRESSURE_NOT_ESTABLISHED_T8_WITHIN_BUDGET_NO_MUTATION'
                    } elseif ($Arm -eq 'RBAAC') {
                        $patchBody=@{spec=@{minReplicas=$TargetReplicas;maxReplicas=$TargetReplicas}} | ConvertTo-Json -Compress
                        $patchFile=Join-Path $root 's4-action-patch.json'
                        $utf8NoBom=New-Object Text.UTF8Encoding($false)
                        [IO.File]::WriteAllText($patchFile,$patchBody,$utf8NoBom)
                        $patchOutput=kubectl --context net470-v3 -n net470-v3 patch hpa processing-hpa `
                            --type merge --patch-file $patchFile 2>&1 | Out-String
                        if ($LASTEXITCODE -ne 0) {throw "S4_CAPACITY_BURST_PATCH_FAILED: $patchOutput"}
                        $verify=kubectl --context net470-v3 -n net470-v3 get hpa processing-hpa -o json | ConvertFrom-Json
                        if ([int]$verify.spec.minReplicas -ne $TargetReplicas -or [int]$verify.spec.maxReplicas -ne $TargetReplicas) {throw 'S4_CAPACITY_BURST_PATCH_NOT_VERIFIED'}
                        $actionApplied=$true
                        $decision='ACTION_EXECUTED_QUEUE_AWARE_BOUNDED_CAPACITY_BURST'
                    } else {
                        $decision='COUNTERFACTUAL_ELIGIBLE_NO_MUTATION'
                    }
                    [ordered]@{
                        schema='NET470-RBAAC-S4-QUEUE-AWARE-STABILIZATION-ACTION-R03'
                        qualification='MATCHED_PILOT_PROVISIONAL_STABILIZATION_SUPPORT_NOT_APPLICATION_QUEUE_CONTROL'
                        episode_id=$episodeId
                        arm=$Arm
                        scenario='S4_T7_T8_APPLICATION_STABILIZATION_PRESSURE'
                        decision=$decision
                        stabilization_budget_seconds=$StabilizationBudgetSeconds
                        eligible_at_utc=$eligibleAt
                        action_at_utc=$(if ($actionApplied) {(Get-Date).ToUniversalTime().ToString('o')} else {$null})
                        trigger=@{
                            confirmed_online_breach=$confirmedBreach
                            complete_slo_violation=$completeSloViolation
                            t8_observed_before_decision=$t8Observed
                            queue_evidence=$queueEvidence
                            pre_state=$preState
                        }
                        action=@{
                            type='PROVISIONAL_BOUNDED_PROCESSING_CAPACITY_BURST'
                            limitation='This is queue-aware capacity support, not an application concurrency or queue-management control.'
                            hpa='processing-hpa'
                            original_min_replicas=1
                            original_max_replicas=5
                            target_min_replicas=$(if ($actionApplied) {$TargetReplicas} else {1})
                            target_max_replicas=$(if ($actionApplied) {$TargetReplicas} else {5})
                        }
                        restoration_required=$actionApplied
                        kubernetes_mutations_by_rbaac=$(if ($actionApplied) {1} else {0})
                    } | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $actionRecord -Encoding UTF8
                    Write-Host "RBAAC_S4_DECISION=$decision ARM=$Arm BACKLOG_PROXY=$($queueEvidence['backlog_proxy']) THROUGHPUT_RPS=$($queueEvidence['throughput_last_15s_rps']) TARGET_REPLICAS=$TargetReplicas"
                }
                if (-not (Test-Path -LiteralPath $actionRecord)) {Start-Sleep -Seconds 1}
                $load.Refresh()
            }
        }
        $load.WaitForExit(); $load.Refresh()
        if ($name -eq 'high-challenge' -and $actionApplied) {
            $restoreBody=@{spec=@{minReplicas=1;maxReplicas=5}} | ConvertTo-Json -Compress
            $restoreFile=Join-Path $root 's4-restore-patch.json'
            $utf8NoBom=New-Object Text.UTF8Encoding($false)
            [IO.File]::WriteAllText($restoreFile,$restoreBody,$utf8NoBom)
            $restoreOutput=kubectl --context net470-v3 -n net470-v3 patch hpa processing-hpa `
                --type merge --patch-file $restoreFile 2>&1 | Out-String
            if ($LASTEXITCODE -ne 0) {throw "S4_CAPACITY_BURST_RESTORE_FAILED: $restoreOutput"}
            $restored=kubectl --context net470-v3 -n net470-v3 get hpa processing-hpa -o json | ConvertFrom-Json
            if ([int]$restored.spec.minReplicas -ne 1 -or [int]$restored.spec.maxReplicas -ne 5) {throw 'S4_CAPACITY_BURST_RESTORE_NOT_VERIFIED'}
            $restorationComplete=$true
            $record=Get-Content -LiteralPath $actionRecord -Raw | ConvertFrom-Json
            $record.restoration_required=$false
            $record | Add-Member -NotePropertyName restored_at_utc `
                -NotePropertyValue ((Get-Date).ToUniversalTime().ToString('o')) -Force
            $record | Add-Member -NotePropertyName restoration_verified `
                -NotePropertyValue $true -Force
            $record.kubernetes_mutations_by_rbaac=2
            $record | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $actionRecord -Encoding UTF8
            Write-Host 'S4_CAPACITY_BURST_RESTORED=TRUE MIN_REPLICAS=1 MAX_REPLICAS=5'
        }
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
    $observedBoundaries=@($watcherResult.observed_boundaries)
    $lastBoundary=$(if ($observedBoundaries.Count -gt 0) {$observedBoundaries[-1]} else {'NONE'})
    Write-Host "ONLINE_T0_T8_COMPLETE=$($watcherResult.complete) LAST_BOUNDARY=$lastBoundary MISSING=$(@($watcherResult.missing_boundaries) -join ',')"
    if ($null -eq $watcherExitCode) {Write-Warning 'WATCHER_EXIT_CODE_UNAVAILABLE_STATUS_EVIDENCE_USED'}
    if (@($watcherResult.errors).Count -gt 0) {
        throw "ONLINE_T2T8_WATCHER_DIAGNOSTICS=$(@($watcherResult.errors) -join ' | ')"
    }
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
            schema='NET470-RBAAC-S4-QUEUE-AWARE-STABILIZATION-ACTION-R03'
            qualification='MATCHED_PILOT_PROVISIONAL_STABILIZATION_SUPPORT_NOT_APPLICATION_QUEUE_CONTROL'
            episode_id=$episodeId
            arm=$Arm
            scenario='S4_T7_T8_APPLICATION_STABILIZATION_PRESSURE'
            decision='GATE_NOT_REACHED_NO_MUTATION'
            eligible_at_utc=$null
            action_at_utc=$null
            trigger=@{
                confirmed_online_breach=$lastConfirmedBreach
                complete_slo_violation=$lastCompleteSloViolation
                queue_evidence=$lastQueueEvidence
                pre_state=$lastPreState
            }
            action=@{
                type='NO_MUTATION'
                rationale='The queue-aware T7-T8 intervention gate was not reached during high challenge.'
                hpa='processing-hpa'
                original_min_replicas=1
                original_max_replicas=5
                target_min_replicas=1
                target_max_replicas=5
            }
            restoration_required=$false
            restoration_verified=$true
            kubernetes_mutations_by_rbaac=0
        } | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $actionRecord -Encoding UTF8
    }
    $reconcile=Join-Path $root 'episode-final-reconciliation.json'
    & $python $outcomeReconciler --root $root --output $reconcile
    if ($LASTEXITCODE -ne 0) {throw 'EPISODE_RECONCILIATION_FAILED'}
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
    $finalMaxRestored=$null
    try {
        $finalHpa=kubectl --context net470-v3 -n net470-v3 get hpa processing-hpa -o json | ConvertFrom-Json
        $finalMaxRestored=([int]$finalHpa.spec.minReplicas -eq 1 -and [int]$finalHpa.spec.maxReplicas -eq 5)
    } catch {
        $finalMaxRestored=$null
    }
    if ((Test-Path -LiteralPath $root) -and -not (Test-Path -LiteralPath $actionRecord)) {
        [ordered]@{
            schema='NET470-RBAAC-S4-QUEUE-AWARE-STABILIZATION-ACTION-R01'
            qualification='INCOMPLETE_PILOT_DIAGNOSTIC_RECORD_NOT_EFFICACY_PROOF'
            episode_id=$episodeId
            arm=$Arm
            decision='NO_ACTION_RECORD_BEFORE_RUN_TERMINATION'
            eligible_at_utc=$null
            action_at_utc=$null
            restoration_required=$false
            restoration_verified=$finalMaxRestored
            kubernetes_mutations_by_rbaac=0
            run_failure=$failure
        } | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $actionRecord -Encoding UTF8
    }
    if ($actionApplied -and -not $restorationComplete) {
        # Safety restoration is attempted even if collection or reconciliation fails.
        $safetyBody=@{spec=@{minReplicas=1;maxReplicas=5}} | ConvertTo-Json -Compress
        $safetyFile=Join-Path $root 's4-safety-restore-patch.json'
        $utf8NoBom=New-Object Text.UTF8Encoding($false)
        [IO.File]::WriteAllText($safetyFile,$safetyBody,$utf8NoBom)
        $safetyOutput=kubectl --context net470-v3 -n net470-v3 patch hpa processing-hpa `
            --type merge --patch-file $safetyFile 2>&1 | Out-String
        if ($LASTEXITCODE -eq 0) {
            $safetyVerify=kubectl --context net470-v3 -n net470-v3 get hpa processing-hpa -o json | ConvertFrom-Json
            if ([int]$safetyVerify.spec.minReplicas -eq 1 -and [int]$safetyVerify.spec.maxReplicas -eq 5) {
                $restorationComplete=$true
                Write-Host 'S4_SAFETY_RESTORE_VERIFIED=TRUE MIN_REPLICAS=1 MAX_REPLICAS=5'
            } else {
                Write-Error 'URGENT_MANUAL_RESTORE_REQUIRED: PATCH_RETURNED_SUCCESS_BUT_MAX_IS_NOT_5' -ErrorAction Continue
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
