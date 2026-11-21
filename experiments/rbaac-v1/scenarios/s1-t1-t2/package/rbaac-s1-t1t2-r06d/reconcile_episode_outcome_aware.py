"""Outcome-aware retrospective reconciliation for the S1 matched experiment.

Every scheduled request must be recorded, but a recorded request error remains
an experimental outcome. It does not make an otherwise complete SLO window
structurally incomplete. This script is read-only apart from its output file.
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

PHASES = ("high-challenge", "low-recovery", "post-observation")


def parse_time(value: object) -> datetime:
    if not isinstance(value, str):
        raise ValueError("missing time")
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("naive time")
    return parsed.astimezone(timezone.utc)


def load_json(path: Path) -> object:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def load_outcomes(root: Path) -> dict[str, dict]:
    document = load_json(root / "workload-outcomes.json")
    rows = document if isinstance(document, list) else [document]
    by_phase: dict[str, dict] = {}
    for row in rows:
        if not isinstance(row, dict) or row.get("phase") not in PHASES:
            raise ValueError("invalid workload outcome row")
        phase = str(row["phase"])
        if phase in by_phase:
            raise ValueError(f"{phase}: duplicate workload outcome")
        scheduled = int(row.get("scheduled", -1))
        successful = int(row.get("successful", -1))
        failed = int(row.get("failed", -1))
        if min(scheduled, successful, failed) < 0:
            raise ValueError(f"{phase}: negative or missing outcome count")
        if successful + failed != scheduled:
            raise ValueError(f"{phase}: unaccounted workload outcomes")
        by_phase[phase] = row
    if set(by_phase) != set(PHASES):
        raise ValueError("expected exactly three phase outcomes")
    return by_phase


def reconcile(root: Path) -> dict:
    root = root.resolve()
    outcomes = load_outcomes(root)
    records: list[dict] = []
    phase_stats: list[dict] = []
    bad_streak = 0
    good_streak = 0
    breach_at = None
    recovery_at = None
    prior_end = None
    failed_window_requests = 0

    for phase in PHASES:
        observation = root / "phases" / phase / "observation"
        summary = load_json(observation / "summary.json")
        windows = load_json(observation / "final-reconciliation.json")
        if not isinstance(summary, dict) or not isinstance(windows, list):
            raise ValueError(f"{phase}: malformed reconciliation evidence")
        if summary.get("status") != "COMPLETE_FINAL_COVERAGE":
            raise ValueError(f"{phase}: incomplete final coverage")
        if summary.get("collector_errors"):
            raise ValueError(f"{phase}: collector errors")
        if len(windows) != int(summary.get("expected_windows", -1)):
            raise ValueError(f"{phase}: wrong window count")

        start = parse_time(summary.get("actual_phase_start_utc"))
        if prior_end is not None and start < prior_end:
            raise ValueError("overlapping phase timestamps")
        if prior_end is not None and (start - prior_end).total_seconds() > 0.001:
            good_streak = 0
            bad_streak = 0

        phase_failed = 0
        for index, window in enumerate(windows):
            if not isinstance(window, dict) or int(window.get("window_index", -1)) != index:
                raise ValueError(f"{phase}: bad window index")
            expected = int(window.get("expected", -1))
            recorded = int(window.get("recorded", -1))
            completed = int(window.get("completed", -1))
            if expected < 0 or recorded != expected or not (0 <= completed <= recorded):
                raise ValueError(f"{phase}: incomplete window {index}")
            if window.get("fully_recorded") is not True:
                raise ValueError(f"{phase}: window {index} not fully recorded")

            failed = recorded - completed
            explicit_failed = window.get("failed")
            if explicit_failed is not None and int(explicit_failed) != failed:
                raise ValueError(f"{phase}: inconsistent failed count in window {index}")
            phase_failed += failed
            failed_window_requests += failed

            end = start.timestamp() + (index + 1) * 15
            good_window = window.get("final_slo_good") is True
            if good_window:
                good_streak += 1
                bad_streak = 0
            else:
                bad_streak += 1
                good_streak = 0
            if phase == "high-challenge" and breach_at is None and bad_streak >= 2:
                breach_at = datetime.fromtimestamp(end, timezone.utc).isoformat().replace("+00:00", "Z")
            if phase != "high-challenge" and breach_at is not None and recovery_at is None and good_streak >= 8:
                recovery_at = datetime.fromtimestamp(end, timezone.utc).isoformat().replace("+00:00", "Z")
            records.append({
                "phase": phase,
                "window": index,
                "expected": expected,
                "completed": completed,
                "failed": failed,
                "p95_ms": window.get("p95_ms"),
                "final_slo_good": good_window,
                "breach_confirmed_final": breach_at is not None,
                "recovery_confirmed_final": recovery_at is not None,
            })

        expected_failed = int(outcomes[phase]["failed"])
        if phase_failed != expected_failed:
            raise ValueError(
                f"{phase}: window failures {phase_failed} do not match workload failures {expected_failed}"
            )
        phase_stats.append({
            "phase": phase,
            "start_utc": summary["actual_phase_start_utc"],
            "request_records": int(summary["request_records_first_seen"]),
            "expected_records": int(summary["expected_records"]),
            "windows": len(windows),
            "successful_requests": int(outcomes[phase]["successful"]),
            "failed_requests": expected_failed,
            "completion_rate": outcomes[phase].get("completion_rate"),
            "gap_since_previous_seconds": None if prior_end is None else round((start - prior_end).total_seconds(), 6),
        })
        prior_end = datetime.fromtimestamp(start.timestamp() + len(windows) * 15, timezone.utc)
        if phase == "high-challenge":
            good_streak = 0

    return {
        "schema": "RBAAC-V1-OUTCOME-AWARE-RETROSPECTIVE-EPISODE-RECONCILIATION-R02",
        "qualification": "RETROSPECTIVE_FINAL_ONLY_NOT_ONLINE_DIAGNOSIS",
        "phases": phase_stats,
        "final_windows": records,
        "breach_confirmed_final": breach_at is not None,
        "breach_at_utc": breach_at,
        "recovery_confirmed_final": recovery_at is not None,
        "recovery_at_utc": recovery_at,
        "right_censored_windows": 0,
        "failed_window_requests": failed_window_requests,
        "all_scheduled_outcomes_accounted": True,
        "live_actions_authorized": False,
        "kubernetes_mutations_by_rbaac": 0,
        "limitations": [
            "Final-window timestamps are not collector availability timestamps",
            "This reconciliation cannot authorize a live action",
            "Recorded request failures remain performance outcomes and are not silently excluded",
        ],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        raise SystemExit("OUTPUT_ALREADY_EXISTS")
    result = reconcile(args.root)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8") as handle:
        json.dump(result, handle, indent=2)
        handle.write("\n")
    print("OUTCOME_AWARE_RECONCILIATION=PASS")
    print(f"RIGHT_CENSORED_WINDOWS={result['right_censored_windows']}")
    print(f"FAILED_WINDOW_REQUESTS={result['failed_window_requests']}")
    print(f"OUTPUT={args.output}")


if __name__ == "__main__":
    main()
