# Controllers and Runners

- `primary-c1-c5/`: frozen reference/tuned HPA and C3--C5 controller lineage.
- `c5-r2/`: 20-RPS exploratory refinement and replicated runner.
- `rbaac-v1/`: reusable RBAAC core, evidence adapters, live/read-only bindings,
  recovery reconciliation, canonical stage recorder, and tests.

Final scenario-specific live runners are frozen under `experiments/rbaac-v1/`.
Backups, staging copies, caches, and generated raw evidence are excluded.
