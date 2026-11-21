# Frozen matched S6 experiment R11B: genuine SLO-compliant no-scale/no-action guard.
[CmdletBinding()]
param(
    [string]$RepoRoot = (Join-Path $env:USERPROFILE 'Documents\slo-aware-kubernetes-recovery'),
    [string]$Endpoint = 'http://127.0.0.1:18001/api/v1/namespaces/net470-v3/services/http:ingestion:8000/proxy',
    [ValidateSet('C2','RBAAC')][string]$Arm = 'RBAAC',
    [ValidateRange(2,4)][int]$SelectedFloor = 3,
    [switch]$DryRun
)
$ErrorActionPreference='Stop'
$repo=[IO.Path]::GetFullPath($RepoRoot)
$rbaac=Join-Path $repo 'controllers-and-runners\rbaac-v1'
$python=Join-Path $rbaac '.venv\Scripts\python.exe'
$client=Join-Path $rbaac 'recovered-client\guide8\g8_streaming_workload_client_v2.py'
$g7=Join-Path $rbaac 'recovered-client\guide7\Invoke-G7-ServiceProxyWorkloadClient-v1.py'
$stageRecorder=Join-Path $rbaac 'r6_shadow_mode\Record-RBAAC-Stage-Event.ps1'
$noScaleAudit=Join-Path $PSScriptRoot 'audit_no_scale_episode.py'
$outcomeReconciler=Join-Path $PSScriptRoot 'reconcile_episode_outcome_aware.py'
if (-not (Test-Path -LiteralPath $python)) { throw 'VENV_PYTHON_MISSING' }
if (-not (Test-Path -LiteralPath $client)) { throw 'GUIDE8_MISSING' }
if (-not (Test-Path -LiteralPath $g7)) { throw 'GUIDE7_MISSING' }
if (-not (Test-Path -LiteralPath $stageRecorder)) { throw 'R6_STAGE_RECORDER_MISSING' }
if (-not (Test-Path -LiteralPath $noScaleAudit)) { throw 'NO_SCALE_AUDIT_MISSING' }
if (-not (Test-Path -LiteralPath $outcomeReconciler)) { throw 'OUTCOME_AWARE_RECONCILER_MISSING' }
$h7='750F1935B1D60821ED5E42A976A6152CD40AFA31423EF1A1D1FDE795167B08D7'
$h8='BFD520CD0B9EF83D97AA9FDB72FFBF45CA6B688FAD53AF2BDC8DFF0BD888CB15'
if ((Get-FileHash -LiteralPath $g7 -Algorithm SHA256).Hash -ne $h7) { throw 'GUIDE7_HASH_MISMATCH' }
if ((Get-FileHash -LiteralPath $client -Algorithm SHA256).Hash -ne $h8) { throw 'GUIDE8_HASH_MISMATCH' }
if ((kubectl config current-context).Trim() -ne 'net470-v3') { throw 'INCORRECT_KUBERNETES_CONTEXT' }
$health=Invoke-RestMethod -Uri "$Endpoint/health/ready" -TimeoutSec 15
if ($health.status -ne 'ready') { throw 'INGESTION_NOT_READY' }
$hpa=kubectl --context net470-v3 -n net470-v3 get hpa processing-hpa -o json | ConvertFrom-Json
if ([int]$hpa.spec.minReplicas -ne 1 -or [int]$hpa.spec.maxReplicas -ne 5) {throw 'HPA_REPLICA_LIMITS_CHANGED'}
if ([int]$hpa.status.currentReplicas -ne 1) { throw 'HPA_NOT_AT_ONE_REPLICA_BASELINE' }
if ([int]$hpa.status.desiredReplicas -ne 1) { throw 'HPA_DESIRED_NOT_AT_ONE_REPLICA_BASELINE' }
$cpu=@($hpa.spec.metrics | Where-Object { $_.type -eq 'Resource' -and $_.resource.name -eq 'cpu' })
if ($cpu.Count -ne 1 -or [int]$cpu[0].resource.target.averageUtilization -ne 55) {throw 'HPA_CPU_TARGET_CHANGED'}
Write-Host 'NO_MUTATION_PREFLIGHT=PASS HPA_BASELINE_VERIFIED=TRUE MUTATIONS=0'
$env:PYTHONPATH="$rbaac;$(Join-Path $repo 'application')"
& $python -c 'from telemetry.run_recorders import WorkloadPhaseRecorder,RequestResultRecorder'
if ($LASTEXITCODE -ne 0) { throw 'PROJECT_TELEMETRY_IMPORT_FAILED' }
$phases=@(
    @{name='high-challenge'; rate=5; duration=300; sequence=2},
    @{name='low-recovery'; rate=5; duration=300; sequence=3},
    @{name='post-observation'; rate=5; duration=30; sequence=4}
)
if ($DryRun) {
    Write-Host "DRY_RUN=PASS; CONTRACT=RBAAC_S6_NO_ACTION_NECESSARY_R11B; ARM=$Arm; SCENARIO=GENUINE_SLO_COMPLIANT_NO_SCALE; WORK_UNITS=1000; OFFERED_RATE_RPS=5; SELECTED_FLOOR=$SelectedFloor; REQUIRED_CONSECUTIVE_GOOD_WINDOWS=3; BASELINE_MIN=1; BASELINE_MAX=5; EXPECTED_RBAAC_DECISION=NO_ACTION_NECESSARY_SLO_COMPLIANT_NO_SCALE; T2_T7=STRUCTURALLY_NOT_APPLICABLE; T8=NOT_APPLICABLE_NO_BREACH; NO_WORKLOAD_LAUNCHED; NO_EXPERIMENT_FILES_WRITTEN"
    $phases | Format-Table
    return
}
$stamp=(Get-Date).ToUniversalTime().ToString('yyyyMMddTHHmmssfffZ')
$episodeId="S6-NOACTION-$Arm-MATCHED-$stamp"
$root=Join-Path $repo "data\rbaac-v1\s6-noaction-$($Arm.ToLower())-$stamp"
if (Test-Path -LiteralPath $root) { throw 'RUN_DIRECTORY_EXISTS' }
New-Item -ItemType Directory -Path $root -ErrorAction Stop | Out-Null
$stageEvents=Join-Path $root 'canonical-stage-events.jsonl'
$rawCapture=Join-Path $PSScriptRoot 'Capture-T2T8-Raw.ps1'
if (-not (Test-Path -LiteralPath $rawCapture)) {throw 'RAW_CAPTURE_SCRIPT_MISSING'}
$rawDir=Join-Path $root 'k8s-raw'
$actionRecord=Join-Path $root 'rbaac-action-record.json'
$outcomeRecord=Join-Path $root 'workload-outcomes.json'
$noScaleAssessment=Join-Path $root 'no-scale-stage-assessment.json'
$rawJob=$null
$watcherProcess=$null
$monitors=@();$phaseOutcomes=@();$failure=$null
$lastPreState=$null;$lastConfirmedBreach=$false;$lastCompleteSloViolation=$false
$scenarioWarmApplied=$false;$scenarioRestored=$true;$scenarioMutationCount=0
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
            '--concurrency','32','--work-units','1000','--timeout-seconds','30',
            '--out',(Join-Path $workload "$name.csv"),'--telemetry-root',$telemetry,
            '--dataset-class','RBAAC-V1-DEV','--source-version',"RBAAC-S6-NOACTION-$Arm-R11B",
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
            # R11B deliberately launches no T2-T8 scale-path watcher. Under a
            # genuine no-scale episode those boundaries are structurally absent.
            # The disabled R11A stimulus block remains unreachable for auditability.
            if ($false) {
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
            $primeBody=@{spec=@{minReplicas=$PrimeFloor;maxReplicas=5}} | ConvertTo-Json -Depth 4 -Compress
            $primeFile=Join-Path $root 's6-prime-floor-patch.json'
            $utf8NoBom=New-Object Text.UTF8Encoding($false)
            [IO.File]::WriteAllText($primeFile,$primeBody,$utf8NoBom)
            $primeOutput=kubectl --context net470-v3 -n net470-v3 patch hpa processing-hpa `
                --type merge --patch-file $primeFile -o name 2>&1 | Out-String
            if ($LASTEXITCODE -ne 0) {throw "S6_PRIME_FLOOR_APPLY_FAILED: $primeOutput"}
            $scenarioWarmApplied=$true
            $scenarioMutationCount++
            $scenarioState=Get-Content -LiteralPath $scenarioRecord -Raw | ConvertFrom-Json
            $scenarioState.prime_applied_at_utc=(Get-Date).ToUniversalTime().ToString('o')
            $scenarioState.scenario_setup_mutations=$scenarioMutationCount
            $scenarioState | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $scenarioRecord -Encoding UTF8
            Write-Host "S6_PRIME_FLOOR_APPLIED=TRUE PRIME_FLOOR=$PrimeFloor WAITING_FOR_CANONICAL_T2=TRUE SCENARIO_SETUP_MUTATIONS=$scenarioMutationCount"

            $t2Deadline=(Get-Date).AddSeconds(90)
            $canonicalT2=$null
            while ($null -eq $canonicalT2 -and (Get-Date) -lt $t2Deadline) {
                if ($watcherProcess.HasExited) {
                    $watcherFailure=Get-Content -LiteralPath $watcherStderr -Raw -ErrorAction SilentlyContinue
                    throw "S6_WATCHER_EXITED_BEFORE_T2: $watcherFailure"
                }
                if (Test-Path -LiteralPath $stageEvents) {
                    $canonicalT2=Get-Content -LiteralPath $stageEvents -ErrorAction SilentlyContinue |
                        ForEach-Object {try {$_ | ConvertFrom-Json} catch {$null}} |
                        Where-Object {$null -ne $_ -and $_.boundary -eq 'T2'} |
                        Select-Object -First 1
                }
                if ($null -eq $canonicalT2) {Start-Sleep -Milliseconds 250}
            }
            if ($null -eq $canonicalT2) {throw 'S6_CANONICAL_T2_NOT_OBSERVED_BEFORE_SELECTED_FLOOR'}
            $scenarioState=Get-Content -LiteralPath $scenarioRecord -Raw | ConvertFrom-Json
            $scenarioState.t2_observed_at_utc=[string]$canonicalT2.observed_at_utc
            $scenarioState | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $scenarioRecord -Encoding UTF8
            Write-Host "S6_CANONICAL_T2_CONFIRMED=TRUE OCCURRED_AT=$($canonicalT2.occurred_at_utc)"

            $warmBody=@{spec=@{minReplicas=$SelectedFloor;maxReplicas=5}} | ConvertTo-Json -Depth 4 -Compress
            $warmFile=Join-Path $root 's6-selected-floor-patch.json'
            [IO.File]::WriteAllText($warmFile,$warmBody,$utf8NoBom)
            $warmOutput=kubectl --context net470-v3 -n net470-v3 patch hpa processing-hpa `
                --type merge --patch-file $warmFile -o name 2>&1 | Out-String
            if ($LASTEXITCODE -ne 0) {throw "S6_SELECTED_FLOOR_APPLY_FAILED: $warmOutput"}
            $scenarioMutationCount++
            $scenarioState=Get-Content -LiteralPath $scenarioRecord -Raw | ConvertFrom-Json
            $scenarioState.selected_floor_applied_at_utc=(Get-Date).ToUniversalTime().ToString('o')
            $scenarioState.scenario_setup_mutations=$scenarioMutationCount
            $scenarioState | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $scenarioRecord -Encoding UTF8
            Write-Host "S6_SELECTED_FLOOR_APPLIED=TRUE SELECTED_FLOOR=$SelectedFloor AFTER_CANONICAL_T2=TRUE SCENARIO_SETUP_MUTATIONS=$scenarioMutationCount RBAAC_MUTATIONS=0"
            }
        }
        if ($name -eq 'high-challenge') {
            # S6 verifies genuine no-action behavior using sustained compliant
            # windows, unchanged HPA state, and a ready processing endpoint.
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
                $latestThree=@(
                    $sloRows |
                    Sort-Object {[int]$_.window_index_in_phase} |
                    Select-Object -Last 3
                )
                $sustainedCompliant=(
                    $latestThree.Count -eq 3 -and
                    @($latestThree | Where-Object {$_.slo_good_asof -ne $true}).Count -eq 0
                )
                $hpaNow=kubectl --context net470-v3 -n net470-v3 get hpa processing-hpa -o json | ConvertFrom-Json
                $slices=kubectl --context net470-v3 -n net470-v3 get endpointslices.discovery.k8s.io `
                    -l kubernetes.io/service-name=processing -o json | ConvertFrom-Json
                $readyEndpoints=@(
                    $slices.items |
                    ForEach-Object { $_.endpoints } |
                    Where-Object { $_.conditions.ready -eq $true }
                ).Count
                $noScaleState=(
                    [int]$hpaNow.spec.minReplicas -eq 1 -and
                    [int]$hpaNow.spec.maxReplicas -eq 5 -and
                    [int]$hpaNow.status.currentReplicas -eq 1 -and
                    [int]$hpaNow.status.desiredReplicas -eq 1 -and
                    $readyEndpoints -ge 1
                )
                $lastPreState=[ordered]@{
                    min_replicas=[int]$hpaNow.spec.minReplicas
                    max_replicas=[int]$hpaNow.spec.maxReplicas
                    current_replicas=[int]$hpaNow.status.currentReplicas
                    desired_replicas=[int]$hpaNow.status.desiredReplicas
                    ready_processing_endpoints=$readyEndpoints
                    selected_floor=$SelectedFloor
                    no_scale_state=$noScaleState
                }
                $lastConfirmedBreach=$confirmedBreach
                $lastCompleteSloViolation=$completeSloViolation
                $decisionReady=($sustainedCompliant -and -not $confirmedBreach -and $noScaleState)
                if ($decisionReady) {
                    $eligibleAt=(Get-Date).ToUniversalTime().ToString('o')
                    $preState=$lastPreState
                    if ($Arm -eq 'RBAAC') {
                        $decision='NO_ACTION_NECESSARY_SLO_COMPLIANT_NO_SCALE'
                    } else {
                        $decision='BASELINE_NO_ACTION_SLO_COMPLIANT'
                    }
                    [ordered]@{
                        schema='NET470-RBAAC-S6-NO-ACTION-NECESSARY-R01'
                        qualification='MATCHED_PILOT_CORRECT_ACTION_SUPPRESSION_NOT_EFFICACY_PROOF'
                        episode_id=$episodeId
                        arm=$Arm
                        scenario='S6_GENUINE_SLO_COMPLIANT_NO_SCALE'
                        decision=$decision
                        eligible_at_utc=$eligibleAt
                        action_at_utc=$null
                        trigger=@{
                            confirmed_online_breach=$confirmedBreach
                            historical_complete_slo_violation=$completeSloViolation
                            online_slo_compliant_at_decision=$true
                            consecutive_complete_good_windows=3
                            t2_t7_status='STRUCTURALLY_NOT_APPLICABLE_NO_SCALE_OUT'
                            t8_status='NOT_APPLICABLE_NO_BREACH_TO_RECOVER_FROM'
                            pre_state=$preState
                        }
                        action=@{
                            type='NO_MUTATION_SLO_COMPLIANT_NO_SCALE'
                            rationale='Three consecutive complete windows are SLO-compliant, no breach is confirmed, and HPA remains at the one-replica baseline; intervention is unnecessary.'
                            hpa='processing-hpa'
                            original_min_replicas=1
                            original_max_replicas=5
                            target_min_replicas=1
                            target_max_replicas=5
                        }
                        restoration_required=$false
                        restoration_verified=$true
                        scenario_setup_mutations=0
                        kubernetes_mutations_by_rbaac=0
                    } | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $actionRecord -Encoding UTF8
                    Write-Host "RBAAC_S6_DECISION=$decision ARM=$Arm GOOD_WINDOWS=3 CURRENT=1 DESIRED=1 SLO_COMPLIANT=TRUE KUBERNETES_MUTATIONS_BY_RBAAC=0"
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
        if ($name -eq 'high-challenge' -and $scenarioWarmApplied -and -not $scenarioRestored) {
            $restoreBody=@{spec=@{minReplicas=1;maxReplicas=5}} | ConvertTo-Json -Depth 4 -Compress
            $restoreFile=Join-Path $root 's6-restore-patch.json'
            $utf8NoBom=New-Object Text.UTF8Encoding($false)
            [IO.File]::WriteAllText($restoreFile,$restoreBody,$utf8NoBom)
            $restoreOutput=kubectl --context net470-v3 -n net470-v3 patch hpa processing-hpa `
                --type merge --patch-file $restoreFile -o name 2>&1 | Out-String
            if ($LASTEXITCODE -ne 0) {throw "S6_WARM_FLOOR_RESTORE_FAILED: $restoreOutput"}
            $verifyDeadline=(Get-Date).AddSeconds(30)
            do {
                $restoredHpa=kubectl --context net470-v3 -n net470-v3 get hpa processing-hpa -o json | ConvertFrom-Json
                $scenarioRestored=([int]$restoredHpa.spec.minReplicas -eq 1 -and [int]$restoredHpa.spec.maxReplicas -eq 5)
                if (-not $scenarioRestored) {Start-Sleep -Seconds 1}
            } while (-not $scenarioRestored -and (Get-Date) -lt $verifyDeadline)
            if (-not $scenarioRestored) {throw 'S6_WARM_FLOOR_RESTORE_NOT_VERIFIED'}
            $scenarioMutationCount++
            $scenarioState=Get-Content -LiteralPath $scenarioRecord -Raw | ConvertFrom-Json
            $scenarioState.restored_at_utc=(Get-Date).ToUniversalTime().ToString('o')
            $scenarioState.restoration_verified=$true
            $scenarioState.scenario_setup_mutations=$scenarioMutationCount
            $scenarioState | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $scenarioRecord -Encoding UTF8
            Write-Host "S6_CONTROLLED_WARM_FLOOR_RESTORED=TRUE MIN_REPLICAS=1 MAX_REPLICAS=5 SCENARIO_SETUP_MUTATIONS=$scenarioMutationCount RBAAC_MUTATIONS=0"
        }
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
    if ($false) {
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
    }
    if ($rawJob.State -eq 'Failed' -or @(Get-ChildItem -LiteralPath $rawDir -Directory -Filter 'sample-*').Count -lt 2) {
        Receive-Job $rawJob -ErrorAction SilentlyContinue | Out-Host
        throw 'RAW_CAPTURE_INCOMPLETE'
    }
    if (-not (Test-Path -LiteralPath $actionRecord)) {
        [ordered]@{
            schema='NET470-RBAAC-S6-NO-ACTION-NECESSARY-R01'
            qualification='INCOMPLETE_NO_ACTION_GATE_DIAGNOSTIC_NOT_EFFICACY_PROOF'
            episode_id=$episodeId
            arm=$Arm
            scenario='S6_GENUINE_SLO_COMPLIANT_NO_SCALE'
            decision='GATE_NOT_REACHED_NO_MUTATION'
            eligible_at_utc=$null
            action_at_utc=$null
            trigger=@{
                confirmed_online_breach=$lastConfirmedBreach
                complete_slo_violation=$lastCompleteSloViolation
                pre_state=$lastPreState
            }
            action=@{
                type='NO_MUTATION'
                rationale='The sustained-compliance no-scale decision gate was not reached during high challenge.'
                hpa='processing-hpa'
                original_min_replicas=1
                original_max_replicas=5
                target_min_replicas=1
                target_max_replicas=5
            }
            restoration_required=$false
            restoration_verified=$true
            scenario_setup_mutations=0
            kubernetes_mutations_by_rbaac=0
        } | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $actionRecord -Encoding UTF8
    }
    & $python $noScaleAudit --episode-root $root --output $noScaleAssessment
    if ($LASTEXITCODE -ne 0) {throw 'NO_SCALE_EPISODE_AUDIT_FAILED'}
    $reconcile=Join-Path $root 'episode-final-reconciliation.json'
    & $python $outcomeReconciler --root $root --output $reconcile
    if ($LASTEXITCODE -ne 0) {throw 'EPISODE_RECONCILIATION_FAILED'}
    Write-Host "NO_SCALE_EPISODE=PASS T2_T7=NOT_APPLICABLE T8=NOT_APPLICABLE_NO_BREACH RUN_DIRECTORY=$root"
} catch {
    $failure=$_.Exception.Message
    try {
        if ((Test-Path -LiteralPath $stageEvents) -and -not (Test-Path -LiteralPath $noScaleAssessment)) {
            & $python $noScaleAudit --episode-root $root --output $noScaleAssessment
            if ($LASTEXITCODE -eq 0) {Write-Warning 'RECOVERED_NO_SCALE_AUDIT_AFTER_RUN_FAILURE=TRUE'}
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
            schema='NET470-RBAAC-S6-NO-ACTION-NECESSARY-R01'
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
    if ($scenarioWarmApplied -and -not $scenarioRestored) {
        try {
            $emergencyRoot=Join-Path ([IO.Path]::GetTempPath()) ("rbaac-r11-restore-"+[guid]::NewGuid().ToString('N'))
            New-Item -ItemType Directory -Path $emergencyRoot -ErrorAction Stop | Out-Null
            $emergencyFile=Join-Path $emergencyRoot 'restore.json'
            $utf8NoBom=New-Object Text.UTF8Encoding($false)
            $emergencyBody=@{spec=@{minReplicas=1;maxReplicas=5}} | ConvertTo-Json -Depth 4 -Compress
            [IO.File]::WriteAllText($emergencyFile,$emergencyBody,$utf8NoBom)
            $emergencyOutput=kubectl --context net470-v3 -n net470-v3 patch hpa processing-hpa `
                --type merge --patch-file $emergencyFile -o name 2>&1 | Out-String
            if ($LASTEXITCODE -ne 0) {throw $emergencyOutput}
            $verifyHpa=kubectl --context net470-v3 -n net470-v3 get hpa processing-hpa -o json | ConvertFrom-Json
            $scenarioRestored=([int]$verifyHpa.spec.minReplicas -eq 1 -and [int]$verifyHpa.spec.maxReplicas -eq 5)
            if (-not $scenarioRestored) {throw 'RESTORE_VERIFICATION_FAILED'}
            $scenarioMutationCount++
            if (Test-Path -LiteralPath $scenarioRecord) {
                $scenarioState=Get-Content -LiteralPath $scenarioRecord -Raw | ConvertFrom-Json
                $scenarioState.restored_at_utc=(Get-Date).ToUniversalTime().ToString('o')
                $scenarioState.restoration_verified=$true
                $scenarioState.scenario_setup_mutations=$scenarioMutationCount
                $scenarioState | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $scenarioRecord -Encoding UTF8
            }
            Write-Host 'S6_EMERGENCY_RESTORE=TRUE MIN_REPLICAS=1 MAX_REPLICAS=5'
        } catch {
            Write-Error "URGENT_MANUAL_RESTORE_REQUIRED: HPA processing-hpa min=1 max=5; $($_.Exception.Message)" -ErrorAction Continue
        } finally {
            if ($null -ne $emergencyRoot) {Remove-Item -LiteralPath $emergencyRoot -Recurse -Force -ErrorAction SilentlyContinue}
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
