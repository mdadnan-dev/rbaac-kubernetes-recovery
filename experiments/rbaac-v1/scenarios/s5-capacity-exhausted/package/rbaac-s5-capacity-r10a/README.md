# RBAAC S5 Capacity-Exhausted Matched Pilot R10A

This matched pilot evaluates the actionability-aware no-action requirement. Both arms use the same 20→5→5 RPS workload, 50,000 processing work units, 15-second SLO windows, and processing HPA 1/5 with CPU target 55%.

The scenario creates a temporary namespace `count/pods` ResourceQuota that permits the processing deployment to reach five replicas but prevents additional Pods. The quota is scenario injection, not an RBAAC action, and is deleted and verified during cleanup.

After T7, the decision gate requires a complete SLO-bad window, at least 30 seconds follow-up, backlog of at least two seconds of offered traffic, throughput deficit, HPA current/desired/max at 5, five ready endpoints, and exhausted pod quota.

- C2 records counterfactual capacity exhaustion and performs no controller mutation.
- RBAAC records `NO_ACTION_CAPACITY_EXHAUSTED` and performs no controller mutation.
- Both arms must produce qualified T0–T8, complete workload accounting, outcome-aware reconciliation, and verified quota deletion.
- The experiment tests correct action suppression, not recovery improvement.

Run C2 first and RBAAC second only from HPA baseline `MIN=1 MAX=5 CURRENT=1 DESIRED=1`.

One pair is controlled feasibility evidence. Replication is required for inferential claims.
