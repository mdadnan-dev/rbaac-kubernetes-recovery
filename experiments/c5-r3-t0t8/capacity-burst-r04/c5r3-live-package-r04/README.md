# C5-R3 Matched Capacity-Burst Pilot R04

This package evaluates a bounded, guarded C5-R3 action against the unchanged C2 baseline.

## Frozen contract

- Workload: 20 RPS for 300 s, 5 RPS for 300 s, then 5 RPS for 30 s.
- SLO: existing 123.472 ms P95 threshold and 15-second windows.
- Starting HPA: `minReplicas=1`, `maxReplicas=5`, CPU target 55%, current/desired replicas 1/1.
- C2 arm: records when the action gate becomes eligible but performs no mutation.
- C5-R3 arm: when an online breach is confirmed and two consecutive polls observe 5 current, 5 desired, and at least 5 ready processing endpoints, atomically patch `minReplicas=7` and `maxReplicas=7`.
- Restoration: atomically return `minReplicas=1` and `maxReplicas=5` immediately after the high-challenge phase and verify both values.
- Evidence: T0/T1 canonical events, raw Kubernetes snapshots, online SLO records, action record, and retrospective reconciliation.

This is a bounded capacity-burst actuator. It is not the previously rejected floor-to-five action.

R02 extended the high-challenge phase from 180 to 300 seconds. The R01 pilot showed that the baseline HPA reached desired replica 5 only as the 180-second challenge ended, leaving no valid opportunity for two guarded action polls. The guard itself remains unchanged.

R03 retains the R02 contract and replaces inline `kubectl patch -p` JSON with UTF-8 patch files. This avoids Windows PowerShell native-command quote stripping observed during the excluded R02 pilot.

R04 retains the R03 workload and guard. The R03 pilot successfully changed `maxReplicas` to 7, but HPA desired/current/ready remained 5 for the entire action interval. R04 therefore forces two additional replicas by temporarily setting both HPA limits to 7. The node-capacity precheck and automatic restoration remain mandatory.

## First treatment pilot

Run from the extracted package directory:

```powershell
$repo = Join-Path $env:USERPROFILE 'Documents\slo-aware-kubernetes-recovery'

.\Run-C5R3-Matched-Capacity-Burst-Pilot.ps1 `
  -RepoRoot $repo `
  -Arm C5R3 `
  -TargetReplicas 7 `
  -DryRun

.\Run-C5R3-Matched-Capacity-Burst-Pilot.ps1 `
  -RepoRoot $repo `
  -Arm C5R3 `
  -TargetReplicas 7
```

Expected safety messages include `C5R3_GATE=ACTION_EXECUTED` and `C5R3_CAPACITY_BURST_RESTORED=TRUE`. If the gate is never eligible, the script performs no mutation.

Verify restoration after every run:

```powershell
kubectl --context net470-v3 -n net470-v3 get hpa processing-hpa `
  -o custom-columns="MIN:.spec.minReplicas,MAX:.spec.maxReplicas,CURRENT:.status.currentReplicas,DESIRED:.status.desiredReplicas"
```

The expected final minimum/maximum is 1/5. If it is not 1/5, stop and restore it:

```powershell
$restorePatch = Join-Path $env:TEMP 'restore-processing-hpa-min1-max5.json'
[IO.File]::WriteAllText(
  $restorePatch,
  '{"spec":{"minReplicas":1,"maxReplicas":5}}',
  (New-Object Text.UTF8Encoding($false))
)

kubectl --context net470-v3 -n net470-v3 patch hpa processing-hpa `
  --type merge --patch-file $restorePatch
```

## Matched evaluation after the treatment pilot passes

Run alternating arms only after the HPA returns to current/desired 1/1:

1. C2
2. C5R3
3. C2
4. C5R3
5. C2
6. C5R3

Use the same command, changing only `-Arm C2` or `-Arm C5R3`. Do not change workload, HPA, service images, SLO threshold, target CPU, or window duration between arms.

Three episodes per arm are a minimum exploratory comparison, not strong statistical proof. Report effect estimates and uncertainty without claiming superiority unless the evidence supports it.

## Scientific limits

- Only T0 and T1 are canonical qualified online events in this runner.
- T2–T8 remain retrospective candidate reconstruction unless a later audit qualifies them.
- A capacity-burst patch is an executed RBAAC action, but one episode cannot establish efficacy.
- Recovery occurring only after the 5-RPS phase must not be attributed to the 20-RPS action.
