# Read-only C2 20->5->5 RPS pressure feasibility pilot. No RBAAC Kubernetes mutations.
[CmdletBinding()]
param(
    [string]$RepoRoot = (Join-Path $env:USERPROFILE 'Documents\slo-aware-kubernetes-recovery'),
    [string]$Endpoint = 'http://127.0.0.1:18001/api/v1/namespaces/net470-v3/services/http:ingestion:8000/proxy',
    [switch]$DryRun
)
$ErrorActionPreference='Stop'
$repo=[IO.Path]::GetFullPath($RepoRoot)
$rbaac=Join-Path $repo 'controllers-and-runners\rbaac-v1'
$python=Join-Path $rbaac '.venv\Scripts\python.exe'
$client=Join-Path $rbaac 'recovered-client\guide8\g8_streaming_workload_client_v2.py'
$g7=Join-Path $rbaac 'recovered-client\guide7\Invoke-G7-ServiceProxyWorkloadClient-v1.py'
$stageRecorder=Join-Path $rbaac 'r6_shadow_mode\Record-RBAAC-Stage-Event.ps1'
if (-not (Test-Path -LiteralPath $python)) { throw 'VENV_PYTHON_MISSING' }
if (-not (Test-Path -LiteralPath $client)) { throw 'GUIDE8_MISSING' }
if (-not (Test-Path -LiteralPath $g7)) { throw 'GUIDE7_MISSING' }
if (-not (Test-Path -LiteralPath $stageRecorder)) { throw 'R6_STAGE_RECORDER_MISSING' }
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
$env:PYTHONPATH="$rbaac;$(Join-Path $repo 'application')"
& $python -c 'from telemetry.run_recorders import WorkloadPhaseRecorder,RequestResultRecorder'
if ($LASTEXITCODE -ne 0) { throw 'PROJECT_TELEMETRY_IMPORT_FAILED' }
$phases=@(
    @{name='high-challenge'; rate=20; duration=180; sequence=2},
    @{name='low-recovery'; rate=5; duration=300; sequence=3},
    @{name='post-observation'; rate=5; duration=30; sequence=4}
)
if ($DryRun) {
    Write-Host 'DRY_RUN=PASS; SCENARIO=T7T8_PROCESSING_PRESSURE_R01; WORK_UNITS=50000; NO_WORKLOAD_LAUNCHED; NO_FILES_WRITTEN'
    $phases | Format-Table
    return
}
$stamp=(Get-Date).ToUniversalTime().ToString('yyyyMMddTHHmmssfffZ')
$episodeId="C2-T7T8-PRESSURE-$stamp"
$root=Join-Path $repo "data\rbaac-v1\c2-t7t8-pressure-pilot-$stamp"
if (Test-Path -LiteralPath $root) { throw 'RUN_DIRECTORY_EXISTS' }
New-Item -ItemType Directory -Path $root -ErrorAction Stop | Out-Null
$stageEvents=Join-Path $root 'canonical-stage-events.jsonl'
$rawCapture=Join-Path $PSScriptRoot 'Capture-T2T8-Raw.ps1'
if (-not (Test-Path -LiteralPath $rawCapture)) {throw 'RAW_CAPTURE_SCRIPT_MISSING'}
$rawDir=Join-Path $root 'k8s-raw'
$rawJob=$null
$monitors=@();$failure=$null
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
            '--dataset-class','RBAAC-V1-DEV','--source-version','C5R3-T7T8-PRESSURE-R01',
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
        if ([int]$result.scheduled -ne $expected -or [int]$result.completed -ne $expected -or [int]$result.failed -ne 0) {
            throw "WORKLOAD_RESULT_FAILED_${name}: $source"
        }
        Write-Host "WORKLOAD_PHASE_PASS=$name COMPLETED=$expected"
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
    if ($rawJob.State -eq 'Failed' -or @(Get-ChildItem -LiteralPath $rawDir -Directory -Filter 'sample-*').Count -lt 2) {
        Receive-Job $rawJob -ErrorAction SilentlyContinue | Out-Host
        throw 'RAW_CAPTURE_INCOMPLETE'
    }
    $reconcile=Join-Path $root 'episode-final-reconciliation.json'
    & $python -m rbaac_v1.reconcile_episode --root $root --output $reconcile
    if ($LASTEXITCODE -ne 0) {throw 'EPISODE_RECONCILIATION_FAILED'}
    Write-Host "RECOVERY_OBSERVATION=PASS RUN_DIRECTORY=$root"
} catch {
    $failure=$_.Exception.Message
    Write-Error "RECOVERY_OBSERVATION_FAILED: $failure; RUN_DIRECTORY=$root" -ErrorAction Continue
    throw
} finally {
    if ($null -ne $rawJob) {
        if ($rawJob.State -eq 'Running') {Stop-Job $rawJob -ErrorAction SilentlyContinue}
        Receive-Job $rawJob -ErrorAction SilentlyContinue | Out-Host
        Remove-Job $rawJob -Force -ErrorAction SilentlyContinue
    }
    # Observation workers only. Never mutate Kubernetes or erase evidence.
    foreach ($m in $monitors) {
        if (-not $m.process.HasExited) {
            Stop-Process -Id $m.process.Id -ErrorAction SilentlyContinue
        }
    }
    Write-Host "EVIDENCE_DIRECTORY=$root"
}
