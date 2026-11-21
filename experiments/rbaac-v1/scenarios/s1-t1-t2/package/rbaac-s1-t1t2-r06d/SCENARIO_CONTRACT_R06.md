# Frozen Scenario Contract R06D — S1 T1–T2 Delay

R06D changes observation reliability only: the watcher horizon is 720 seconds and final reconciliation is outcome-aware. The manipulation, budget, workloads, controller decisions, and admission rule remain frozen from R06C.

## Manipulation

Snapshot the existing HPA behavior, then patch `processing-hpa.spec.behavior.scaleUp.stabilizationWindowSeconds` to 60 before T0 in both arms. Preserve every other workload, SLO, HPA, application and node setting. Restoration first removes the injected behavior object and then reapplies the exact snapshotted policy.

## Diagnosis and budget

T1 is the first complete SLO observation. T2 is the first subsequent native `SuccessfulRescale` event for `processing-hpa`. The predeclared T1→T2 budget is 20.157602 seconds, derived from six fresh C2 episodes using median plus three times the maximum of MAD and one second.

## Arms

- C2: no RBAAC mutation; record counterfactual eligibility after confirmed breach, budget expiration and absent T2.
- RBAAC: under the same conditions, apply a bounded HPA minimum override to 3 while retaining maximum 5.

## Outcomes

Primary: T1→T2 duration. Secondary: SLO-violation duration, T0→T8 duration or censoring, request completion rate, replica-seconds and action overhead.

## Admission

All scheduled requests must have recorded outcomes, but errors remain outcomes rather than automatic exclusions. Canonical evidence, monitor coverage and restoration are mandatory. Failure of the manipulation to delay T2 beyond the calibrated budget makes the episode a manipulation-check failure and it is not counted in the frozen matched dataset.
