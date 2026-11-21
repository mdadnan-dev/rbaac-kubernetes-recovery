# R6 live-observation and shadow-decision milestone

R6 implements the next defensible step after the R5C readiness audit. It runs
Algorithm 1 against qualified event evidence and evaluates an Algorithm 2 A1
recommendation. It **never changes Kubernetes**.

## Safety contract

- The default and every failed gate return `A0`.
- `A1` means a shadow recommendation only.
- Every output fixes `authorized_live=false`,
  `live_action_authorized=false`, and `kubernetes_mutations=0`.
- The Python engine contains no Kubernetes client or command execution path.

## Required evidence input

The JSON document must contain:

1. `asof_utc` and completed 15-second `slo_windows`.
2. Canonical `stage_events` with `qualified=true` and
   `provenance_attested=true`.
3. Independent Boolean `supporting_checks` for the active stage.
4. A current HPA snapshot, including its resource version.
5. Matched-pilot A1 benefit and CPU/memory cost evidence.

Missing evidence is not filled with assumptions; the recommendation remains
`A0` and the output lists each blocker.

Fail-closed starter files are provided under `templates`. Their qualification
and provenance flags are deliberately false. Replace values only with observed,
audited evidence; never change a flag merely to obtain A1.

## Install in the repository

Copy this entire directory to:

`controllers-and-runners/rbaac-v1/r6_shadow_mode`

## Local tests

From that directory:

```powershell
python -m unittest discover -s tests -v
```

Expected result: three tests pass. One test proves fail-closed A0, one proves
that fully qualified synthetic evidence can produce an A1 shadow
recommendation, and one checks the engine for prohibited mutation commands.

## Capture a real read-only evidence document

The collector reads the current HPA, pods and EndpointSlices. It also combines
four independently generated evidence files. It performs only `kubectl get`.

```powershell
$repo = Join-Path $env:USERPROFILE "Documents\slo-aware-kubernetes-recovery"
$r6 = Join-Path $repo `
  "controllers-and-runners\rbaac-v1\r6_shadow_mode"

& (Join-Path $r6 "Collect-RBAAC-R6-Live-Evidence.ps1") `
  -RepoRoot $repo `
  -SloJsonl "C:\full\path\to\online-slo.jsonl" `
  -StageEventsJsonl "C:\full\path\to\canonical-stage-events.jsonl" `
  -StageChecksJson "C:\full\path\to\stage-checks.json" `
  -ActionEvidenceJson "C:\full\path\to\action-evidence.json"
```

The collector prints the generated `InputFile`. Do not mark a stage event as
qualified or provenance-attested unless its boundary meaning has been audited.

## Canonical T0-T8 event recorder

`Record-RBAAC-Stage-Event.ps1` appends exactly one sequential, source-qualified
boundary and creates a SHA-256 hash chain. It rejects skipped boundaries,
backward timestamps, duplicate native event IDs and the wrong source type.

The required source mapping is:

| Boundary | Required native source |
|---|---|
| T0 | workload-runner phase transition |
| T1 | SLO monitor metric observation |
| T2 | Kubernetes HPA SuccessfulRescale event |
| T3 | Pod creationTimestamp |
| T4 | PodScheduled transition |
| T5 | container running.startedAt |
| T6 | Pod Ready transition |
| T7 | application request trace proving the new pod served traffic |
| T8 | first complete compliant SLO window |

EndpointSlice readiness is intentionally not accepted for T7 because it does
not prove that the newly ready pod served a request.

`-Attest` requires a written attestation string and must only be used when the
source identity and native event receipt have been checked. Without it, the
record is a non-authorizing candidate that Algorithm 1 ignores.

## Run the shadow decision

```powershell
$repo = Join-Path $env:USERPROFILE "Documents\slo-aware-kubernetes-recovery"
$runner = Join-Path $repo `
  "controllers-and-runners\rbaac-v1\r6_shadow_mode\Run-RBAAC-R6-Shadow.ps1"
$input = "C:\full\path\printed\by\the\capture\step\r6-live-evidence-input.json"

& $runner -RepoRoot $repo -EvidenceInput $input
```

The result is written under `data/rbaac-v1/r6-shadow-<UTC timestamp>`.

## Scientific interpretation

An `A0` output demonstrates fail-closed safety and identifies missing evidence.
An `A1` output demonstrates only that the configured shadow gates were met. It
does not establish controller effectiveness or authorize a live HPA change.
