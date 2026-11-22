# Resumable matched-block automation for the frozen NET470 RBAAC experiments.
[CmdletBinding()]
param(
    [string]$RepoRoot = (Join-Path $env:USERPROFILE 'Documents\slo-aware-kubernetes-recovery'),
    [string]$PublicationRepo = (Join-Path $env:USERPROFILE 'Documents\NET470-RBAAC-Publication'),
    [string]$SeriesRoot,
    [ValidateRange(1,20)][int]$TargetBlocksPerScenario = 6,
    [ValidateRange(0,10)][int]$RetryCount = 2,
    [ValidateRange(0,1800)][int]$CooldownSeconds = 300,
    [ValidateRange(60,1800)][int]$BaselineTimeoutSeconds = 600,
    [int]$RandomSeed = 47036,
    [switch]$FreshCampaign,
    [switch]$DryRun,
    [switch]$SkipPackageDryRuns
)
$ErrorActionPreference = 'Stop'

$repo = [IO.Path]::GetFullPath($RepoRoot)
$publication = [IO.Path]::GetFullPath($PublicationRepo)
$tool = Join-Path $PSScriptRoot 'replication_tools.py'
$python = Join-Path $repo 'controllers-and-runners\rbaac-v1\.venv\Scripts\python.exe'
$context = 'net470-v3'
$namespace = 'net470-v3'
$healthUri = 'http://127.0.0.1:18001/api/v1/namespaces/net470-v3/services/http:ingestion:8000/proxy/health/ready'

$runnerMap = [ordered]@{
    S1_T1_T2 = 'experiments\rbaac-v1\scenarios\s1-t1-t2\package\rbaac-s1-t1t2-r06d\Run-RBAAC-S1-T1T2-Matched-Pilot.ps1'
    S2_T3_T6 = 'experiments\rbaac-v1\scenarios\s2-t3-t6\package\Run-RBAAC-S2-T3T6-Matched-Pilot.ps1'
    S3_T6_T7 = 'experiments\rbaac-v1\scenarios\s3-t6-t7\package\rbaac-s3-t6t7-r08\Run-RBAAC-S3-T6T7-Matched-Pilot.ps1'
    S4_T7_T8 = 'experiments\rbaac-v1\scenarios\s4-t7-t8\package\rbaac-s4-t7t8-r09b\Run-RBAAC-S4-T7T8-Matched-Pilot.ps1'
    S5_CAPACITY = 'experiments\rbaac-v1\scenarios\s5-capacity-exhausted\package\rbaac-s5-capacity-r10a\Run-RBAAC-S5-Capacity-Exhausted-Matched-Pilot.ps1'
    S6_NO_ACTION = 'experiments\rbaac-v1\scenarios\s6-no-action\package\Run-RBAAC-S6-No-Action-Matched-Pilot-R11B.ps1'
}
$existingBlocks = [ordered]@{
    S1_T1_T2 = 2
    S2_T3_T6 = 1
    S3_T6_T7 = 2
    S4_T7_T8 = 2
    S5_CAPACITY = 1
    S6_NO_ACTION = 1
}

function Resolve-Runner([string]$Scenario) {
    $relative = $runnerMap[$Scenario]
    foreach ($root in @($publication, $repo)) {
        $candidate = Join-Path $root $relative
        if (Test-Path -LiteralPath $candidate) { return [IO.Path]::GetFullPath($candidate) }
    }
    throw "RUNNER_NOT_FOUND: $Scenario expected under PublicationRepo or RepoRoot: $relative"
}

function Test-HealthReady {
    try {
        $health = Invoke-RestMethod -Uri $healthUri -TimeoutSec 10
        return $health.status -eq 'ready'
    } catch { return $false }
}

function Ensure-KubectlProxy([string]$OutputRoot) {
    if (Test-HealthReady) {
        Write-Host 'KUBECTL_PROXY=REUSED PORT=18001'
        return
    }
    $stdout = Join-Path $OutputRoot 'kubectl-proxy.stdout.txt'
    $stderr = Join-Path $OutputRoot 'kubectl-proxy.stderr.txt'
    $process = Start-Process -FilePath 'kubectl' `
        -ArgumentList @('--context',$context,'proxy','--port=18001') `
        -RedirectStandardOutput $stdout -RedirectStandardError $stderr -PassThru
    $deadline = (Get-Date).AddSeconds(45)
    while ((Get-Date) -lt $deadline) {
        if (Test-HealthReady) {
            Set-Content -LiteralPath (Join-Path $OutputRoot 'kubectl-proxy.pid') -Value $process.Id -Encoding ASCII
            Write-Host "KUBECTL_PROXY=STARTED PID=$($process.Id) PORT=18001"
            return
        }
        if ($process.HasExited) {
            $details = if (Test-Path $stderr) { Get-Content $stderr -Raw } else { '' }
            throw "KUBECTL_PROXY_EXITED: $details"
        }
        Start-Sleep -Seconds 2
    }
    throw 'KUBECTL_PROXY_HEALTH_TIMEOUT'
}

function Get-BaselineState {
    $hpaText = kubectl --context $context -n $namespace get hpa processing-hpa -o json 2>&1 | Out-String
    if ($LASTEXITCODE -ne 0) { throw "HPA_QUERY_FAILED: $hpaText" }
    $deploymentText = kubectl --context $context -n $namespace get deployment processing -o json 2>&1 | Out-String
    if ($LASTEXITCODE -ne 0) { throw "DEPLOYMENT_QUERY_FAILED: $deploymentText" }
    $serviceText = kubectl --context $context -n $namespace get service processing -o json 2>&1 | Out-String
    if ($LASTEXITCODE -ne 0) { throw "SERVICE_QUERY_FAILED: $serviceText" }
    $hpa = $hpaText | ConvertFrom-Json
    $deployment = $deploymentText | ConvertFrom-Json
    $service = $serviceText | ConvertFrom-Json
    $delayContainers = @($deployment.spec.template.spec.initContainers | Where-Object { $_.name -eq 'rbaac-s2-provisioning-delay' }).Count
    $scenarioAnnotation = $deployment.spec.template.metadata.annotations.'rbaac.net470/scenario'
    $templateGate = $deployment.spec.template.metadata.labels.'rbaac.net470/traffic-active'
    $selectorGate = $service.spec.selector.'rbaac.net470/traffic-active'
    $quota = kubectl --context $context -n $namespace get resourcequota rbaac-s5-capacity-limit --ignore-not-found=true -o name 2>&1 | Out-String
    if ($LASTEXITCODE -ne 0) { throw "QUOTA_QUERY_FAILED: $quota" }
    [PSCustomObject]@{
        ready = (Test-HealthReady)
        min = [int]$hpa.spec.minReplicas
        max = [int]$hpa.spec.maxReplicas
        current = [int]$hpa.status.currentReplicas
        desired = [int]$hpa.status.desiredReplicas
        delay_containers = $delayContainers
        scenario_annotation = -not [string]::IsNullOrWhiteSpace([string]$scenarioAnnotation)
        template_gate = -not [string]::IsNullOrWhiteSpace([string]$templateGate)
        selector_gate = -not [string]::IsNullOrWhiteSpace([string]$selectorGate)
        quota_present = -not [string]::IsNullOrWhiteSpace($quota)
    }
}

function Test-BaselineState($State) {
    return (
        $State.ready -and $State.min -eq 1 -and $State.max -eq 5 -and
        $State.current -eq 1 -and $State.desired -eq 1 -and
        $State.delay_containers -eq 0 -and -not $State.scenario_annotation -and
        -not $State.template_gate -and -not $State.selector_gate -and
        -not $State.quota_present
    )
}

function Wait-CleanBaseline {
    $deadline = (Get-Date).AddSeconds($BaselineTimeoutSeconds)
    do {
        $state = Get-BaselineState
        Write-Host ("BASELINE_CHECK READY={0} MIN={1} MAX={2} CURRENT={3} DESIRED={4} DELAY_INIT={5} ANNOTATION={6} TEMPLATE_GATE={7} SELECTOR_GATE={8} QUOTA={9}" -f `
            $state.ready,$state.min,$state.max,$state.current,$state.desired,$state.delay_containers,$state.scenario_annotation,$state.template_gate,$state.selector_gate,$state.quota_present)
        if (Test-BaselineState $state) {
            Write-Host 'BASELINE_READY=TRUE'
            return
        }
        Start-Sleep -Seconds 15
    } while ((Get-Date) -lt $deadline)
    throw 'BASELINE_CONTAMINATED_TIMEOUT_NO_AUTOMATIC_REPAIR_PERFORMED'
}

function Save-SeriesResults([object[]]$Rows, [string]$Path) {
    $temporary = "$Path.tmp"
    $Rows | Export-Csv -LiteralPath $temporary -NoTypeInformation -Encoding UTF8
    Move-Item -LiteralPath $temporary -Destination $Path -Force
}

function New-Schedule {
    $pairs = @()
    foreach ($scenario in $runnerMap.Keys) {
        $first = if ($FreshCampaign) { 1 } else { [int]$existingBlocks[$scenario] + 1 }
        if ($first -le $TargetBlocksPerScenario) {
            foreach ($block in $first..$TargetBlocksPerScenario) {
                $pairs += [PSCustomObject]@{scenario=$scenario;block=$block}
            }
        }
    }
    $random = [Random]::new($RandomSeed)
    for ($index = $pairs.Count - 1; $index -gt 0; $index--) {
        $swap = $random.Next($index + 1)
        $temporary = $pairs[$index]; $pairs[$index] = $pairs[$swap]; $pairs[$swap] = $temporary
    }
    $rows = @(); $sequence = 1
    foreach ($pair in $pairs) {
        foreach ($arm in @('C2','RBAAC')) {
            $rows += [PSCustomObject]@{
                sequence=$sequence; scenario=$pair.scenario; block=$pair.block; arm=$arm
                status='PENDING'; attempts=0; episode_path=''; runner_exit=''; log=''
                validator_receipt=''; started_at_utc=''; ended_at_utc=''; error=''
            }
            $sequence++
        }
    }
    return @($rows)
}

function Invoke-Runner([string]$Runner, [string]$Scenario, [string]$Arm, [string]$LogPath, [switch]$RunnerDryRun) {
    $arguments = @('-NoProfile','-ExecutionPolicy','Bypass','-File',$Runner,'-RepoRoot',$repo,'-Arm',$Arm)
    if ($RunnerDryRun) { $arguments += '-DryRun' }
    & powershell.exe @arguments 2>&1 | Tee-Object -FilePath $LogPath | ForEach-Object { Write-Host $_ }
    return $LASTEXITCODE
}

if (-not (Test-Path -LiteralPath $repo)) { throw "REPO_ROOT_NOT_FOUND: $repo" }
if (-not (Test-Path -LiteralPath $publication)) { throw "PUBLICATION_REPO_NOT_FOUND: $publication" }
if (-not (Test-Path -LiteralPath $python)) { throw "RBAAC_VENV_PYTHON_NOT_FOUND: $python" }
if (-not (Test-Path -LiteralPath $tool)) { throw "REPLICATION_TOOL_NOT_FOUND: $tool" }
if ((kubectl config current-context).Trim() -ne $context) { throw 'INCORRECT_KUBERNETES_CONTEXT' }
$resolvedRunners = @{}
foreach ($scenario in $runnerMap.Keys) { $resolvedRunners[$scenario] = Resolve-Runner $scenario }

if ($DryRun) {
    $preview = New-Schedule
    Write-Host "SERIES_DRY_RUN=START TARGET_BLOCKS_PER_SCENARIO=$TargetBlocksPerScenario NEW_MATCHED_BLOCKS=$($preview.Count / 2) NEW_EPISODES=$($preview.Count) FRESH_CAMPAIGN=$([bool]$FreshCampaign)"
    $preview | Group-Object scenario | ForEach-Object { Write-Host "SCENARIO=$($_.Name) NEW_BLOCKS=$($_.Count / 2)" }
    if (-not $SkipPackageDryRuns) {
        $dryRoot = Join-Path $env:TEMP "rbaac-r18-dryrun-$PID"
        New-Item -ItemType Directory -Path $dryRoot -Force | Out-Null
        Ensure-KubectlProxy $dryRoot
        Wait-CleanBaseline
        foreach ($scenario in $runnerMap.Keys) {
            foreach ($arm in @('C2','RBAAC')) {
                $log = Join-Path $dryRoot "$scenario-$arm.log"
                $exitCode = Invoke-Runner -Runner $resolvedRunners[$scenario] -Scenario $scenario -Arm $arm -LogPath $log -RunnerDryRun
                if ($exitCode -ne 0) { throw "PACKAGE_DRY_RUN_FAILED: $scenario $arm EXIT=$exitCode LOG=$log" }
            }
        }
    }
    Write-Host 'SERIES_DRY_RUN=PASS NO_WORKLOAD_LAUNCHED NO_EXPERIMENT_FILES_WRITTEN'
    return
}

if ([string]::IsNullOrWhiteSpace($SeriesRoot)) {
    $stamp = (Get-Date).ToUniversalTime().ToString('yyyyMMddTHHmmssZ')
    $SeriesRoot = Join-Path $repo "analysis\rbaac-replication-series-$stamp"
}
$series = [IO.Path]::GetFullPath($SeriesRoot)
New-Item -ItemType Directory -Path $series -Force | Out-Null
$logs = Join-Path $series 'logs'; $receipts = Join-Path $series 'receipts'
New-Item -ItemType Directory -Path $logs,$receipts -Force | Out-Null
$lockPath = Join-Path $series 'series.lock.json'
if (Test-Path -LiteralPath $lockPath) {
    $oldLock = Get-Content $lockPath -Raw | ConvertFrom-Json
    $oldProcess = Get-Process -Id ([int]$oldLock.pid) -ErrorAction SilentlyContinue
    if ($null -ne $oldProcess) { throw "SERIES_ALREADY_RUNNING PID=$($oldLock.pid)" }
    Move-Item $lockPath (Join-Path $series "stale-lock-$($oldLock.pid).json") -Force
}
@{pid=$PID;started_at_utc=(Get-Date).ToUniversalTime().ToString('o')} | ConvertTo-Json | Set-Content $lockPath -Encoding UTF8

try {
    Ensure-KubectlProxy $series
    Wait-CleanBaseline
    $resultsPath = Join-Path $series 'series-results.csv'
    if (Test-Path -LiteralPath $resultsPath) {
        $results = @(Import-Csv -LiteralPath $resultsPath)
        Write-Host "SERIES_RESUME=TRUE ROWS=$($results.Count)"
    } else {
        $results = New-Schedule
        Save-SeriesResults $results $resultsPath
        @{schema='NET470-RBAAC-36-BLOCK-SCHEDULE-R18';random_seed=$RandomSeed;target_blocks_per_scenario=$TargetBlocksPerScenario;fresh_campaign=[bool]$FreshCampaign;created_at_utc=(Get-Date).ToUniversalTime().ToString('o')} |
            ConvertTo-Json | Set-Content (Join-Path $series 'series-contract.json') -Encoding UTF8
    }
    $stopFile = Join-Path $series 'STOP.REQUESTED'
    foreach ($row in $results) {
        if ($row.status -like 'VALID*') { continue }
        if (Test-Path -LiteralPath $stopFile) {
            Write-Warning "GRACEFUL_STOP_REQUESTED FILE=$stopFile"
            break
        }
        Wait-CleanBaseline
        $accepted = $false
        $lastError = ''
        $firstAttempt = [int]$row.attempts + 1
        $lastAttempt = [int]$row.attempts + $RetryCount + 1
        foreach ($attempt in $firstAttempt..$lastAttempt) {
            $row.attempts = $attempt
            $row.started_at_utc = (Get-Date).ToUniversalTime().ToString('o')
            $log = Join-Path $logs ("{0:D3}-{1}-B{2}-{3}-attempt{4}.log" -f [int]$row.sequence,$row.scenario,[int]$row.block,$row.arm,$attempt)
            $row.log = $log
            Write-Host "ARM_START SEQUENCE=$($row.sequence) SCENARIO=$($row.scenario) BLOCK=$($row.block) ARM=$($row.arm) ATTEMPT=$attempt"
            $exitCode = Invoke-Runner -Runner $resolvedRunners[$row.scenario] -Scenario $row.scenario -Arm $row.arm -LogPath $log
            $row.runner_exit = $exitCode
            $matches = @(Select-String -LiteralPath $log -Pattern '^EVIDENCE_DIRECTORY=(.+)$')
            $episodePath = ''
            if ($matches.Count -gt 0) { $episodePath = $matches[-1].Matches[0].Groups[1].Value.Trim() }
            $row.episode_path = $episodePath
            $receipt = Join-Path $receipts ("{0}-{1}-B{2}-{3}.json" -f $row.sequence,$row.scenario,[int]$row.block,$row.arm)
            $row.validator_receipt = $receipt
            if ([string]::IsNullOrWhiteSpace($episodePath) -or -not (Test-Path -LiteralPath $episodePath)) {
                $lastError = "EVIDENCE_DIRECTORY_NOT_FOUND EXIT=$exitCode"
            } else {
                & $python $tool validate --episode $episodePath --scenario $row.scenario --arm $row.arm --block $row.block --receipt $receipt
                $validatorExit = $LASTEXITCODE
                if ($validatorExit -eq 0) {
                    $accepted = $true
                    $row.status = if ($exitCode -eq 0) { 'VALID' } else { 'VALID_EXIT_NONZERO' }
                    $row.error = ''
                    Write-Host "ARM_ADMITTED=TRUE STATUS=$($row.status) EPISODE=$episodePath"
                    break
                }
                $lastError = "EVIDENCE_INVALID VALIDATOR_EXIT=$validatorExit RUNNER_EXIT=$exitCode RECEIPT=$receipt"
            }
            $row.status = 'RETRY_PENDING'; $row.error = $lastError
            $row.ended_at_utc = (Get-Date).ToUniversalTime().ToString('o')
            Save-SeriesResults $results $resultsPath
            Write-Warning "ARM_ATTEMPT_INVALID: $lastError"
            if ($attempt -lt $lastAttempt) {
                if ($CooldownSeconds -gt 0) { Write-Host "RETRY_COOLDOWN_SECONDS=$CooldownSeconds"; Start-Sleep -Seconds $CooldownSeconds }
                Wait-CleanBaseline
            }
        }
        $row.ended_at_utc = (Get-Date).ToUniversalTime().ToString('o')
        if (-not $accepted) { $row.status = 'FAILED'; $row.error = $lastError }
        Save-SeriesResults $results $resultsPath
        & $python $tool summarize --receipts $receipts --output $series
        if ($LASTEXITCODE -ne 0) { throw 'CONTINUOUS_SUMMARY_FAILED' }
        if (-not $accepted) {
            throw "SERIES_STOPPED_AFTER_RETRIES SCENARIO=$($row.scenario) BLOCK=$($row.block) ARM=$($row.arm) ERROR=$lastError"
        }
        if ($CooldownSeconds -gt 0) { Write-Host "MATCHED_SERIES_COOLDOWN_SECONDS=$CooldownSeconds"; Start-Sleep -Seconds $CooldownSeconds }
    }
    & $python $tool summarize --receipts $receipts --output $series
    $remaining = @($results | Where-Object { $_.status -notlike 'VALID*' }).Count
    if ($remaining -eq 0) { Write-Host "RBAAC_REPLICATION_SERIES=COMPLETE OUTPUT=$series" }
    else { Write-Host "RBAAC_REPLICATION_SERIES=PAUSED REMAINING_ARMS=$remaining OUTPUT=$series" }
} finally {
    if (Test-Path -LiteralPath $lockPath) { Remove-Item -LiteralPath $lockPath -Force }
}
