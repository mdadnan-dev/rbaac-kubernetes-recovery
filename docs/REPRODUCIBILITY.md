# Reproducibility Guide

## 1. Prerequisites

Use Windows PowerShell with Python, Git, Docker, Minikube, and kubectl. The
evaluated context and namespace are both `net470-v3`. See `ENVIRONMENT.md` for
the captured host/tool versions and `application/requirements/runtime-lock.txt`
for Python dependencies.

```powershell
git clone <repository-url>
Set-Location .\NET470-RBAAC-Publication
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r .\application\requirements\runtime-lock.txt
python -m pip install -r .\analysis\requirements-analysis.txt
```

## 2. Application and Kubernetes setup

Run each script from the repository root and stop if a preflight fails.

```powershell
.\application\scripts\00-preflight.ps1
.\application\scripts\01-build-images.ps1
.\application\scripts\02-compose-smoke.ps1
.\application\scripts\03-deploy-kubernetes.ps1
.\application\scripts\04-kubernetes-smoke.ps1
```

The service, HPA, and resource manifests are under `application/k8s/`. Before
every live matched arm, verify the processing HPA has returned to
`MIN=1 MAX=5 CURRENT=1 DESIRED=1`.

## 3. Read-only controller tests

```powershell
Set-Location .\controllers-and-runners\rbaac-v1
python -m unittest discover -s tests -v
python -m unittest discover -s r6_shadow_mode\tests -v
Set-Location ..\..
```

Scenario packages additionally contain `test_*.py` files for watcher,
reconciliation, and static-contract checks. The publication audit verified that
all collected Python source parses successfully; live Kubernetes behavior must
still be tested on the stated environment.

## 4. Primary C1--C5 and C5-R2

The frozen entry points are:

```powershell
.\controllers-and-runners\primary-c1-c5\stress-runner\Run-NET470-Final-Stress-Block.ps1
.\controllers-and-runners\c5-r2\Run-NET470-C5R2-20RPS-Replicated-Evaluation.ps1
```

Consult each adjacent README and freeze file before execution. Compact admitted
data and final outputs are under `experiments/primary-c1-c5/derived-data`,
`experiments/c5-r2/derived-data`, and `analysis/outputs/`.

## 5. RBAAC S1--S6 matched experiments

Set the repository path once:

```powershell
$repo = (Get-Location).Path
```

Run `-DryRun` before every live invocation. The final frozen packages are:

| Scenario | Directory | Live runner |
|---|---|---|
| S1 T1--T2 | `experiments/rbaac-v1/scenarios/s1-t1-t2/package/rbaac-s1-t1t2-r06d` | `Run-RBAAC-S1-R06D-Matched-Pair.ps1` |
| S2 T3--T6 | `experiments/rbaac-v1/scenarios/s2-t3-t6/package` | `Run-RBAAC-S2-T3T6-Matched-Pilot.ps1` |
| S3 T6--T7 | `experiments/rbaac-v1/scenarios/s3-t6-t7/package/rbaac-s3-t6t7-r08` | `Run-RBAAC-S3-T6T7-Matched-Pilot.ps1` |
| S4 T7--T8 | `experiments/rbaac-v1/scenarios/s4-t7-t8/package/rbaac-s4-t7t8-r09b` | `Run-RBAAC-S4-T7T8-Matched-Pilot.ps1` |
| S5 exhausted | `experiments/rbaac-v1/scenarios/s5-capacity-exhausted/package/rbaac-s5-capacity-r10a` | `Run-RBAAC-S5-Capacity-Exhausted-Matched-Pilot.ps1` |
| S6 no action | `experiments/rbaac-v1/scenarios/s6-no-action/package` | `Run-RBAAC-S6-No-Action-Matched-Pilot-R11B.ps1` |

For S2--S6 run C2, allow the declared five-minute cooldown, verify baseline,
then run RBAAC. S1's final wrapper executes the matched pair. Do not bypass a
restoration or evidence-admission failure.

Expected successful markers include `RECOVERY_OBSERVATION=PASS`,
`OUTCOME_AWARE_RECONCILIATION=PASS`, restoration confirmation, and complete
workload accounting. S6 instead reports a qualified no-scale episode with
T2--T8 explicitly not applicable.

## 6. Frozen analysis

With the locally archived raw episode directories at `data/rbaac-v1/`:

```powershell
Set-Location .\analysis\scripts\rbaac-master-r13a\master-analysis
.\Run-RBAAC-Master-Analysis.ps1 -RepoRoot $repo -DryRun
.\Run-RBAAC-Master-Analysis.ps1 -RepoRoot $repo

Set-Location ..\..\..\professor-metrics-r17
.\Run-Professor-Metrics.ps1 -RepoRoot $repo
```

Expected markers are `VALID_EPISODES=18/18`, `INVALID_EPISODES=0`,
`RBAAC_MASTER_ANALYSIS=PASS`, and `PROFESSOR_METRICS_RUN=PASS`.

## 7. Data boundary

The raw 2.67 GB RBAAC archive is excluded from Git. Therefore, a fresh clone can
inspect code, contracts, compact tables, checksums, figures, and the paper, but
cannot regenerate raw-trace-dependent time-series figures without that archive.
This limitation is explicit in `evidence/DATA_MANIFEST.md` and `data/README.md`.
