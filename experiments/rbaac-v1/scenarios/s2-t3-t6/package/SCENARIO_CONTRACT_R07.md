# Frozen Scenario Contract R07C — S2 T3–T6 Pod Provisioning Delay

## Purpose

Test whether RBAAC identifies a pod-provisioning bottleneck using measured stage delays and avoids an ineffective scaling intervention.

## Matched manipulation

Both C2 and RBAAC receive an identical 30-second init-container delay on the `processing` Deployment before T0. The original Deployment template is snapshotted and restored exactly after every episode. Workload, SLO threshold, HPA settings, phase durations, work units, and telemetry are otherwise matched.

## Boundary and gate

T3 is the selected processing pod's Kubernetes creation timestamp. T6 is its Ready transition. The candidate T3→T6 diagnostic budget is 20 seconds. This is a predeclared feasibility threshold: it is five seconds above the largest previously observed unmanipulated T3→T6 duration of 15 seconds; it is not claimed as a statistically calibrated production threshold.

If T6 occurs within the budget, the manipulation is not established. If T6 remains absent beyond the budget, C2 performs no controller action and RBAAC selects `NO_ACTION_PROVISIONING_DELAY_NOT_SHORTENABLE_ON_ACTIVE_POD`. RBAAC makes zero Kubernetes mutations in this scenario because adding replicas cannot shorten the startup delay of the already-created pod being measured.

## Outcomes

Primary: T3→T6 duration. Secondary: T0→T8 duration or censoring, SLO-violation duration, successful request completion rate, replica-seconds, and controller mutation count.

## Validity gates

- Server-side dry-run accepts both injection and restoration patches before the workload.
- T0–T8 are captured from qualified native sources with no missing boundary.
- Every scheduled request is accounted for as success or failure.
- Recorded failures are observed SLO-bad outcomes rather than missing data.
- The decision record is present and RBAAC mutation count is zero.
- Outcome-aware reconciliation completes.
- The original init-container list and scenario annotation state are restored and verified.

One matched pair is feasibility evidence, not statistical proof. Replication belongs in the later confirmatory series.
