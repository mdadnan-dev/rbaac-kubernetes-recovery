# RBAAC Common Configuration

Common policy and implementation are under
`controllers-and-runners/rbaac-v1/`. Each final scenario package freezes its
own workload phases, SLO policy, HPA baseline, stage budget, action guard,
cooldown/restoration logic, watcher, reconciliation, and tests.

Shared evaluated settings are: 15-second complete SLO windows, 123.472 ms p95
threshold, HPA baseline 1/5 with 55% CPU target, and 300/300/30-second RBAAC
phases except the explicitly compliant S6 workload. Consult each
`SCENARIO_CONTRACT_*.md`; the contract is authoritative for that scenario.
