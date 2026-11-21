# RBAAC S3 T6–T7 Matched Pilot R08B

This frozen pilot evaluates delayed traffic activation after a processing pod becomes Ready. Both arms use the same Service gate: the baseline processing pod remains active, while newly scaled pods start with `rbaac.net470/traffic-active=false` and are excluded from the processing Service.

After canonical T6, C2 releases the selected pod after a fixed 60-second scenario delay. RBAAC releases it after the 20-second T6→T7 diagnostic budget by applying a targeted label mutation. The primary outcome is T6→T7. This directly tests stage diagnosis and an intervention appropriate to the traffic-activation bottleneck.

R08B discovers processing pods from the Deployment's actual selector and server-side dry-runs every Deployment, Service, and Pod patch. Its 720-second watcher accepts the first qualified compliant window after T7 from high-challenge, low-recovery, or post-observation and rejects any episode missing T8. It snapshots and restores Service and Deployment configuration, retains request failures as observed SLO-bad outcomes, and right-censors only genuinely missing records.

Run C2 first, then return to `MIN=1 MAX=5 CURRENT=1 DESIRED=1` before RBAAC:

```powershell
$repo = Join-Path $env:USERPROFILE 'Documents\slo-aware-kubernetes-recovery'
.\Run-RBAAC-S3-T6T7-Matched-Pilot.ps1 -RepoRoot $repo -Arm C2 -DryRun
.\Run-RBAAC-S3-T6T7-Matched-Pilot.ps1 -RepoRoot $repo -Arm C2
```

An episode is valid only with complete workload accounting, qualified T0–T8, a decision/action record, successful outcome-aware reconciliation, and verified restoration of the original Service selector and Deployment template.
