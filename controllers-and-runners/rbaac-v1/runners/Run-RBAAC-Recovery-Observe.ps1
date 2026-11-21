# Unattended observation-only 25->5->5 RPS pilot. No RBAAC Kubernetes mutations.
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
if (-not (Test-Path -LiteralPath $python)) { throw 'VENV_PYTHON_MISSING' }
if (-not (Test-Path -LiteralPath $client)) { throw 'GUIDE8_MISSING' }
if (-not (Test-Path -LiteralPath $g7)) { throw 'GUIDE7_MISSING' }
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
$cpu=@($hpa.spec.metrics | Where-Object { $_.type -eq 'Resource' -and $_.resource.name -eq 'cpu' })
if ($cpu.Count -ne 1 -or [int]$cpu[0].resource.target.averageUtilization -ne 55) {throw 'HPA_CPU_TARGET_CHANGED'}
$env:PYTHONPATH="$rbaac;$(Join-Path $repo 'application')"
& $python -c 'from telemetry.run_recorders import WorkloadPhaseRecorder,RequestResultRecorder'
if ($LASTEXITCODE -ne 0) { throw 'PROJECT_TELEMETRY_IMPORT_FAILED' }
$phases=@(
    @{name='high-challenge'; rate=25; duration=180; sequence=2},
    @{name='low-recovery'; rate=5; duration=300; sequence=3},
    @{name='post-observation'; rate=5; duration=30; sequence=4}
)
if ($DryRun) { Write-Host 'DRY_RUN=PASS; NO_WORKLOAD_LAUNCHED; NO_FILES_WRITTEN'; $phases | Format-Table; return }
$stamp=(Get-Date).ToUniversalTime().ToString('yyyyMMddTHHmmssfffZ')
$episodeId="RBAAC-REC-$stamp"
$root=Join-Path $repo "data\rbaac-v1\recovery-pilot-$stamp"
if (Test-Path -LiteralPath $root) { throw 'RUN_DIRECTORY_EXISTS' }
New-Item -ItemType Directory -Path $root -ErrorAction Stop | Out-Null
$monitors=@();$failure=$null
try {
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
            '--concurrency','64','--work-units','25000','--timeout-seconds','30',
            '--out',(Join-Path $workload "$name.csv"),'--telemetry-root',$telemetry,
            '--dataset-class','RBAAC-V1-DEV','--source-version','RBAAC-V1-REC-OBS-R01',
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
        $load.WaitForExit(); $load.Refresh()
        $stdErr=Get-Content (Join-Path $logs 'workload.stderr.txt') -Raw
        if ($stdErr.Trim()) {throw "WORKLOAD_STDERR_${name}: $stdErr"}
        $source=Get-Content (Join-Path $logs 'workload.stdout.txt') -Raw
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
        $sumPath=Join-Path $m.phaseRoot 'observation\summary.json'
        if (-not (Test-Path -LiteralPath $sumPath)) {throw "MONITOR_SUMMARY_MISSING_$($m.name)"}
        $sum=Get-Content $sumPath -Raw | ConvertFrom-Json
        if ($sum.status -ne 'COMPLETE_FINAL_COVERAGE' -or $sum.request_records_first_seen -ne ($m.rate*$m.duration) -or @($sum.collector_errors).Count -ne 0) {
            throw "MONITOR_FINAL_COVERAGE_FAILED_$($m.name): $(Get-Content $sumPath -Raw)"
        }
        Write-Host "MONITOR_PHASE_PASS=$($m.name) FIRST_SEEN=$($sum.request_records_first_seen)"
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
    # Observation workers only. Never mutate Kubernetes or erase evidence.
    foreach ($m in $monitors) {
        if (-not $m.process.HasExited) {
            Stop-Process -Id $m.process.Id -ErrorAction SilentlyContinue
        }
    }
    Write-Host "EVIDENCE_DIRECTORY=$root"
}
