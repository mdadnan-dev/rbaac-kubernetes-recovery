"""Retrospective reconciliation that preserves failures and censoring.

All scheduled outcomes must be recorded for a window to be observed. Request
failures make that window SLO-bad; they do not make its evidence disappear.
Windows with missing records are retained as right-censored and cannot earn
breach or recovery streak credit. This module never mutates Kubernetes.
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

PHASES = ("high-challenge", "low-recovery", "post-observation")


def parse_time(value: str) -> datetime:
    if not isinstance(value, str):
        raise ValueError("missing time")
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("naive time")
    return parsed.astimezone(timezone.utc)


def reconcile(root: Path) -> dict:
    root = Path(root).resolve()
    records, phase_stats = [], []
    bad = good = 0
    breach_at = recovery_at = prior_end = None
    censored_windows = failed_requests = scheduled_requests = 0

    for phase in PHASES:
        observation = root / "phases" / phase / "observation"
        summary = json.loads((observation / "summary.json").read_text(encoding="utf-8"))
        windows = json.loads((observation / "final-reconciliation.json").read_text(encoding="utf-8"))
        if summary.get("status") != "COMPLETE_FINAL_COVERAGE":
            raise ValueError(f"{phase}: incomplete final coverage")
        if summary.get("collector_errors"):
            raise ValueError(f"{phase}: collector errors")
        if len(windows) != int(summary.get("expected_windows")):
            raise ValueError(f"{phase}: wrong window count")
        if int(summary.get("request_records_first_seen")) != int(summary.get("expected_records")):
            raise ValueError(f"{phase}: missing request outcomes")

        start = parse_time(summary["actual_phase_start_utc"])
        if prior_end is not None and start < prior_end:
            raise ValueError("overlapping phase timestamps")
        gap = None if prior_end is None else (start - prior_end).total_seconds()
        if gap is not None and gap > 0.001:
            good = bad = 0

        phase_failed = phase_scheduled = phase_censored = 0
        for index, window in enumerate(windows):
            if int(window["window_index"]) != index:
                raise ValueError(f"{phase}: bad window index")
            expected = int(window["expected"])
            recorded = int(window["recorded"])
            completed = int(window["completed"])
            failed = max(0, expected - completed)
            phase_scheduled += expected
            phase_failed += failed
            observed = recorded == expected and window.get("fully_recorded") is True
            end = start.timestamp() + (index + 1) * 15

            if not observed:
                phase_censored += 1
                censored_windows += 1
                good = bad = 0
                records.append({
                    "phase": phase, "window": index, "status": "RIGHT_CENSORED",
                    "expected": expected, "recorded": recorded,
                    "completed": completed, "failed": failed,
                    "p95_ms": window.get("p95_ms"), "final_slo_good": None,
                    "breach_confirmed_final": breach_at is not None,
                    "recovery_confirmed_final": recovery_at is not None,
                })
                continue

            good_window = window.get("final_slo_good") is True and failed == 0
            if good_window:
                good += 1
                bad = 0
            else:
                bad += 1
                good = 0
            if phase == "high-challenge" and breach_at is None and bad >= 2:
                breach_at = datetime.fromtimestamp(end, timezone.utc).isoformat().replace("+00:00", "Z")
            if phase != "high-challenge" and breach_at is not None and recovery_at is None and good >= 8:
                recovery_at = datetime.fromtimestamp(end, timezone.utc).isoformat().replace("+00:00", "Z")
            records.append({
                "phase": phase, "window": index, "status": "OBSERVED",
                "expected": expected, "recorded": recorded,
                "completed": completed, "failed": failed,
                "completion_rate": None if expected == 0 else completed / expected,
                "p95_ms": window.get("p95_ms"), "final_slo_good": good_window,
                "breach_confirmed_final": breach_at is not None,
                "recovery_confirmed_final": recovery_at is not None,
            })

        scheduled_requests += phase_scheduled
        failed_requests += phase_failed
        phase_stats.append({
            "phase": phase, "start_utc": summary["actual_phase_start_utc"],
            "request_records": summary["request_records_first_seen"],
            "expected_records": summary["expected_records"],
            "windows": len(windows), "right_censored_windows": phase_censored,
            "scheduled_window_requests": phase_scheduled,
            "failed_window_requests": phase_failed,
            "gap_since_previous_seconds": None if gap is None else round(gap, 6),
        })
        prior_end = datetime.fromtimestamp(start.timestamp() + len(windows) * 15, timezone.utc)
        if phase == "high-challenge":
            good = 0

    action_path = root / "rbaac-action-record.json"
    mutations = 0
    if action_path.is_file():
        action = json.loads(action_path.read_text(encoding="utf-8-sig"))
        mutations = int(action.get("kubernetes_mutations_by_rbaac", 0))

    return {
        "schema": "RBAAC-V1-OUTCOME-AWARE-EPISODE-RECONCILIATION-R01",
        "qualification": "RETROSPECTIVE_FINAL_WITH_FAILURES_AND_CENSORING_NOT_ONLINE_DIAGNOSIS",
        "phases": phase_stats, "final_windows": records,
        "breach_confirmed_final": breach_at is not None, "breach_at_utc": breach_at,
        "recovery_confirmed_final": recovery_at is not None, "recovery_at_utc": recovery_at,
        "right_censored_windows": censored_windows,
        "scheduled_window_requests": scheduled_requests,
        "failed_window_requests": failed_requests,
        "window_completion_rate": None if scheduled_requests == 0 else (scheduled_requests - failed_requests) / scheduled_requests,
        "live_actions_authorized": False,
        "kubernetes_mutations_by_rbaac": mutations,
        "limitations": [
            "Retrospective final-window timestamps are not collector availability timestamps",
            "Request failures are observed SLO-bad outcomes, not missing evidence",
            "Windows with missing records are right-censored and earn no streak credit",
            "Online T0-T8 attribution is supplied by the separate canonical event audit",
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
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print("OUTCOME_AWARE_RECONCILIATION=PASS")
    print(f"RIGHT_CENSORED_WINDOWS={result['right_censored_windows']}")
    print(f"FAILED_WINDOW_REQUESTS={result['failed_window_requests']}")
    print("OUTPUT=" + str(args.output))


if __name__ == "__main__":
    main()
