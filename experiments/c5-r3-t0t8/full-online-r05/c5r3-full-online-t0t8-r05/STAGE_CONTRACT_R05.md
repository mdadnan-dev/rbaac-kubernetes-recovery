# Canonical Online T0–T8 Contract R05

## Purpose

Measure where recovery time is spent using direct, online-available evidence. A stage is qualified only when its declared native event is observed, its provenance is retained, its native time does not precede the prior boundary, and the hash-linked chain remains valid.

| Boundary | Meaning | Required native source |
|---|---|---|
| T0 | High-challenge workload actually starts | Workload phase-transition record with verified raw SHA-256 |
| T1 | First complete SLO observation | Online SLO monitor record whose window start equals T0 |
| T2 | HPA decides to scale processing | Kubernetes `SuccessfulRescale` event for `processing-hpa` after T1 |
| T3 | A causal new processing Pod is created | `metadata.creationTimestamp` for the selected processing Pod created at/after T2 |
| T4 | That Pod is scheduled | `PodScheduled=True` transition time for the same Pod UID |
| T5 | Its application container starts | `containerStatuses.state.running.startedAt` for the same Pod UID |
| T6 | That Pod becomes Ready | `Ready=True` transition time for the same Pod UID |
| T7 | That Pod first handles an application request | First request trace naming the same processing Pod UID and its processing-start timestamp |
| T8 | SLO first becomes compliant after activation | First complete, compliant high-challenge window whose start is at/after T7 |

## Causal and ordering rules

1. Events must be exactly T0, T1, …, T8 with no gap or duplicate.
2. Each event records both native occurrence time and watcher availability time.
3. Native times must be monotonic, and availability cannot precede occurrence.
4. T3–T7 must refer to one processing Pod UID selected after the T2 rescale.
5. T7 must contain a request ID, Pod UID, source path, and digest of the source record.
6. T8 must contain the SLO window index and digest of the raw online SLO record.
7. Every record is SHA-256 linked to the preceding record.
8. When the next direct event is absent, later boundaries are not inferred. The chain ends and is right-censored.

## Interpretation

The stage intervals are T0→T1 observation delay, T1→T2 HPA response, T2→T3 Pod creation, T3→T4 scheduling, T4→T5 container start, T5→T6 readiness, T6→T7 traffic activation, and T7→T8 application/SLO stabilization.

T8 is an early compliant-window boundary, not the eight-window sustained-recovery confirmation. It supports stage attribution; sustained recovery remains a separate outcome from retrospective reconciliation.

## Authority

The watcher has read-only authority and makes zero Kubernetes mutations. The existing C5-R3 runner separately owns the guarded capacity-burst action and restoration. A complete T0–T8 chain qualifies stage measurement only; it does not by itself prove that C5-R3 caused recovery or that the controller handles every bottleneck class.
