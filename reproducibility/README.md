# Reproducing the NET470 RBAAC study

This directory provides a guarded reproduction workflow for the publication
repository. Run the commands from the repository root in PowerShell.

## What each level proves

| Level | Command | What it proves | Mutations |
|---|---|---|---|
| A | `00-Preflight.ps1` | Repository structure, tools, syntax, manifests and dependency declarations | None |
| B | `02-Verify-Published-Results.ps1` | The checked-in paper tables contain 72 episodes and 36 matched blocks and the violation-area artifacts are internally consistent | None |
| C | `03-Smoke-Application.ps1 -Execute` | Containers can be built and the microservice smoke test runs on the new system | Docker only |
| D | `04-Run-One-Matched-Block.ps1 -Execute ...` | One C2/RBAAC matched scenario can be executed end-to-end | Kubernetes workload/configuration mutations with scenario restoration |
| E | `05-Run-Full-Campaign.ps1 -Execute ...` | A new independent 72-episode, 36-block campaign can be collected | Long-running Kubernetes experiment |

The repository publishes processed evidence and selected artifacts. Exact
re-analysis of the original episodes requires the original raw evidence bundle;
it is different from running a new independent replication.

## 1. Static preflight

```powershell
.\reproducibility\00-Preflight.ps1 -RepoRoot $PWD
```

This is read-only. Fix every `FAIL` before continuing.

## 2. Create the Python environment

First preview, then execute:

```powershell
.\reproducibility\01-Setup-Python.ps1 -RepoRoot $PWD
.\reproducibility\01-Setup-Python.ps1 -RepoRoot $PWD -Execute
```

The virtual environment is created at
`controllers-and-runners/rbaac-v1/.venv`, which is the location expected by
the frozen experiment packages.

## 3. Verify the published evaluation

```powershell
.\reproducibility\02-Verify-Published-Results.ps1 -RepoRoot $PWD
```

Expected core counts are 72 episodes, 36 matched blocks, 12 scenario-arm rows,
72 decision rows, and 31 exact SLO-violation-area pairs.

## 4. Application smoke test

```powershell
.\reproducibility\03-Smoke-Application.ps1 -RepoRoot $PWD
.\reproducibility\03-Smoke-Application.ps1 `
  -RepoRoot $PWD `
  -Execute `
  -Confirmation RUN_APPLICATION_SMOKE
```

The first command is a dry run. The second builds and starts local Docker
resources using the repository's existing scripts.

## 5. One matched block

Start with S6 because it is the no-action control scenario:

```powershell
.\reproducibility\04-Run-One-Matched-Block.ps1 `
  -RepoRoot $PWD `
  -Scenario S6_NO_ACTION

.\reproducibility\04-Run-One-Matched-Block.ps1 `
  -RepoRoot $PWD `
  -Scenario S6_NO_ACTION `
  -Execute `
  -Confirmation RUN_ONE_MATCHED_BLOCK
```

Do not run another workload at the same time. The script validates the clean
HPA baseline before starting and runs C2 followed by RBAAC with a cooldown.

## 6. Full independent 72-episode campaign

This is intentionally separate from the one-block command. It normally takes
many hours and must not be used for a quick setup test.

```powershell
.\reproducibility\05-Run-Full-Campaign.ps1 -RepoRoot $PWD

.\reproducibility\05-Run-Full-Campaign.ps1 `
  -RepoRoot $PWD `
  -Execute `
  -Confirmation RUN_36_MATCHED_BLOCKS
```

The execution uses `-FreshCampaign`, producing six new matched blocks in each
of six scenarios: 36 blocks and 72 episodes.

## Evidence and reporting rules

- Never describe a dry run as an executed replication.
- Keep right-censored episodes; do not delete them from recovery analysis.
- Report stage-specific effectiveness, not universal superiority.
- Preserve the generated receipts, logs and series manifest.
- Record the Git commit, environment receipt and Kubernetes baseline with the
  experiment output.

