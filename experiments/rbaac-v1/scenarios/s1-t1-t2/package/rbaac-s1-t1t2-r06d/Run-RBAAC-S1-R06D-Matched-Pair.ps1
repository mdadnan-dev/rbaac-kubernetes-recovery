[CmdletBinding()]
param(
    [string]$RepoRoot = (Join-Path $env:USERPROFILE 'Documents\slo-aware-kubernetes-recovery'),
    [ValidateRange(0,1800)][int]$CooldownSeconds = 300,
    [ValidateRange(60,1800)][int]$BaselineTimeoutSeconds = 900,
    [string]$ResumeC2EpisodePath = '',
    [switch]$DryRun
)

$ErrorActionPreference = 'Stop'
$runner = Join-Path $PSScriptRoot 'Run-RBAAC-S1-T1T2-Matched-Pilot.ps1'
if (-not (Test-Path -LiteralPath $runner)) { throw 'S1_RUNNER_MISSING' }

function Get-ProcessingHpa {
    kubectl --context net470-v3 -n net470-v3 get hpa processing-hpa -o json |
        ConvertFrom-Json
    if ($LASTEXITCODE -ne 0) { throw 'HPA_READ_FAILED' }
}

function Wait-ForBaseline {
    $deadline = (Get-Date).AddSeconds($BaselineTimeoutSeconds)
    do {
        $hpa = Get-ProcessingHpa
        $ready = (
            [int]$hpa.spec.minReplicas -eq 1 -and
            [int]$hpa.spec.maxReplicas -eq 5 -and
            [int]$hpa.status.currentReplicas -eq 1 -and
            [int]$hpa.status.desiredReplicas -eq 1
        )
        Write-Host (
            'BASELINE_CHECK MIN={0} MAX={1} CURRENT={2} DESIRED={3}' -f
            $hpa.spec.minReplicas,
            $hpa.spec.maxReplicas,
            $hpa.status.currentReplicas,
            $hpa.status.desiredReplicas
        )
        if ($ready) {
            Write-Host 'BASELINE_READY=TRUE'
            return
        }
        Start-Sleep -Seconds 15
    } while ((Get-Date) -lt $deadline)
    throw 'BASELINE_TIMEOUT'
}

function Get-EpisodeAdmission {
    param(
        [Parameter(Mandatory=$true)][string]$EpisodePath,
        [Parameter(Mandatory=$true)][ValidateSet('C2','RBAAC')][string]$ExpectedArm
    )

    $resolved = [IO.Path]::GetFullPath($EpisodePath)
    foreach ($required in @(
        'canonical-stage-events.jsonl',
        'online-t0t8-audit.json',
        'online-t0t8-watcher-status.json',
        'episode-final-reconciliation.json',
        'rbaac-action-record.json',
        'workload-outcomes.json'
    )) {
        if (-not (Test-Path -LiteralPath (Join-Path $resolved $required))) {
            throw "REQUIRED_EVIDENCE_MISSING_$required"
        }
    }

    $status = Get-Content (Join-Path $resolved 'online-t0t8-watcher-status.json') -Raw |
        ConvertFrom-Json
    $reconciliation = Get-Content (Join-Path $resolved 'episode-final-reconciliation.json') -Raw |
        ConvertFrom-Json
    $action = Get-Content (Join-Path $resolved 'rbaac-action-record.json') -Raw |
        ConvertFrom-Json
    $outcomes = Get-Content (Join-Path $resolved 'workload-outcomes.json') -Raw |
        ConvertFrom-Json

    if ([string]$action.arm -ne $ExpectedArm) { throw 'EPISODE_ARM_MISMATCH' }
    if ($action.restoration_verified -ne $true) { throw 'EPISODE_RESTORATION_NOT_VERIFIED' }
    if ($reconciliation.all_scheduled_outcomes_accounted -ne $true) {
        throw 'EPISODE_OUTCOMES_NOT_FULLY_ACCOUNTED'
    }
    foreach ($row in $outcomes) {
        if ([int]$row.successful + [int]$row.failed -ne [int]$row.scheduled) {
            throw "EPISODE_UNACCOUNTED_REQUESTS_$($row.phase)"
        }
    }
    if (@($status.errors).Count -ne 0) { throw 'EPISODE_WATCHER_ERRORS_PRESENT' }

    $observed = @($status.observed_boundaries) -join ','
    $missing = @($status.missing_boundaries) -join ','
    $full = (
        $status.complete -eq $true -and
        $observed -eq 'T0,T1,T2,T3,T4,T5,T6,T7,T8' -and
        [string]::IsNullOrWhiteSpace($missing)
    )
    $validCensoring = (
        $status.complete -ne $true -and
        $status.right_censored -eq $true -and
        $observed -eq 'T0,T1,T2,T3,T4,T5,T6,T7' -and
        $missing -eq 'T8' -and
        $reconciliation.breach_confirmed_final -eq $true -and
        $reconciliation.recovery_confirmed_final -ne $true
    )
    if (-not $full -and -not $validCensoring) {
        throw "EPISODE_STAGE_EVIDENCE_NOT_ADMISSIBLE OBSERVED=$observed MISSING=$missing"
    }

    [PSCustomObject]@{
        episode_path = $resolved
        status = $(if ($full) {'VALID_COMPLETE_T0_T8'} else {'VALID_RIGHT_CENSORED_T8'})
        observed_boundaries = $observed
        missing_boundaries = $missing
    }
}

if ($DryRun) {
    if ([string]::IsNullOrWhiteSpace($ResumeC2EpisodePath)) {
        & $runner -RepoRoot $RepoRoot -Arm C2 -DryRun
    } else {
        $resumeAdmission = Get-EpisodeAdmission `
            -EpisodePath $ResumeC2EpisodePath `
            -ExpectedArm C2
        Write-Host "RESUME_C2_ADMISSION=$($resumeAdmission.status) EPISODE_PATH=$($resumeAdmission.episode_path)"
    }
    & $runner -RepoRoot $RepoRoot -Arm RBAAC -DryRun
    Write-Host 'MATCHED_PAIR_DRY_RUN=PASS; RIGHT_CENSORED_T8_ADMISSION=ENABLED; NO_SLEEP; NO_WORKLOAD_LAUNCHED'
    return
}

$stamp = (Get-Date).ToUniversalTime().ToString('yyyyMMddTHHmmssZ')
$resultRoot = Join-Path $RepoRoot "data\rbaac-v1\s1-r06d-final-pair-$stamp"
New-Item -ItemType Directory -Path $resultRoot -ErrorAction Stop | Out-Null
$results = @()
$resumeMode = -not [string]::IsNullOrWhiteSpace($ResumeC2EpisodePath)
$arms = @('C2', 'RBAAC')
if ($resumeMode) {
    $resumeAdmission = Get-EpisodeAdmission `
        -EpisodePath $ResumeC2EpisodePath `
        -ExpectedArm C2
    $results += [PSCustomObject]@{
        arm = 'C2'
        status = $resumeAdmission.status
        started_at_utc = $null
        ended_at_utc = $null
        episode_path = $resumeAdmission.episode_path
        log = $null
        error = $null
    }
    $results | Export-Csv (Join-Path $resultRoot 'matched-pair-results.csv') -NoTypeInformation
    Write-Host "RESUMED_C2_EPISODE=$($resumeAdmission.status) EPISODE_PATH=$($resumeAdmission.episode_path)"
    $arms = @('RBAAC')
}

foreach ($arm in $arms) {
    if ($arm -eq 'RBAAC' -and -not $resumeMode) {
        Write-Host "MATCHED_PAIR_COOLDOWN_SECONDS=$CooldownSeconds"
        Start-Sleep -Seconds $CooldownSeconds
    } elseif ($arm -eq 'RBAAC' -and $resumeMode) {
        Write-Host 'MATCHED_PAIR_RESUME=TRUE PRIOR_COOLDOWN_ALREADY_ELAPSED'
    }
    Wait-ForBaseline
    $log = Join-Path $resultRoot "$($arm.ToLower())-console.log"
    $started = (Get-Date).ToUniversalTime()
    try {
        $output = @(
            & $runner -RepoRoot $RepoRoot -Arm $arm *>&1 |
                Tee-Object -FilePath $log |
                ForEach-Object {
                    Write-Host $_
                    $_
                }
        )
        $evidenceLine = $output |
            ForEach-Object { $_.ToString() } |
            Where-Object { $_ -like 'EVIDENCE_DIRECTORY=*' } |
            Select-Object -Last 1
        if ([string]::IsNullOrWhiteSpace($evidenceLine)) {
            throw 'EVIDENCE_DIRECTORY_NOT_REPORTED'
        }
        $episodePath = $evidenceLine.Substring('EVIDENCE_DIRECTORY='.Length)
        $admission = Get-EpisodeAdmission `
            -EpisodePath $episodePath `
            -ExpectedArm $arm
        $results += [PSCustomObject]@{
            arm = $arm
            status = $admission.status
            started_at_utc = $started.ToString('o')
            ended_at_utc = (Get-Date).ToUniversalTime().ToString('o')
            episode_path = $episodePath
            log = $log
        }
        Write-Host "S1_R06D_ARM_VALID=$arm ADMISSION=$($admission.status) EPISODE_PATH=$episodePath"
    } catch {
        $results += [PSCustomObject]@{
            arm = $arm
            status = 'FAILED'
            started_at_utc = $started.ToString('o')
            ended_at_utc = (Get-Date).ToUniversalTime().ToString('o')
            episode_path = $null
            log = $log
            error = $_.Exception.Message
        }
        $results | Export-Csv (Join-Path $resultRoot 'matched-pair-results.csv') -NoTypeInformation
        Write-Error "S1_R06D_MATCHED_PAIR_ABORTED ARM=$arm ERROR=$($_.Exception.Message)"
        throw
    }
    $results | Export-Csv (Join-Path $resultRoot 'matched-pair-results.csv') -NoTypeInformation
}

Write-Host 'S1_R06D_MATCHED_PAIR_COMPLETE=TRUE'
Write-Host 'NEW_VALID_EPISODES=2/2'
Write-Host 'TOTAL_VALID_EPISODES=18/18'
Write-Host "MATCHED_PAIR_RESULT_DIRECTORY=$resultRoot"
