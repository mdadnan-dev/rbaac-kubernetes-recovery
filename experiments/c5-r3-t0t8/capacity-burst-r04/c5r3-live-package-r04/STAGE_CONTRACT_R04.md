# C5-R3 Matched Capacity-Burst Contract R04

## Purpose

Evaluate whether a guarded, reversible two-replica capacity burst improves post-readiness SLO stabilization relative to an unchanged C2 HPA baseline.

## Frozen workload and SLO

- High challenge: 20 RPS for 300 seconds.
- Low recovery: 5 RPS for 300 seconds.
- Post-observation: 5 RPS for 30 seconds.
- Processing work units: 50,000.
- P95 SLO threshold: 123.472 ms.
- Window length: 15 seconds.
- Baseline HPA: minimum 1, maximum 5, CPU target 55%.

## Online action gate

The C5-R3 arm may act only after two consecutive controller polls observe all of the following:

1. A confirmed online high-challenge SLO breach.
2. HPA maximum equals 5.
3. HPA current replicas equal 5.
4. HPA desired replicas equal 5.
5. At least five ready processing endpoints.

The C2 arm records counterfactual eligibility but performs no mutation.

## Bounded C5-R3 action

The treatment atomically patches the processing HPA to `minReplicas=7` and `maxReplicas=7`. Node capacity must pass the preflight check. Immediately after the high-challenge workload completes, the runner atomically restores `minReplicas=1` and `maxReplicas=5` and verifies both values. The safety-finally path repeats restoration if normal restoration does not complete.

## Evidence and admissibility

An admissible episode requires complete scheduled-request delivery in every phase, complete monitor coverage, a preserved action or counterfactual record, raw Kubernetes samples, verified restoration, and retrospective reconciliation. Failed and zero-action episodes are retained and reported; they are not silently removed.

T0 and T1 are canonical qualified online boundaries. T2–T8 remain retrospective candidates unless separately qualified. A first compliant high-challenge window is not sustained recovery; eight consecutive compliant complete windows are required for recovery confirmation.

Three episodes per arm constitute an exploratory matched comparison, not strong statistical proof. Recovery occurring only after the transition to 5 RPS must not be attributed to the 20-RPS treatment.
