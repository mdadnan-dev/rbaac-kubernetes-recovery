# Frozen Scenario Contract R08B — S3 T6–T7 Traffic Activation Delay

## Purpose

Test whether RBAAC detects a Ready-but-not-serving processing pod and performs a targeted traffic-activation action.

## Matched manipulation

Before T0, both arms receive the same Service gate. The baseline pod is labeled active. Newly scaled pods inherit an inactive label and remain outside the Service even after becoming Ready. Workload, HPA, phase durations, SLO, work units, and telemetry remain matched.

## Gate and actions

T6 is the selected pod's Ready transition. T7 is the first request trace attributed to that pod. The predeclared diagnostic budget is 20 seconds. C2 receives a fixed experimental gate release at T6+60 seconds; this is not a controller action. RBAAC activates the selected pod at T6+20 seconds by changing only its traffic label. If T7 occurs within 20 seconds, the manipulation is not established and no action is taken.

## Outcomes

Primary: T6→T7. Secondary: T0→T8, SLO-violation duration, completion rate, replica-seconds, and controller mutation count.

## Validity gates

- Server-side dry-run accepts all Deployment, Service, and Pod patches.
- Exactly one ready processing Service endpoint exists before T0.
- T0–T8 are qualified and complete.
- Every request is accounted for as success or failure.
- The selected pod identity is linked to canonical T6.
- The action record distinguishes baseline scenario release from RBAAC action.
- Original Service selector and Deployment labels are restored and verified.

One pair is feasibility evidence; confirmatory replication is still required.
