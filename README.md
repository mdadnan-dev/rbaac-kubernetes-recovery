# Recovery-Budget-Aware Adaptive Control for SLO-Constrained Kubernetes Microservices

This repository contains the application, Kubernetes configurations,
controllers, experiment packages, compact evidence, analysis code, figures, and
six-page final report for a NET 470 research project at DePaul University.

## Main finding

The original utility-based C5 controller did not outperform tuned HPA (C2) in
the frozen 125-episode study. That negative result motivated RBAAC, which uses
canonical T0--T8 evidence, stage-specific actionability guards, and outcome
verification. The final 18-episode campaign covered six controlled conditions.

| Scenario | Target | RBAAC behavior | Descriptive result |
|---|---:|---|---:|
| S1 delayed HPA | T1--T2 | Bounded response and restoration | 76.894 to 20.696 s (-73.1%) |
| S2 provisioning | T3--T6 | No action: active-Pod delay not shorten-able | 42 to 40 s |
| S3 traffic activation | T6--T7 | Targeted Ready-Pod activation | 60.925 to 21.071 s (-65.4%) |
| S4 stabilization | T7--T8 | Guarded provisional capacity support | 299.137 to 293.641 s (-1.8%, mixed) |
| S5 exhausted capacity | Actionability | No mutation at quota/replica limit | Guard-correctness evidence |
| S6 compliant load | No breach | No action and no scale-out | 3,150/3,150 completions per arm |

All 18 final episodes passed evidence admission. They scheduled 128,700
requests and completed 128,696 (99.9969%). Decision correctness was 16/18.
Because each scenario contains only one or two matched blocks, these are
mechanism and practical-effect results, not population-level superiority.

![Targeted stage delays](analysis/outputs/rbaac-master/figures/fig1_targeted_stage_delays.png)

## Evaluated systems

- **C1:** reference HPA.
- **C2:** tuned HPA baseline.
- **C3:** diagnosis-only controller.
- **C4:** guarded adaptive HPA-floor controller.
- **C5:** original utility-based replica-floor controller.
- **C5-R2/C5-R3:** exploratory refinements and online T0--T8 capture.
- **RBAAC:** recovery-budget-aware stage-specific controller.

## Repository map

- `application/`: FastAPI services, Dockerfiles, Kubernetes manifests, and dependency lock.
- `controllers-and-runners/`: C1--C5, C5-R2, and RBAAC code.
- `experiments/`: frozen C1--C5, C5-R2/R3, and RBAAC S1--S6 packages.
- `analysis/`: analysis programs and compact final tables.
- `figures/`: publication figures grouped by evaluation family.
- `evidence/`: public audit, checksums, evidence scope, and exclusions.
- `paper/final-r17/`: six-page report source, figures, and compiled PDF.
- `docs/`: environment, reproducibility guide, and limitations.
- `tests/`: test instructions; component tests also live beside their code.

## Reproduction

Start with [`docs/REPRODUCIBILITY.md`](docs/REPRODUCIBILITY.md). Live experiments
require Windows PowerShell, Docker, Minikube, kubectl, and the `net470-v3`
context. Analysis of the frozen compact tables is read-only. The multi-gigabyte
raw request/Kubernetes archive is intentionally excluded from Git; see
[`data/README.md`](data/README.md) and
[`evidence/DATA_MANIFEST.md`](evidence/DATA_MANIFEST.md).

## Claim boundary

S4 uses a schedule-minus-completion backlog proxy and provisional bounded
capacity support; it does not implement direct application queue depth,
admission control, or bounded server concurrency. Diagnosis accuracy is not
estimated because the frozen action schema lacks an independent diagnosed-stage
label. These limitations are preserved rather than hidden.

## Report

The submitted report is
[`paper/final-r17/NET470_RBAAC_Final_Paper_R17_6Pages.pdf`](paper/final-r17/NET470_RBAAC_Final_Paper_R17_6Pages.pdf).
## Publication and evaluated evidence

- Repository: https://github.com/mdadnan-dev/rbaac-kubernetes-recovery
- Final paper: paper/final/NET470_RBAAC_Final_Paper_R22_References_6Pages.pdf
- Overleaf source: paper/overleaf-r22/
- Balanced evaluation: 72 valid episodes in 36 matched C2/RBAAC blocks
- SLO-violation area: 31 exact matched pairs; four right-censored lower bounds; one missing reconciliation
- Violation-area outputs: results/rbaac-violation-area/