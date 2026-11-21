RBAAC PROFESSOR-METRICS PASS
============================

Purpose
-------
This read-only analysis computes the remaining evidence requested for the
six-page report. It reads the frozen master tables and the 18 original episode
directories. It does not contact Kubernetes and does not modify experiments.

Run in PowerShell
-----------------
1. Extract this package anywhere under Documents.
2. Open PowerShell in the extracted folder.
3. Run:

   $repo = Join-Path $env:USERPROFILE `
     'Documents\slo-aware-kubernetes-recovery'

   .\Run-Professor-Metrics.ps1 -RepoRoot $repo

Expected terminal markers
-------------------------
PROFESSOR_METRICS_COMPLETE=TRUE
VIOLATION_AREA_EPISODES=18/18
DECISION_CORRECT=16/18
PROFESSOR_METRICS_RUN=PASS

Files to return for the paper update
------------------------------------
professor-metrics-report.json
professor-metrics-scenario.csv
recovery-credit.csv
diagnosis-action-correctness.csv

Interpretation safeguards
-------------------------
- Normalized violation area uses complete 15-second SLO windows and the frozen
  123.472 ms threshold over the breach-to-recovery/censor interval.
- Decision correctness is not relabeled as diagnosis accuracy.
- If the action schema lacks an independent diagnosed-stage field, diagnosis
  accuracy is reported as NOT_ESTIMABLE_FROM_CURRENT_SCHEMA.
- Missing raw telemetry is reported as missing; no value is imputed.

