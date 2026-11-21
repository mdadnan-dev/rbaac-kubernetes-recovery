#!/usr/bin/env python3
"""Build professor-requested metrics from the frozen RBAAC campaign.

The script is deliberately conservative: metrics that cannot be recovered from
the raw episode evidence are emitted as NOT_RECORDED/MISSING rather than being
inferred from aggregate tables.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path


EXPECTED_STAGE = {
    "S1_T1_T2": "T1_T2",
    "S2_T3_T6": "T3_T6",
    "S3_T6_T7": "T6_T7",
    "S4_T7_T8": "T7_T8",
    "S5_CAPACITY": "CAPACITY_EXHAUSTED",
    "S6_NO_ACTION": "NO_ACTION_NECESSARY",
}


def parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)


def truth(value: object) -> bool:
    return str(value).strip().lower() == "true"


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def write_csv(path: Path, rows: list[dict[str, object]], fields: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def resolve_episode(repo_root: Path, row: dict[str, str]) -> Path | None:
    candidates = [
        Path(row.get("episode_path", "")),
        repo_root / "data" / "rbaac-v1" / row["episode"],
    ]
    for candidate in candidates:
        if str(candidate) and candidate.exists():
            return candidate
    return None


def load_complete_windows(episode: Path) -> list[dict[str, object]]:
    # Repeated online observations may update the same window.  Retain the
    # latest complete record for each phase/window key.
    retained: dict[tuple[str, str, str], dict[str, object]] = {}
    pattern = "phases/*/observation/online-slo.jsonl"
    for source in sorted(episode.glob(pattern)):
        phase = source.parts[-3]
        with source.open("r", encoding="utf-8-sig") as handle:
            for line in handle:
                if not line.strip():
                    continue
                record = json.loads(line)
                if not truth(record.get("complete_asof")):
                    continue
                start = str(record.get("window_start_utc", ""))
                end = str(record.get("window_end_utc", ""))
                index = str(record.get("window_index_in_phase", ""))
                retained[(phase, index or start, end)] = record
    return list(retained.values())


def violation_area(
    windows: list[dict[str, object]],
    threshold_ms: float,
    breach: datetime | None,
    endpoint: datetime | None,
    default_window_seconds: float,
) -> tuple[float | None, int]:
    if not windows or breach is None or endpoint is None or endpoint <= breach:
        return None, 0
    total = 0.0
    used = 0
    for record in windows:
        start = parse_time(str(record.get("window_start_utc", "")))
        end = parse_time(str(record.get("window_end_utc", "")))
        if start is None:
            continue
        if end is None:
            from datetime import timedelta
            end = start + timedelta(seconds=default_window_seconds)
        overlap = (min(end, endpoint) - max(start, breach)).total_seconds()
        if overlap <= 0:
            continue
        try:
            p95 = float(record["p95_ms"])
        except (KeyError, TypeError, ValueError):
            continue
        total += max(0.0, (p95 - threshold_ms) / threshold_ms) * overlap
        used += 1
    return total, used


def find_diagnosed_stage(episode: Path | None) -> tuple[str, str]:
    if episode is None:
        return "NOT_RECORDED", "EPISODE_DIRECTORY_MISSING"
    source = episode / "rbaac-action-record.json"
    if not source.exists():
        return "NOT_RECORDED", "ACTION_RECORD_MISSING"
    document = json.loads(source.read_text(encoding="utf-8-sig"))
    queue: list[object] = [document]
    keys = {
        "diagnosed_stage", "dominant_stage", "dominant_bottleneck",
        "identified_stage", "selected_stage", "bottleneck_stage",
    }
    while queue:
        value = queue.pop()
        if isinstance(value, dict):
            for key, child in value.items():
                if key.lower() in keys and child not in (None, ""):
                    return str(child), f"rbaac-action-record.json:{key}"
                queue.append(child)
        elif isinstance(value, list):
            queue.extend(value)
    return "NOT_RECORDED", "NO_EXPLICIT_DIAGNOSIS_FIELD"


def mean(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo-root", type=Path, required=True)
    parser.add_argument("--master-table", type=Path, required=True)
    parser.add_argument("--paired-table", type=Path, required=True)
    parser.add_argument("--decision-table", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--slo-ms", type=float, default=123.472)
    parser.add_argument("--window-seconds", type=float, default=15.0)
    args = parser.parse_args()

    master = read_csv(args.master_table)
    episode_rows: list[dict[str, object]] = []
    diagnosis_rows: list[dict[str, object]] = []

    for row in master:
        episode = resolve_episode(args.repo_root, row)
        breach = parse_time(row.get("breach_at_utc"))
        recovery = parse_time(row.get("recovery_at_utc"))
        endpoint = recovery
        if endpoint is None and breach is not None:
            try:
                seconds = float(row.get("violation_seconds_or_censored", ""))
                from datetime import timedelta
                endpoint = breach + timedelta(seconds=seconds)
            except ValueError:
                endpoint = None
        windows = load_complete_windows(episode) if episode else []
        area, window_count = violation_area(
            windows, args.slo_ms, breach, endpoint, args.window_seconds
        )
        diagnosed, provenance = find_diagnosed_stage(episode)
        expected = EXPECTED_STAGE.get(row["scenario"], "UNKNOWN")
        diagnosis_correct: object = "NOT_ESTIMABLE"
        if diagnosed != "NOT_RECORDED":
            diagnosis_correct = diagnosed.upper().replace("-", "_") == expected

        episode_rows.append({
            "scenario": row["scenario"],
            "block": row["block"],
            "arm": row["arm"],
            "episode": row["episode"],
            "raw_episode_available": episode is not None,
            "complete_slo_windows_used": window_count,
            "normalized_violation_area_seconds": (
                "" if area is None else round(area, 6)
            ),
            "violation_area_status": "COMPUTED" if area is not None else "MISSING_RAW_WINDOWS",
            "violation_seconds_or_censored": row.get("violation_seconds_or_censored", ""),
            "recovery_right_censored": row.get("recovery_right_censored", ""),
        })
        diagnosis_rows.append({
            "scenario": row["scenario"],
            "block": row["block"],
            "arm": row["arm"],
            "episode": row["episode"],
            "expected_bottleneck": expected,
            "diagnosed_bottleneck": diagnosed,
            "diagnosis_correct": diagnosis_correct,
            "diagnosis_provenance": provenance,
            "decision": row.get("decision", ""),
            "decision_correct": row.get("decision_correct", ""),
        })

    by_scenario_arm: dict[tuple[str, str], list[dict[str, object]]] = defaultdict(list)
    for row in episode_rows:
        by_scenario_arm[(str(row["scenario"]), str(row["arm"]))].append(row)
    scenario_rows: list[dict[str, object]] = []
    for (scenario, arm), rows in sorted(by_scenario_arm.items()):
        values = [
            float(row["normalized_violation_area_seconds"])
            for row in rows if row["normalized_violation_area_seconds"] != ""
        ]
        scenario_rows.append({
            "scenario": scenario,
            "arm": arm,
            "episodes": len(rows),
            "episodes_with_violation_area": len(values),
            "mean_normalized_violation_area_seconds": (
                "" if not values else round(mean(values) or 0.0, 6)
            ),
            "status": "COMPLETE" if len(values) == len(rows) else "INCOMPLETE_RAW_EVIDENCE",
        })

    paired = read_csv(args.paired_table)
    credit_rows: list[dict[str, object]] = []
    for row in paired:
        scenario = row["scenario"]
        actionable = scenario in {"S1_T1_T2", "S3_T6_T7", "S4_T7_T8"}
        try:
            percent = float(row["target_percent_change"])
            credit: object = round(-percent / 100.0, 6) if actionable else "NOT_APPLICABLE"
        except ValueError:
            credit = "NOT_ESTIMABLE"
        credit_rows.append({
            "scenario": scenario,
            "block": row["block"],
            "target_metric": row.get("target_metric", ""),
            "target_difference_seconds": row.get("target_difference_seconds", ""),
            "target_percent_change": row.get("target_percent_change", ""),
            "recovery_credit": credit,
            "interpretation": (
                "POSITIVE_IS_TARGET_STAGE_REDUCTION" if actionable
                else "NO_ACTION_SCENARIO_NOT_ATTRIBUTABLE"
            ),
        })

    decision_rows = read_csv(args.decision_table)
    decision_correct = sum(truth(row.get("decision_correct")) for row in decision_rows)
    report = {
        "schema": "NET470-RBAAC-PROFESSOR-METRICS-R01",
        "slo_threshold_ms": args.slo_ms,
        "window_seconds": args.window_seconds,
        "episodes": len(master),
        "episodes_with_normalized_violation_area": sum(
            row["violation_area_status"] == "COMPUTED" for row in episode_rows
        ),
        "decision_correct": decision_correct,
        "decision_total": len(decision_rows),
        "diagnosis_accuracy_status": (
            "ESTIMABLE" if all(row["diagnosed_bottleneck"] != "NOT_RECORDED" for row in diagnosis_rows)
            else "NOT_ESTIMABLE_FROM_CURRENT_SCHEMA"
        ),
        "warning": "Decision correctness and bottleneck-diagnosis accuracy are distinct metrics.",
    }

    output = args.output_dir
    write_csv(output / "professor-metrics-episode.csv", episode_rows, list(episode_rows[0]))
    write_csv(output / "professor-metrics-scenario.csv", scenario_rows, list(scenario_rows[0]))
    write_csv(output / "diagnosis-action-correctness.csv", diagnosis_rows, list(diagnosis_rows[0]))
    write_csv(output / "recovery-credit.csv", credit_rows, list(credit_rows[0]))
    output.mkdir(parents=True, exist_ok=True)
    (output / "professor-metrics-report.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8"
    )
    print(f"PROFESSOR_METRICS_COMPLETE=TRUE OUTPUT={output}")
    print(f"VIOLATION_AREA_EPISODES={report['episodes_with_normalized_violation_area']}/{report['episodes']}")
    print(f"DECISION_CORRECT={decision_correct}/{len(decision_rows)}")
    print(f"DIAGNOSIS_ACCURACY={report['diagnosis_accuracy_status']}")


if __name__ == "__main__":
    main()
