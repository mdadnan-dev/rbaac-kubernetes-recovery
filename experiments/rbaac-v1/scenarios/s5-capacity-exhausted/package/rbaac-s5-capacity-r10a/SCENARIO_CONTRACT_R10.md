# Frozen Scenario Contract R10A — S5 Capacity Exhausted

## Purpose

Verify that RBAAC recognizes when a nominal HPA increase cannot create available processing capacity and suppresses an ineffective mutation.

## Matched workload

Both arms receive 20 RPS for 300 seconds, 5 RPS for 300 seconds, and 5 RPS for 30 seconds, with 50,000 work units per request. SLO, HPA, timing, concurrency, timeout, instrumentation, and recovery criteria are identical.

## Controlled capacity constraint

A temporary namespace pod-count quota is set to the baseline namespace Pod count plus four. This allows processing to scale from one to five Pods but blocks a sixth or seventh Pod. Scenario setup and cleanup mutations are recorded separately from RBAAC mutations.

## Online decision

Eligibility requires T7 plus 30 seconds, one complete SLO-bad window, five current/desired/max processing replicas, five ready endpoints, exhausted pod quota, backlog of at least two seconds of offered traffic, and two consecutive throughput-deficit pressure polls.

C2 records `COUNTERFACTUAL_CAPACITY_EXHAUSTED_NO_MUTATION`. RBAAC records `NO_ACTION_CAPACITY_EXHAUSTED`. Both perform zero RBAAC Kubernetes mutations.

## Outcomes and limitations

Primary outcome is correct action suppression. Secondary outcomes are T0→T8, T7→T8, violation duration or censoring, completion rate, replica-seconds, and evidence that the capacity constraint was active and subsequently removed.

This experiment establishes actionability-guard behavior under a controlled pod quota. It does not prove behavior under every form of cluster resource exhaustion.
