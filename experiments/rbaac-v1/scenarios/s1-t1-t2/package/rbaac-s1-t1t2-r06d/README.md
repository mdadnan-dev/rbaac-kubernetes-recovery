# RBAAC S1 T1–T2 Matched Pilot R06D

This frozen pilot evaluates delayed HPA response. Both arms receive the same 60-second HPA scale-up stabilization injection. The calibrated C2 T1→T2 budget is 20.157602 seconds.

R06D preserves the frozen R06C manipulation and action rules. It extends the read-only T0–T8 watcher to 720 seconds so that T8 may be observed across phase boundaries, and it uses outcome-aware final reconciliation. Recorded request errors remain performance outcomes when every scheduled request is accounted for.

- C2 records counterfactual eligibility and makes no controller mutation.
- RBAAC applies a bounded `minReplicas=3, maxReplicas=5` override only when a confirmed breach persists beyond the T1→T2 budget and T2 has not occurred.
- The runner restores HPA minimum/maximum and the original behavior after the challenge.
- Request errors are retained as performance outcomes. An episode fails coverage only if scheduled requests are unaccounted for, telemetry is incomplete, evidence is corrupt, or restoration fails.

Run the preflight for both arms:

```powershell
$repo = Join-Path $env:USERPROFILE 'Documents\slo-aware-kubernetes-recovery'

.\Run-RBAAC-S1-R06D-Matched-Pair.ps1 -RepoRoot $repo -DryRun
```

Then run the complete matched pair unattended. The orchestrator executes C2, waits five minutes, verifies the `1/5/1/1` baseline, and executes RBAAC:

```powershell
.\Run-RBAAC-S1-R06D-Matched-Pair.ps1 -RepoRoot $repo
```

If a previously executed C2 episode is complete through T7 and T8 is legitimately unobserved because no compliant post-T7 high-challenge window occurred, resume without repeating C2:

```powershell
.\Run-RBAAC-S1-R06D-Matched-Pair.ps1 `
  -RepoRoot $repo `
  -ResumeC2EpisodePath '<absolute C2 episode path>'
```

The wrapper admits this only as `VALID_RIGHT_CENSORED_T8` when T0--T7 are present, T8 alone is missing, the watcher has no errors, the breach is confirmed, recovery is unobserved, every request outcome is accounted for, and restoration is verified.

Do not repeat either arm until both pilot records show that the injected delay was verified, all scheduled outcomes were accounted for, and the original HPA configuration was restored.

Expected files include `canonical-stage-events.jsonl`, `online-t0t8-audit.json`, `rbaac-action-record.json`, `workload-outcomes.json`, raw Kubernetes snapshots, and retrospective reconciliation.

This is an exploratory matched pair. It does not establish statistical superiority.
