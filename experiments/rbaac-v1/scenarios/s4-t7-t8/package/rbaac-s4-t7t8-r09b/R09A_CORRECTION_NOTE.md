# R09A correction note

The R09 C2 feasibility episode produced only three complete high-challenge SLO windows, all before T7. Seventeen later windows were incomplete because requests remained in flight under the 50,000-work-unit pressure. Therefore, the R09 requirement for two complete bad windows after T7 was structurally unreachable even though backlog was positive and T7→T8 lasted 325.348244 seconds.

R09A preserves the confirmed-breach requirement using complete-window evidence. After T7 it diagnoses stabilization pressure using a positive schedule-minus-completion backlog proxy, realized HPA ceiling and five ready endpoints, and two consecutive one-second polls whose trailing 15-second completion throughput is at least 0.5 RPS below the 20 RPS offered rate. Post-T7 incomplete-window p95 is recorded only as provisional diagnostic evidence.

The change must be applied identically to C2 and RBAAC. The original R09 C2 run remains feasibility and gate-debugging evidence, not the frozen R09A matched baseline.
