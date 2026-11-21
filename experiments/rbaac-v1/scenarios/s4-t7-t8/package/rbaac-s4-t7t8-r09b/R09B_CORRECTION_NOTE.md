# R09B correction note

The R09A C2 calibration episode established qualified T0–T8 and a 272.076636-second T7→T8 delay, but its gate did not fire. Reconstruction showed two consecutive ceiling-state samples with backlog 42 and 41 requests and throughput 17.333 and 17.4 RPS. Confirmed-breach evidence became available only after the backlog drained, so the R09A requirements did not overlap in time.

R09B replaces confirmed-breach availability with at least one complete SLO-bad window, while retaining stronger independent queue evidence: two consecutive post-T7 pressure polls, backlog of at least two seconds of offered traffic, throughput at least 0.5 RPS below the offered rate, the realized five-replica ceiling, and five ready endpoints. Incomplete-window p95 remains diagnostic only.

The two-second backlog threshold is expressed symbolically as `ceil(offered_rate_rps * 2)`. R09B is exploratory gate calibration derived after inspecting R09A and must be rerun identically for C2 and RBAAC. R09 and R09A are retained as feasibility and gate-development evidence, not confirmatory treatment comparisons.
