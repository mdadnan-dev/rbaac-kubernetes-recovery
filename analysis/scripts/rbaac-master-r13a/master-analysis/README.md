# NET470 RBAAC Master 18-Episode Analysis

This package performs read-only consolidation of the frozen 18-episode RBAAC evaluation. It does not call `kubectl`, send workload, or mutate experiment evidence.

Outputs:

- `validation-report.json`: per-episode admission and warnings.
- `master-episode-table.csv`: one row per episode.
- `paired-differences.csv`: RBAAC minus C2 within matched blocks.
- `scenario-arm-summary.csv`: descriptive statistics and RMST by scenario/arm.
- `decision-correctness.csv`: expected versus actual decision.
- `figures/fig1_targeted_stage_delays.png`.
- `figures/fig2_recovery_and_violation.png`.
- `figures/fig3_resource_and_reliability.png`.
- `figures/fig4_s3_timeseries.png`.
- `figures/fig5_s4_timeseries.png`.

Run preflight first:

```powershell
$repo = Join-Path $env:USERPROFILE 'Documents\slo-aware-kubernetes-recovery'
.\Run-RBAAC-Master-Analysis.ps1 -RepoRoot $repo -DryRun
```

Then run analysis:

```powershell
.\Run-RBAAC-Master-Analysis.ps1 -RepoRoot $repo
```

The manifest intentionally names exact episode directories. A missing or inadmissible episode makes preflight fail rather than silently substituting another attempt. T8-only right censoring is admissible when T0--T7 are present, no watcher errors exist, a breach is confirmed, recovery is unobserved, all request outcomes are accounted for, and restoration is verified. S6 is admitted through its qualified no-scale assessment.

Statistical limitation: the 18-episode design is uneven and exploratory. S1, S3 and S4 have two matched blocks; S2, S5 and S6 have one. Confidence intervals are descriptive and are not evidence of universal superiority.
