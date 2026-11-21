"""Audit a genuine S6 no-scale episode without inventing T2-T8 boundaries."""
from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def parse_time(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def event_time(event: dict[str, Any]) -> str | None:
    return (
        event.get("eventTime")
        or event.get("lastTimestamp")
        or event.get("firstTimestamp")
        or (event.get("metadata") or {}).get("creationTimestamp")
    )


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    rows = []
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def audit(root: Path) -> dict[str, Any]:
    stages = load_jsonl(root / "canonical-stage-events.jsonl")
    boundaries = [row.get("boundary") for row in stages]
    if boundaries != ["T0", "T1"]:
        raise ValueError(f"expected exactly T0,T1 for no-scale episode; found {boundaries}")
    if not all(row.get("qualified") and row.get("provenance_attested") for row in stages):
        raise ValueError("T0/T1 are not qualified and attested")
    t1 = parse_time(stages[1]["occurred_at_utc"])

    action = load_json(root / "rbaac-action-record.json")
    allowed = {
        "BASELINE_NO_ACTION_SLO_COMPLIANT",
        "NO_ACTION_NECESSARY_SLO_COMPLIANT_NO_SCALE",
    }
    if action.get("decision") not in allowed:
        raise ValueError(f"unexpected no-action decision: {action.get('decision')}")
    if int(action.get("kubernetes_mutations_by_rbaac", -1)) != 0:
        raise ValueError("RBAAC mutation count is not zero")
    if int(action.get("scenario_setup_mutations", -1)) != 0:
        raise ValueError("scenario setup mutation count is not zero")
    trigger = action.get("trigger") or {}
    if trigger.get("online_slo_compliant_at_decision") is not True:
        raise ValueError("online compliance was not verified")
    if int(trigger.get("consecutive_complete_good_windows", 0)) < 3:
        raise ValueError("fewer than three consecutive good windows")
    if trigger.get("confirmed_online_breach") is True:
        raise ValueError("breach was confirmed in no-action episode")

    rescale_events: dict[str, dict[str, Any]] = {}
    new_pods: dict[str, dict[str, Any]] = {}
    hpa_states = []
    samples_after_t1 = 0
    for sample in sorted((root / "k8s-raw").glob("sample-*")):
        if not (sample / "receipt.json").exists():
            continue
        receipt = load_json(sample / "receipt.json")
        captured = parse_time(receipt["captured_at_utc"])
        if captured < t1:
            continue
        samples_after_t1 += 1
        events = load_json(sample / "events.json")
        for event in events.get("items") or []:
            involved = event.get("involvedObject") or {}
            stamp = event_time(event)
            if (
                event.get("reason") == "SuccessfulRescale"
                and involved.get("kind") == "HorizontalPodAutoscaler"
                and involved.get("name") == "processing-hpa"
                and stamp
                and parse_time(stamp) >= t1
            ):
                key = str((event.get("metadata") or {}).get("uid") or stamp)
                rescale_events[key] = {"occurred_at_utc": stamp, "message": event.get("message")}
        pods = load_json(sample / "pods.json")
        for pod in pods.get("items") or []:
            metadata = pod.get("metadata") or {}
            labels = metadata.get("labels") or {}
            name = str(metadata.get("name") or "")
            created = metadata.get("creationTimestamp")
            processing = (
                name.startswith("processing-")
                or labels.get("app") == "processing"
                or labels.get("app.kubernetes.io/name") == "processing"
            )
            if processing and created and parse_time(created) >= t1:
                key = str(metadata.get("uid") or name)
                new_pods[key] = {"name": name, "created_at_utc": created}
        hpas = load_json(sample / "hpa.json")
        hpa = next(
            (item for item in hpas.get("items") or [] if (item.get("metadata") or {}).get("name") == "processing-hpa"),
            None,
        )
        if hpa:
            spec = hpa.get("spec") or {}
            status = hpa.get("status") or {}
            hpa_states.append(
                {
                    "captured_at_utc": receipt["captured_at_utc"],
                    "min": int(spec.get("minReplicas", 0)),
                    "max": int(spec.get("maxReplicas", 0)),
                    "current": int(status.get("currentReplicas", 0)),
                    "desired": int(status.get("desiredReplicas", 0)),
                }
            )

    if samples_after_t1 < 2:
        raise ValueError("insufficient raw samples after T1")
    if rescale_events:
        raise ValueError(f"unexpected post-T1 HPA rescale events: {list(rescale_events.values())}")
    if new_pods:
        raise ValueError(f"unexpected post-T1 processing Pods: {list(new_pods.values())}")
    if not hpa_states or any(
        row["min"] != 1 or row["max"] != 5 or row["current"] != 1 or row["desired"] != 1
        for row in hpa_states
    ):
        raise ValueError("HPA did not remain at the 1/5/1/1 no-scale baseline")

    return {
        "schema": "NET470-RBAAC-S6-NO-SCALE-STAGE-ASSESSMENT-R01",
        "qualification": "QUALIFIED_NO_SCALE_NO_RECOVERY_PATH_NOT_COMPLETE_T0_T8",
        "episode_id": action.get("episode_id"),
        "arm": action.get("arm"),
        "qualified_no_scale_episode": True,
        "observed_boundaries": ["T0", "T1"],
        "stage_status": {
            "T2_T7": "STRUCTURALLY_NOT_APPLICABLE_NO_SCALE_OUT",
            "T8": "NOT_APPLICABLE_NO_BREACH_TO_RECOVER_FROM",
        },
        "sustained_complete_good_windows": int(trigger["consecutive_complete_good_windows"]),
        "post_t1_hpa_rescale_events": 0,
        "post_t1_processing_pods_created": 0,
        "post_t1_raw_samples": samples_after_t1,
        "hpa_state_observations": len(hpa_states),
        "scenario_setup_mutations": 0,
        "kubernetes_mutations_by_rbaac": 0,
        "complete_t0_t8": False,
        "claim_boundary": "Valid no-action/no-scale decision evidence; not a complete T0-T8 recovery episode.",
        "audited_at_utc": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--episode-root", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    result = audit(args.episode_root)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print("NO_SCALE_EPISODE_QUALIFIED=TRUE")
    print("T2_T7_STATUS=STRUCTURALLY_NOT_APPLICABLE_NO_SCALE_OUT")
    print("T8_STATUS=NOT_APPLICABLE_NO_BREACH_TO_RECOVER_FROM")
    print(f"OUTPUT={args.output}")


if __name__ == "__main__":
    main()
