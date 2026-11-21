# NET 470 RBAAC-V1 integration status

**Offline-only integration package.** Local CLI uses synthetic fixture; unit tests demonstrate software branch behavior only. Live authorization remains false.

## Repository provenance
Derived from local `NET470_RBAAC_V1_Offline_Prototype_20261117.zip`, with the source reference copies retained under `controllers-and-runners/rbaac-v1/source_reference`. No changes to previous 125-episode primary or 15-episode exploratory studies.

## Phases to complete
1. Validate read-only HPA, SLO, endpoints, and active-stage timestamp ingress.
2. Replay frozen historical records; save decisions separately without changing original results.
3. Qualify guarded A1 in a new namespace, with snapshot/restore; do not deploy on primary research namespace unreviewed.
4. Implement real A2–A5 actions with queue/inflight throughput metrics where required.
5. Run independent controlled bottleneck trials against C2 and report uncertainty.

**Do not submit offline fixture outputs as experimental data or claim full RBAAC performance.**
