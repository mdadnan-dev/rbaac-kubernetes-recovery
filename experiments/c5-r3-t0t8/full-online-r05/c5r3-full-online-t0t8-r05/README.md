# C5-R3 Online T0–T8 Instrumentation Pilot R05

R05 extends the proven R04 capacity-burst runner with a read-only online watcher that records canonical T2–T8 boundaries from direct native sources. It does not invent a missing stage: any boundary not observed before the deadline remains missing and the episode is explicitly right-censored.

This is the first milestone toward full RBAAC. It completes the online measurement path and retains the existing guarded C5-R3 capacity action. It does not yet implement a separate corrective action for every professor-requested bottleneck scenario.

## Frozen experiment

- High challenge: 20 RPS for 300 seconds; low recovery: 5 RPS for 300 seconds; post-observation: 5 RPS for 30 seconds.
- Processing work: 50,000 units; P95 SLO: 123.472 ms; windows: 15 seconds.
- Baseline HPA: minimum 1, maximum 5, CPU target 55%, current/desired 1/1.
- C2 records counterfactual action eligibility and makes no mutation.
- C5-R3 acts only after a confirmed breach and two polls at the realized five-replica ceiling; it temporarily sets both HPA limits to 7 and restores 1/5 after the challenge.
- The T2–T8 watcher is read-only and reports `kubernetes_mutations_by_watcher=0`.

The exact source and admissibility rule for every boundary is in `STAGE_CONTRACT_R05.md`.

## Run one pilot

Extract the ZIP, open PowerShell in `c5r3-full-online-t0t8-r05`, and run:

```powershell
$repo = Join-Path $env:USERPROFILE 'Documents\slo-aware-kubernetes-recovery'

.\Run-C5R3-Full-Online-T0T8-Pilot.ps1 `
  -RepoRoot $repo `
  -Arm C5R3 `
  -TargetReplicas 7 `
  -DryRun

.\Run-C5R3-Full-Online-T0T8-Pilot.ps1 `
  -RepoRoot $repo `
  -Arm C5R3 `
  -TargetReplicas 7
```

Do not start unless HPA minimum/maximum/current/desired are `1/5/1/1`. The runner refuses an unmatched baseline.

Expected progress includes:

- `R6_T1_RECORDED=...`
- `ONLINE_T2T8_WATCHER_STARTED=TRUE`
- `C5R3_GATE=ACTION_EXECUTED` when the gate is reached
- `C5R3_CAPACITY_BURST_RESTORED=TRUE`
- `ONLINE_T0_T8_COMPLETE=True` or a truthful list of missing boundaries
- `T0_T8_COVERAGE=1/1` only when all nine events pass the audit

## Inspect the latest evidence

```powershell
$dataRoot = Join-Path $repo 'data\rbaac-v1'
$latest = Get-ChildItem $dataRoot -Directory `
  -Filter 'c5r3-full-t0t8-*' |
  Sort-Object LastWriteTime -Descending |
  Select-Object -First 1

Get-Content (Join-Path $latest.FullName 'online-t0t8-watcher-status.json') -Raw
Get-Content (Join-Path $latest.FullName 'online-t0t8-audit.json') -Raw

Get-Content (Join-Path $latest.FullName 'canonical-stage-events.jsonl') |
  ConvertFrom-Json |
  Select-Object boundary, occurred_at_utc, observed_at_utc, source_type |
  Format-Table -AutoSize
```

The watcher exits internally with code 3 when follow-up ends before all stages occur. The runner accepts that as right-censoring and preserves the episode. A missing T8 is a valid result; it must not be rewritten as recovery.

## Safety and scientific limits

- Verify the HPA is restored to minimum/maximum 1/5 after every run.
- A T8 event is the first complete compliant high-challenge window beginning after T7. It is not sustained recovery; the existing reconciliation still requires eight compliant windows for recovery confirmation.
- Recovery first observed after the rate drops to 5 RPS cannot be attributed to the 20-RPS intervention.
- One successful T0–T8 pilot proves instrumentation feasibility, not action efficacy.
- Run matched alternating C2/C5-R3 repetitions only after this pilot is reviewed. Multi-bottleneck diagnosis and action-specific experiments remain the next milestone.

## Offline self-test

The watcher tests do not require Kubernetes:

```powershell
python -m unittest -v test_online_t2t8_watcher.py
```
