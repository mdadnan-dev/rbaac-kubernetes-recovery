# Frozen Evidence Manifest

The repository retains compact, reviewable evidence while excluding the 2.67 GB
local raw RBAAC episode archive. File-level sizes and SHA-256 values are in
`artifact-manifest.csv`.

| Family | Included evidence | Qualification |
|---|---|---|
| C1--C5 primary | 125-row compact dataset, outcome/performance/stage tables, exclusions, analysis code, figures | Frozen primary evaluation |
| C5-R2 | 15-episode compact dataset, freeze/state records, paired/performance summaries, analysis output | Exploratory; no superiority claim |
| C5-R3 | R04/R05 and pressure-pilot code, canonical watcher, stage contracts, tests | Pilot/measurement infrastructure |
| RBAAC | Frozen 18-episode manifest, 18-row master table, paired effects, decision correctness, violation-area outputs, five figures | 18/18 admitted; descriptive only |
| Paper | `main.tex`, six figures, compiled six-page PDF | Final report R17 |

## RBAAC admission summary

- 18/18 admitted episodes across six scenarios.
- One valid T8-right-censored S1 control episode.
- Two valid S6 no-scale/no-breach episodes with T2--T8 not applicable.
- 128,700 requests scheduled and 128,696 completed.
- Decision correctness: 16/18; diagnosis accuracy is not independently estimable.

## Raw-data availability

Raw per-request JSONL/CSV files, repeated Kubernetes snapshots, and local logs
remain in the author's archival dataset. They are excluded because of size,
machine-local paths, and duplication. The compact tables preserve every value
used for the reported aggregate results; raw-trace-dependent time-series plots
require the archival dataset.
