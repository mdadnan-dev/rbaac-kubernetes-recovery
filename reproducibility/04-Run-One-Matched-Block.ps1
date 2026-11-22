[CmdletBinding()]
param(
    [string]$RepoRoot = (Split-Path $PSScriptRoot -Parent),
    [ValidateSet('S1_T1_T2','S2_T3_T6','S3_T6_T7','S4_T7_T8','S5_CAPACITY','S6_NO_ACTION')]
    [string]$Scenario = 'S6_NO_ACTION',
    [ValidateRange(0,1800)][int]$CooldownSeconds = 300,
    [switch]$Execute,
    [string]$Confirmation = ''
)

$ErrorActionPreference = 'Stop'
$repo = [IO.Path]::GetFullPath($RepoRoot)
$runnerMap = [ordered]@{
    S1_T1_T2 = 'experiments\rbaac-v1\scenarios\s1-t1-t2\package\rbaac-s1-t1t2-r06d\Run-RBAAC-S1-T1T2-Matched-Pilot.ps1'
    S2_T3_T6 = 'experiments\rbaac-v1\scenarios\s2-t3-t6\package\Run-RBAAC-S2-T3T6-Matched-Pilot.ps1'
    S3_T6_T7 = 'experiments\rbaac-v1\scenarios\s3-t6-t7\package\rbaac-s3-t6t7-r08\Run-RBAAC-S3-T6T7-Matched-Pilot.ps1'
    S4_T7_T8 = 'experiments\rbaac-v1\scenarios\s4-t7-t8\package\rbaac-s4-t7t8-r09b\Run-RBAAC-S4-T7T8-Matched-Pilot.ps1'
    S5_CAPACITY = 'experiments\rbaac-v1\scenarios\s5-capacity-exhausted\package\rbaac-s5-capacity-r10a\Run-RBAAC-S5-Capacity-Exhausted-Matched-Pilot.ps1'
    S6_NO_ACTION = 'experiments\rbaac-v1\scenarios\s6-no-action\package\Run-RBAAC-S6-No-Action-Matched-Pilot-R11B.ps1'
}

$runner = Join-Path $repo $runnerMap[$Scenario]
$python = Join-Path $repo 'controllers-and-runners\rbaac-v1\.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $runner)) { throw "SCENARIO_RUNNER_NOT_FOUND: $runner" }
if (-not (Test-Path -LiteralPath $python)) { throw "RBAAC_PYTHON_NOT_FOUND: $python; run 01-Setup-Python.ps1 -Execute" }

$shell = Get-Command powershell.exe -ErrorAction SilentlyContinue
if ($null -eq $shell) { $shell = Get-Command pwsh -ErrorAction SilentlyContinue }
if ($null -eq $shell) { throw 'POWERSHELL_CHILD_PROCESS_NOT_FOUND' }

Write-Host "SCENARIO=$Scenario"
Write-Host "RUNNER=$runner"
Write-Host 'ARM_ORDER=C2,RBAAC'
Write-Host "COOLDOWN_SECONDS=$CooldownSeconds"

foreach ($arm in @('C2','RBAAC')) {
    & $shell.Source -NoProfile -File $runner -RepoRoot $repo -Arm $arm -DryRun
    if ($LASTEXITCODE -ne 0) { throw "SCENARIO_DRY_RUN_FAILED: $Scenario $arm EXIT=$LASTEXITCODE" }
}
Write-Host 'MATCHED_BLOCK_PREFLIGHT=PASS'

if (-not $Execute) {
    Write-Host 'MATCHED_BLOCK_EXECUTION_PERFORMED=FALSE'
    Write-Host 'KUBERNETES_MUTATIONS=0'
    Write-Host 'NEXT=RERUN_WITH_EXECUTE_AND_CONFIRMATION'
    return
}
if ($Confirmation -ne 'RUN_ONE_MATCHED_BLOCK') {
    throw 'CONFIRMATION_REQUIRED: -Confirmation RUN_ONE_MATCHED_BLOCK'
}

$outputs = @()
foreach ($arm in @('C2','RBAAC')) {
    Write-Host "MATCHED_BLOCK_ARM_START=$arm"
    $text = & $shell.Source -NoProfile -File $runner -RepoRoot $repo -Arm $arm 2>&1 |
        Tee-Object -Variable armOutput
    $text | ForEach-Object { Write-Host $_ }
    if ($LASTEXITCODE -ne 0) { throw "MATCHED_BLOCK_ARM_FAILED: $Scenario $arm EXIT=$LASTEXITCODE" }
    $evidence = @($armOutput | Select-String '^EVIDENCE_DIRECTORY=(.+)$')
    if ($evidence.Count -eq 0) { throw "EVIDENCE_DIRECTORY_NOT_REPORTED: $Scenario $arm" }
    $outputs += [PSCustomObject]@{
        scenario = $Scenario
        arm = $arm
        evidence_directory = $evidence[-1].Matches[0].Groups[1].Value.Trim()
    }
    if ($arm -eq 'C2' -and $CooldownSeconds -gt 0) {
        Write-Host "MATCHED_PAIR_COOLDOWN_SECONDS=$CooldownSeconds"
        Start-Sleep -Seconds $CooldownSeconds
    }
}

$outputs | Format-Table -AutoSize
Write-Host 'ONE_MATCHED_BLOCK_REPRODUCTION=PASS'
Write-Host 'VALID_EPISODES=2/2'

