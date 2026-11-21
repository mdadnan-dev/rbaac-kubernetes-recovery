# Frozen matched S1 experiment: delayed T1-T2 HPA response.
[CmdletBinding()]
param(
    [string]$RepoRoot = (Join-Path $env:USERPROFILE 'Documents\slo-aware-kubernetes-recovery'),
    [string]$Endpoint = 'http://127.0.0.1:18001/api/v1/namespaces/net470-v3/services/http:ingestion:8000/proxy',
    [ValidateSet('C2','RBAAC')][string]$Arm = 'RBAAC',
    [ValidateRange(2,5)][int]$TargetReplicas = 3,
    [ValidateRange(15,90)][double]$T1T2BudgetSeconds = 20.157602,
    [ValidateRange(30,180)][int]$InjectedDelaySeconds = 60,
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
$env:PYTHONPATH="$rbaac;$(Join-Path $repo 'application')"
& $python -c 'from telemetry.run_recorders import WorkloadPhaseRecorder,RequestResultRecorder'
if ($LASTEXITCODE -ne 0) { throw 'PROJECT_TELEMETRY_IMPORT_FAILED' }
$phases=@(
    @{name='high-challenge'; rate=20; duration=300; sequence=2},
    @{name='low-recovery'; rate=5; duration=300; sequence=3},
    @{name='post-observation'; rate=5; duration=30; sequence=4}
)
if ($DryRun) {
    Write-Host "DRY_RUN=PASS; CONTRACT=RBAAC_S1_T1T2_DELAY_R06D; ARM=$Arm; INJECTED_HPA_SCALEUP_STABILIZATION_SECONDS=$InjectedDelaySeconds; T1_T2_BUDGET_SECONDS=$T1T2BudgetSeconds; TARGET_MIN_REPLICAS=$TargetReplicas; ORIGINAL_HPA_BEHAVIOR=SNAPSHOT_AND_RESTORE; WATCHER_MAX_SECONDS=720; CROSS_PHASE_T8=ENABLED; OUTCOME_AWARE_RECONCILIATION=ENABLED; CANONICAL_T0_T8_WATCHER=ENABLED; NO_WORKLOAD_LAUNCHED; NO_FILES_WRITTEN"
    $phases | Format-Table
    return
}
$stamp=(Get-Date).ToUniversalTime().ToString('yyyyMMddTHHmmssfffZ')
$episodeId="S1-T1T2-$Arm-MATCHED-$stamp"
$root=Join-Path $repo "data\rbaac-v1\s1-t1t2-$($Arm.ToLower())-$stamp"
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
$monitors=@();$phaseOutcomes=@();$failure=$null;$actionApplied=$false
$scenarioInjected=$false;$restorationComplete=$false
try {
    $originalBehavior=$hpa.spec.behavior
    $originalBehaviorJson=$originalBehavior | ConvertTo-Json -Depth 12 -Compress
    $scenarioPatchBody=@{spec=@{behavior=@{scaleUp=@{stabilizationWindowSeconds=$InjectedDelaySeconds}}}} | ConvertTo-Json -Depth 8 -Compress
    $scenarioPatchFile=Join-Path $root 's1-injection-patch.json'
    $utf8NoBom=New-Object Text.UTF8Encoding($false)
    [IO.File]::WriteAllText($scenarioPatchFile,$scenarioPatchBody,$utf8NoBom)
    $scenarioPatchOutput=kubectl --context net470-v3 -n net470-v3 patch hpa processing-hpa `
        --type merge --patch-file $scenarioPatchFile 2>&1 | Out-String
    if ($LASTEXITCODE -ne 0) {throw "S1_DELAY_INJECTION_FAILED: $scenarioPatchOutput"}
    $injectedHpa=kubectl --context net470-v3 -n net470-v3 get hpa processing-hpa -o json | ConvertFrom-Json
    if ([int]$injectedHpa.spec.behavior.scaleUp.stabilizationWindowSeconds -ne $InjectedDelaySeconds) {throw 'S1_DELAY_INJECTION_NOT_VERIFIED'}
    $scenarioInjected=$true
    Write-Host "S1_DELAY_INJECTED=TRUE SCALEUP_STABILIZATION_SECONDS=$InjectedDelaySeconds"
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
            '--dataset-class','RBAAC-V1-DEV','--source-version',"RBAAC-S1-T1T2-$Arm-R06D",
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
            Write-Host "ONLINE_T2T8_WATCHER_STARTED=TRUE PID=$($watcherProcess.Id) MAX_SECONDS=720 CROSS_PHASE_T8=TRUE"
        }
        if ($name -eq 'high-challenge') {
            $t1Occurred=[DateTimeOffset]::Parse([string]$metric.observed_at_utc).UtcDateTime
            $budgetDeadline=$t1Occurred.AddSeconds($T1T2BudgetSeconds)
            while (-not $load.HasExited -and -not (Test-Path -LiteralPath $actionRecord)) {
                $stageRows=@(
                    Get-Content -LiteralPath $stageEvents -ErrorAction SilentlyContinue |
                    ForEach-Object {try {$_ | ConvertFrom-Json} catch {$null}} |
                    Where-Object {$null -ne $_}
                )
                $t2Observed=@($stageRows | Where-Object {$_.boundary -eq 'T2'}).Count -gt 0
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
                if ($t2Observed -or ($now -ge $budgetDeadline -and $confirmedBreach)) {
                    $hpaNow=kubectl --context net470-v3 -n net470-v3 get hpa processing-hpa -o json | ConvertFrom-Json
                    $eligibleAt=$now.ToString('o')
                    if ($t2Observed) {
                        $decision='NO_ACTION_T2_WITHIN_BUDGET'
                    } elseif ($Arm -eq 'RBAAC') {
                        $patchBody=@{spec=@{minReplicas=$TargetReplicas;maxReplicas=5}} | ConvertTo-Json -Compress
                        $patchFile=Join-Path $root 'rbaac-t1t2-action-patch.json'
                        $utf8NoBom=New-Object Text.UTF8Encoding($false)
                        [IO.File]::WriteAllText($patchFile,$patchBody,$utf8NoBom)
                        $patchOutput=kubectl --context net470-v3 -n net470-v3 patch hpa processing-hpa `
                            --type merge --patch-file $patchFile 2>&1 | Out-String
                        if ($LASTEXITCODE -ne 0) {throw "RBAAC_T1T2_PATCH_FAILED: $patchOutput"}
                        $verify=kubectl --context net470-v3 -n net470-v3 get hpa processing-hpa -o json | ConvertFrom-Json
                        if ([int]$verify.spec.minReplicas -ne $TargetReplicas -or [int]$verify.spec.maxReplicas -ne 5) {throw 'RBAAC_T1T2_PATCH_NOT_VERIFIED'}
                        $actionApplied=$true
                        $decision='ACTION_EXECUTED_T1T2_BUDGET_EXCEEDED'
                    } else {
                        $decision='COUNTERFACTUAL_ELIGIBLE_NO_MUTATION'
                    }
                    [ordered]@{
                        schema='NET470-RBAAC-S1-T1T2-ACTION-R01'
                        qualification='FROZEN_MATCHED_SCENARIO_ACTION_RECORD'
                        episode_id=$episodeId
                        scenario='S1_T1_T2_DELAY'
                        arm=$Arm
                        decision=$decision
                        t1_t2_budget_seconds=$T1T2BudgetSeconds
                        injected_delay_seconds=$InjectedDelaySeconds
                        t2_observed_before_decision=$t2Observed
                        confirmed_online_breach=$confirmedBreach
                        eligible_at_utc=$eligibleAt
                        action_at_utc=$(if ($actionApplied) {(Get-Date).ToUniversalTime().ToString('o')} else {$null})
                        pre_state=@{
                            min_replicas=[int]$hpaNow.spec.minReplicas
                            max_replicas=[int]$hpaNow.spec.maxReplicas
                            current_replicas=[int]$hpaNow.status.currentReplicas
                            desired_replicas=[int]$hpaNow.status.desiredReplicas
                        }
                        action=@{
                            type='BOUNDED_HPA_MINIMUM_OVERRIDE'
                            target_min_replicas=$(if ($Arm -eq 'RBAAC') {$TargetReplicas} else {1})
                            target_max_replicas=5
                        }
                        restoration_required=$actionApplied
                        kubernetes_mutations_by_rbaac=$(if ($actionApplied) {1} else {0})
                    } | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $actionRecord -Encoding UTF8
                    Write-Host "RBAAC_S1_DECISION=$decision ARM=$Arm T1_T2_BUDGET_SECONDS=$T1T2BudgetSeconds"
                }
                if (-not (Test-Path -LiteralPath $actionRecord)) {Start-Sleep -Seconds 1}
                $load.Refresh()
            }
        }
        $load.WaitForExit(); $load.Refresh()
        if ($name -eq 'high-challenge' -and $scenarioInjected) {
            $clearBehaviorBody='[{"op":"remove","path":"/spec/behavior"}]'
            $clearBehaviorFile=Join-Path $root 's1-clear-injected-behavior-patch.json'
            $utf8NoBom=New-Object Text.UTF8Encoding($false)
            [IO.File]::WriteAllText($clearBehaviorFile,$clearBehaviorBody,$utf8NoBom)
            $clearOutput=kubectl --context net470-v3 -n net470-v3 patch hpa processing-hpa `
                --type json --patch-file $clearBehaviorFile 2>&1 | Out-String
            if ($LASTEXITCODE -ne 0) {throw "S1_BEHAVIOR_CLEAR_FAILED: $clearOutput"}
            $restoreBody=@{spec=@{minReplicas=1;maxReplicas=5;behavior=$originalBehavior}} | ConvertTo-Json -Depth 12 -Compress
            $restoreFile=Join-Path $root 's1-restore-patch.json'
            $utf8NoBom=New-Object Text.UTF8Encoding($false)
            [IO.File]::WriteAllText($restoreFile,$restoreBody,$utf8NoBom)
            $restoreOutput=kubectl --context net470-v3 -n net470-v3 patch hpa processing-hpa `
                --type merge --patch-file $restoreFile 2>&1 | Out-String
            if ($LASTEXITCODE -ne 0) {throw "S1_RESTORE_FAILED: $restoreOutput"}
            $restored=kubectl --context net470-v3 -n net470-v3 get hpa processing-hpa -o json | ConvertFrom-Json
            if ([int]$restored.spec.minReplicas -ne 1 -or [int]$restored.spec.maxReplicas -ne 5) {throw 'S1_RESTORE_NOT_VERIFIED'}
            $restoredBehaviorJson=$restored.spec.behavior | ConvertTo-Json -Depth 12 -Compress
            if ($restoredBehaviorJson -ne $originalBehaviorJson) {throw 'S1_ORIGINAL_BEHAVIOR_RESTORE_NOT_VERIFIED'}
            $restorationComplete=$true
            $record=Get-Content -LiteralPath $actionRecord -Raw | ConvertFrom-Json
            $record.restoration_required=$false
            $record | Add-Member -NotePropertyName restored_at_utc `
                -NotePropertyValue ((Get-Date).ToUniversalTime().ToString('o')) -Force
            $record | Add-Member -NotePropertyName restoration_verified `
                -NotePropertyValue $true -Force
            $record.kubernetes_mutations_by_rbaac=$(if ($actionApplied) {2} else {0})
            $record | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $actionRecord -Encoding UTF8
            Write-Host 'S1_CONFIGURATION_RESTORED=TRUE MIN_REPLICAS=1 MAX_REPLICAS=5'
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
    $watcherExitCode=$watcherProcess.ExitCode
    if ($null -ne $watcherExitCode -and [int]$watcherExitCode -notin @(0,3)) {
        $watcherError=Get-Content -LiteralPath $watcherStderr -Raw -ErrorAction SilentlyContinue
        throw "ONLINE_T2T8_WATCHER_FAILED: EXIT=$watcherExitCode; $watcherError"
    }
    if (-not (Test-Path -LiteralPath $watcherStatus)) {throw 'ONLINE_T2T8_WATCHER_STATUS_MISSING'}
    $watcherResult=Get-Content -LiteralPath $watcherStatus -Raw | ConvertFrom-Json
    if ($null -eq $watcherExitCode) {
        Write-Warning 'WATCHER_EXIT_CODE_UNAVAILABLE_STATUS_EVIDENCE_USED'
    }
    $observedBoundaries=@($watcherResult.observed_boundaries)
    $lastBoundary=$(if ($observedBoundaries.Count -gt 0) {$observedBoundaries[-1]} else {'NONE'})
    Write-Host "ONLINE_T0_T8_COMPLETE=$($watcherResult.complete) LAST_BOUNDARY=$lastBoundary MISSING=$(@($watcherResult.missing_boundaries) -join ',')"
    if (@($watcherResult.errors).Count -gt 0) {
        Write-Warning "ONLINE_T2T8_WATCHER_DIAGNOSTICS=$(@($watcherResult.errors) -join ' | ')"
    }
    & $python $stageAudit --events-root $root --output $auditOutput
    if ($LASTEXITCODE -ne 0) {throw 'ONLINE_T0T8_AUDIT_FAILED'}
    if ($rawJob.State -eq 'Failed' -or @(Get-ChildItem -LiteralPath $rawDir -Directory -Filter 'sample-*').Count -lt 2) {
        Receive-Job $rawJob -ErrorAction SilentlyContinue | Out-Host
        throw 'RAW_CAPTURE_INCOMPLETE'
    }
    if (-not (Test-Path -LiteralPath $actionRecord)) {
        [ordered]@{
            schema='NET470-RBAAC-S1-T1T2-ACTION-R01'
            qualification='FROZEN_MATCHED_SCENARIO_ACTION_RECORD'
            episode_id=$episodeId
            arm=$Arm
            scenario='S1_T1_T2_DELAY'
            decision='GATE_NOT_REACHED_NO_MUTATION'
            eligible_at_utc=$null
            action_at_utc=$null
            action=@{
                type='BOUNDED_HPA_MINIMUM_OVERRIDE'
                hpa='processing-hpa'
                original_min_replicas=1
                original_max_replicas=5
                target_min_replicas=$(if ($Arm -eq 'RBAAC') {$TargetReplicas} else {1})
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
    Write-Error "RECOVERY_OBSERVATION_FAILED: $failure; RUN_DIRECTORY=$root" -ErrorAction Continue
    throw
} finally {
    if ($null -ne $watcherProcess -and -not $watcherProcess.HasExited) {
        Stop-Process -Id $watcherProcess.Id -Force -ErrorAction SilentlyContinue
    }
    $finalMaxRestored=$null
    try {
        $finalHpa=kubectl --context net470-v3 -n net470-v3 get hpa processing-hpa -o json | ConvertFrom-Json
        $finalBehaviorJson=$finalHpa.spec.behavior | ConvertTo-Json -Depth 12 -Compress
        $behaviorSafe=($finalBehaviorJson -eq $originalBehaviorJson)
        $finalMaxRestored=([int]$finalHpa.spec.minReplicas -eq 1 -and [int]$finalHpa.spec.maxReplicas -eq 5 -and $behaviorSafe)
    } catch {
        $finalMaxRestored=$null
    }
    if ((Test-Path -LiteralPath $root) -and -not (Test-Path -LiteralPath $actionRecord)) {
        [ordered]@{
            schema='NET470-RBAAC-S1-T1T2-ACTION-R01'
            qualification='INCOMPLETE_PILOT_DIAGNOSTIC_RECORD_NOT_EFFICACY_PROOF'
            episode_id=$episodeId
            arm=$Arm
            scenario='S1_T1_T2_DELAY'
            decision='NO_ACTION_RECORD_BEFORE_RUN_TERMINATION'
            eligible_at_utc=$null
            action_at_utc=$null
            restoration_required=$false
            restoration_verified=$finalMaxRestored
            kubernetes_mutations_by_rbaac=0
            run_failure=$failure
        } | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $actionRecord -Encoding UTF8
    }
    if ($scenarioInjected -and -not $restorationComplete) {
        # Safety restoration is attempted even if collection or reconciliation fails.
        $safetyClearBody='[{"op":"remove","path":"/spec/behavior"}]'
        $safetyClearFile=Join-Path $root 's1-safety-clear-behavior-patch.json'
        $utf8NoBom=New-Object Text.UTF8Encoding($false)
        [IO.File]::WriteAllText($safetyClearFile,$safetyClearBody,$utf8NoBom)
        $safetyClearOutput=kubectl --context net470-v3 -n net470-v3 patch hpa processing-hpa `
            --type json --patch-file $safetyClearFile 2>&1 | Out-String
        $safetyBody=@{spec=@{minReplicas=1;maxReplicas=5;behavior=$originalBehavior}} | ConvertTo-Json -Depth 12 -Compress
        $safetyFile=Join-Path $root 's1-safety-restore-patch.json'
        $utf8NoBom=New-Object Text.UTF8Encoding($false)
        [IO.File]::WriteAllText($safetyFile,$safetyBody,$utf8NoBom)
        if ($LASTEXITCODE -eq 0) {
            $safetyOutput=kubectl --context net470-v3 -n net470-v3 patch hpa processing-hpa `
                --type merge --patch-file $safetyFile 2>&1 | Out-String
        } else {
            $safetyOutput=$safetyClearOutput
        }
        if ($LASTEXITCODE -eq 0) {
            $safetyVerify=kubectl --context net470-v3 -n net470-v3 get hpa processing-hpa -o json | ConvertFrom-Json
            $safetyBehaviorJson=$safetyVerify.spec.behavior | ConvertTo-Json -Depth 12 -Compress
            if ([int]$safetyVerify.spec.minReplicas -eq 1 -and [int]$safetyVerify.spec.maxReplicas -eq 5 -and $safetyBehaviorJson -eq $originalBehaviorJson) {
                $restorationComplete=$true
                Write-Host 'S1_SAFETY_RESTORE_VERIFIED=TRUE MIN_REPLICAS=1 MAX_REPLICAS=5'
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
