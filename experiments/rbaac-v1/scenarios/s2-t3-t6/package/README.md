# RBAAC S2 T3–T6 Matched Pilot R07C

This frozen matched pilot evaluates a controlled pod-provisioning bottleneck. Both arms add the same 30-second init-container delay to the `processing` Deployment. The application image already present in the cluster supplies Python, so the scenario does not depend on pulling an external image.

The watcher records canonical T0–T8 boundaries. The primary outcome is T3→T6. If T6 remains absent 20 seconds after T3, the C2 arm records baseline non-intervention and RBAAC records `NO_ACTION_PROVISIONING_DELAY_NOT_SHORTENABLE_ON_ACTIVE_POD`. This is the intended controller behavior: increasing replicas cannot shorten the startup delay of the active pod already being provisioned.

R07C validates the injection and restoration patches with Kubernetes server-side dry-run before the workload. It filters absent init-container fields during injection and every restoration comparison, supplies the required restricted PodSecurity context, marks a successful mutation before waiting for rollout, snapshots the original init-container configuration, and restores it after success or failure. Request failures are retained as observed SLO-bad outcomes; only genuinely missing records are right-censored.

Run from this directory in PowerShell:

```powershell
$repo = Join-Path $env:USERPROFILE 'Documents\slo-aware-kubernetes-recovery'

.\Run-RBAAC-S2-T3T6-Matched-Pilot.ps1 -RepoRoot $repo -Arm C2 -DryRun
.\Run-RBAAC-S2-T3T6-Matched-Pilot.ps1 -RepoRoot $repo -Arm C2
```

After the cluster returns to `MIN=1 MAX=5 CURRENT=1 DESIRED=1`, run:

```powershell
.\Run-RBAAC-S2-T3T6-Matched-Pilot.ps1 -RepoRoot $repo -Arm RBAAC -DryRun
.\Run-RBAAC-S2-T3T6-Matched-Pilot.ps1 -RepoRoot $repo -Arm RBAAC
```

An episode is valid only when the watcher and audit report complete qualified T0–T8 coverage, workload accounting is complete, the scenario decision record exists, reconciliation succeeds, and the original Deployment template is restored.
