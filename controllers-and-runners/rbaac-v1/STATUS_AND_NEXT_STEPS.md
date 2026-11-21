# RBAAC-V1 implementation checkpoint — 17 November 2026

## Completed in this package
- Offline stage-budget calibration (median + MAD), elapsed-stage excess, evidence fraction and temporal-actionability gate.
- Proposed formula for pair-calibrated stage benefit, normalized resource cost and utility threshold.
- Guarded A1 HPA-floor *recommendation* with CPU/memory feasibility, cooldown, ceiling, and desired/current/ready synchronization requirements.
- A0 (no action) behavior for missing stage, missing pilot, unsafe observations, insufficient evidence, high resource pressure, and unsupported A2–A5 actions.
- Post-hoc recovery credit function (complete matched stage deficits only).
- Offline JSONL command-line demonstration and 21 unit tests. A1 example is SYNTHETIC.

## NOT COMPLETE — do NOT represent otherwise to Professor Nazli
1. The stage input is externally supplied, not yet a real-time T0–T8 event-state detector.
2. Real baseline budgets have not been sourced for all stages; policy threshold defaults are development examples.
3. Real paired action-benefit estimates have not been calibrated for A1–A5.
4. A2 scheduling, A3 future prewarm, A4 routing, A5 queue interventions are typed design mappings but not effectful implementations.
5. Live Kubernetes write adapters, read-only telemetry ingress, end-to-end fail-safe restoration, and independent deployment have not been qualified.
6. Full C1–C5 matched trials with independent controlled bottlenecks and uncertainty are not collected by this package.
7. RBAAC-V1 unit tests demonstrate local software behavior, NOT faster recovery or statistically significant improvement.

## Immediate next engineering phase
A. Run local tests on user's Windows machine; archive exact output and hash the package.
B. Wire a *read-only* adapter for HPA, pod readiness, and timestamped window records, and validate stage boundary provenance.
C. Implement a deterministic replay against the historical (not live) C2/C5 episode traces and audit policy decisions without rewriting those records.
D. Qualify A1 as a guarded dry-run adapter in a separate namespace only after initial-state snapshot and exact restore tests.
E. Add real app queue/inflight/throughput metrics before A5; then A4 and future-episode A3 only with separately proven actions.
F. Design and run controlled scenario matrix; report negative outcomes and censored episodes unchanged.

## Current paper
Do not alter NET470_IEEE_Paper_Clean_OptionA_v5 or the frozen 125 + 15 episode datasets automatically. In the paper, call this an offline prototype under development until live evidence supports stronger claims.
