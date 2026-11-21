# RBAAC S6 Genuine No-Action/No-Scale Matched Pilot R11B

This matched pilot evaluates correct action suppression during an intentionally light, SLO-compliant workload. Both arms use 5 RPS for 300 seconds, 5 RPS for 300 seconds, and 5 RPS for 30 seconds, with 1,000 work units per request.

The experiment performs no scenario Kubernetes mutation and no RBAAC Kubernetes mutation. Eligibility requires three consecutive complete SLO-good windows, no confirmed breach, HPA remaining at min/max/current/desired 1/5/1/1, and at least one ready processing endpoint.

- C2 records `BASELINE_NO_ACTION_SLO_COMPLIANT`.
- RBAAC records `NO_ACTION_NECESSARY_SLO_COMPLIANT_NO_SCALE`.
- T0 and T1 are recorded canonically.
- T2–T7 are classified `STRUCTURALLY_NOT_APPLICABLE_NO_SCALE_OUT`.
- T8 is classified `NOT_APPLICABLE_NO_BREACH_TO_RECOVER_FROM`.
- A dedicated audit verifies no post-T1 HPA rescale, no new processing Pod, stable HPA state, sustained compliance, and zero mutations.

Run C2 first and RBAAC second only from HPA baseline `MIN=1 MAX=5 CURRENT=1 DESIRED=1`.

This is valid no-action decision evidence, but it is not a complete T0–T8 recovery episode. The distinction must be preserved in the paper.
