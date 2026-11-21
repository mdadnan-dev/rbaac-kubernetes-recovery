# C5-R3 T7–T8 pressure feasibility pilot

This package runs **one read-only C2 feasibility episode** with 50,000 processing work units per request, twice the six-run baseline setting. It preserves the 20→5→5 RPS phases, 123.472-ms P95 SLO, 15-second windows, HPA min/max 1/5 and CPU target 55%. It captures T0–T8 evidence and performs no RBAAC Kubernetes mutation. This is scenario development, not a C5-R3 treatment or a superiority experiment.

The six-run baseline produced a retrospective first-activated-pod T7→T8 median of 38.305907 s, MAD 12.323214 s and candidate threshold **75.275547 s**. `STAGE_CONTRACT_R02.md` freezes selection, censoring and acceptance rules. Read it before running.

## Windows Minikube procedure

Extract the package to a new folder. Confirm no other workload is active and HPA current/desired replicas have returned to 1/1. The runner refuses changed HPA bounds, CPU target or baseline replicas.

```powershell
$repo = Join-Path $env:USERPROFILE 'Documents\slo-aware-kubernetes-recovery'
Set-Location '<extracted pressure-pilot folder>'

.\Run-C2-T7T8-Pressure-Pilot.ps1 -RepoRoot $repo -DryRun
.\Run-C2-T7T8-Pressure-Pilot.ps1 -RepoRoot $repo
```

Expected runtime is approximately 9–12 minutes. Record the printed `EVIDENCE_DIRECTORY`, even on failure. For a successful run:

```powershell
$episode = '<paste EVIDENCE_DIRECTORY>'
$audit = Join-Path $episode 'pilot-coverage-r03.json'
$assessment = Join-Path $episode 't7t8-pressure-assessment.json'

python .\Audit-C2-T0T8-Pilot.py --episode $episode --output $audit
python .\Assess-T7T8-Pressure.py `
  --episode $episode `
  --audit $audit `
  --budget .\c2-t7t8-candidate-budget-r01.json `
  --output $assessment

Get-Content $assessment -Raw
```

If `T7_T8_PRESSURE_ESTABLISHED=TRUE`, upload the complete episode directory as a ZIP for source review before any treatment is built. If it is false, do not run a C5-R3 treatment. A separately declared 75,000-work-unit feasibility pilot may then be considered only if final coverage is complete. If the run has final failures or missing trace identity, reject the scenario and do not automatically increase load.

The package never patches HPA behavior, replica floors, Deployments or Services. A later treatment package would require a new bounded action identifier, explicit operator approval, exact HPA restoration and matched C2/C5-R3 ordering. No live action is authorized by this package.
