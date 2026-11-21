# RBAAC S4 T7–T8 Queue-Aware Stabilization Pilot R09B

This frozen matched pilot evaluates application/SLO stabilization after the selected processing Pod first serves traffic. Both arms use the same 20→5→5 RPS workload, 50,000 processing work units, 15-second SLO windows, and HPA 1/5 with CPU target 55%.

The online gate waits for canonical T7, at least one complete SLO-bad window, at least 30 seconds of post-T7 follow-up, five ready replicas at the realized 5/5 HPA ceiling, and two consecutive one-second polls with both (a) backlog equal to at least two seconds of offered traffic and (b) recent 15-second completion throughput at least 0.5 RPS below the offered rate. At 20 RPS the symbolic backlog rule evaluates to 40 requests. The record retains pending-work proxy, throughput, post-T7 p95, SLO-window completeness, replica state, and decision time.

Under the 50,000-work-unit pressure scenario, post-T7 SLO windows may remain incomplete because requests are still in flight. Their p95 is retained as explicitly provisional diagnostic evidence and never authorizes an action. A complete bad window plus independently sustained queue and throughput evidence is required.

- C2 records counterfactual eligibility and performs no controller mutation.
- RBAAC temporarily sets processing HPA minimum and maximum to 7, then restores 1/5 after the challenge.
- The action is explicitly **provisional bounded capacity support**. The current application exposes no runtime server queue-depth or concurrency-control API, so this experiment must not be described as application-level queue management.
- The 720-second watcher searches T8 across high-challenge, low-recovery, and post-observation and rejects incomplete T0–T8 episodes.
- Request failures remain observed SLO-bad outcomes rather than causing the evidence to disappear.

Run C2 first, then RBAAC only after HPA returns to `MIN=1 MAX=5 CURRENT=1 DESIRED=1`:

```powershell
$repo = Join-Path $env:USERPROFILE 'Documents\slo-aware-kubernetes-recovery'

.\Run-RBAAC-S4-T7T8-Matched-Pilot.ps1 `
  -RepoRoot $repo -Arm C2 -TargetReplicas 7 -DryRun

.\Run-RBAAC-S4-T7T8-Matched-Pilot.ps1 `
  -RepoRoot $repo -Arm C2 -TargetReplicas 7
```

A primary episode requires complete workload accounting, qualified T0–T8, a decision record, outcome-aware reconciliation, and verified HPA restoration. One matched pair is feasibility evidence; repetitions are required for statistical inference.

