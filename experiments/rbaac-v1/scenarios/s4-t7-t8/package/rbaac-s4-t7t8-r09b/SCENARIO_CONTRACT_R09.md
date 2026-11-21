# Frozen Scenario Contract R09B — S4 T7–T8 Application Stabilization

## Purpose

Test whether online post-activation evidence identifies prolonged T7→T8 stabilization and whether bounded processing-capacity support changes that stage without reducing completion rate.

## Matched pressure

Both arms receive 20 RPS for 300 seconds, 5 RPS for 300 seconds, and 5 RPS for 30 seconds, with 50,000 processing work units per request. SLO, HPA, phase timing, client concurrency, timeout, instrumentation, and recovery criteria are identical.

## Online diagnosis gate

After canonical T7, the gate requires all of the following: at least one complete SLO-bad window; at least 30 seconds follow-up; the realized five-replica HPA ceiling with five ready endpoints; and two consecutive one-second pressure polls in which (a) the schedule-minus-completion backlog is at least two seconds of offered traffic and (b) recent 15-second completion throughput is at least 0.5 RPS below the offered rate. The backlog threshold is symbolic (`ceil(offered_rate_rps * 2)`), which evaluates to 40 requests at 20 RPS.

Post-T7 p95 and SLO-window completeness are recorded. An incomplete-window p95 is provisional diagnostic evidence only and cannot authorize action. This rule is necessary because application pressure can leave post-T7 windows incomplete while requests remain in flight. R09B is exploratory gate calibration; matched repetitions are required before inferential claims.

The backlog value is a proxy, not direct server queue depth. Direct pending/in-flight/throughput instrumentation inside the processing service remains future implementation work.

## Actions

C2 makes no mutation and records counterfactual eligibility. RBAAC applies a bounded 5→7 processing-capacity burst and restores HPA 1/5 after high challenge. This is queue-aware stabilization support, not an application concurrency or queue-management control.

## Outcomes and validity

Primary: T7→T8. Secondary: T0→T8, final violation duration, request completion rate, replica-seconds, and mutation count. T8 is the first complete compliant window after T7; sustained recovery is separately reconciled.

Validity requires complete and attested T0–T8, complete workload accounting, an action record, successful outcome-aware reconciliation, and verified HPA restoration. One pair is feasibility evidence; confirmatory replication is still required.
