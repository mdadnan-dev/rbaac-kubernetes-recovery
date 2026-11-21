# RBAAC-V1 — offline-safe prototype

This module is staged under the existing repository layout: `controllers-and-runners/rbaac-v1/`. It is **not** full, evaluated live RBAAC. It runs pure-Python decisions only, and **never mutates Kubernetes**.

## Run locally (Windows PowerShell)
From the repository root:

```powershell
Set-Location .\controllers-and-runners\rbaac-v1
python -m unittest discover -s tests -v
python -m rbaac_v1.cli --input examples\offline_fixture.jsonl --output examples\offline_decisions.jsonl
Get-Content examples\offline_decisions.jsonl
```

Expected: 21 passing unit tests; offline decisions include `authorized_live: false`. `examples/offline_fixture.jsonl` is **synthetic**, not paper data. The saved `SYNTHETIC_offline_decisions_example.jsonl` is reference output, not experiment evidence.

## Layout
- `rbaac_v1/`: executable Python core and CLI
- `tests/`: 21 local tests
- `examples/`: synthetic input and reference output
- `configs/`: future versioned policy/configuration (currently empty)
- `runners/`: future *separately qualified* read-only then live integration (currently empty)
- `source_reference/`: READ-ONLY copies of frozen source used to inform development; these are **not newly tested experiments**. Do not edit original C5/C5-R2 code.

The repo-level `data/rbaac-v1`, `analysis/rbaac-v1`, and `figures/rbaac-v1` directories are reserved for future **new** experiments. Original `data/final-five-level/` and `data/c5r2-exploratory-r01/` stay untouched.

## Validation boundary
The offline policy supports recovery-budget calculations, evidence/actionability scoring, guarded A1 recommendation, safe A0 decisions, estimated benefit/cost, and a matched recovery-credit function. It **does not yet implement** live T0–T8 detection, real all-stage calibration, live A2–A5 correction, queue telemetry, real Kubernetes writes, controlled bottleneck trials, or demonstrated performance gains. See `STATUS_AND_NEXT_STEPS.md`.

## Installing into an existing clone
From the extracted archive's top folder, run `./INSTALL_TO_EXISTING_CLONE.ps1` with `-RepoRoot` pointing to your actual clone. The script checks expected repository folders and **refuses to overwrite an existing rbaac-v1 directory**. It copies only new RBAAC-V1 paths and never runs `git commit` or `git push`.
