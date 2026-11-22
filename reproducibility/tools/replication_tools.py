"""Validate RBAAC episodes and continuously rebuild replication summaries.

This module is deliberately independent of matplotlib so that admission and
checkpointing continue to work even when plotting dependencies are unavailable.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import statistics
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

PHASES = ("high-challenge", "low-recovery", "post-observation")
TARGET_METRIC = {
    "S1_T1_T2": "t1_t2_seconds",
    "S2_T3_T6": "t3_t6_seconds",
    "S3_T6_T7": "t6_t7_seconds",
    "S4_T7_T8": "t7_t8_seconds",
    "S5_CAPACITY": "t7_t8_seconds",
    "S6_NO_ACTION": "t0_t1_seconds",
}
ACCEPTED_DECISIONS = {
    ("S1_T1_T2", "C2"): {"COUNTERFACTUAL_ELIGIBLE_NO_MUTATION", "NO_ACTION_T2_WITHIN_BUDGET"},
    ("S1_T1_T2", "RBAAC"): {"ACTION_EXECUTED_T1T2_BUDGET_EXCEEDED", "NO_ACTION_T2_WITHIN_BUDGET"},
    ("S2_T3_T6", "C2"): {"BASELINE_NO_CONTROLLER_MUTATION"},
    ("S2_T3_T6", "RBAAC"): {"NO_ACTION_PROVISIONING_DELAY_NOT_SHORTENABLE_ON_ACTIVE_POD"},
    ("S3_T6_T7", "C2"): {"BASELINE_FIXED_DELAY_SCENARIO_RELEASE"},
    ("S3_T6_T7", "RBAAC"): {"ACTION_EXECUTED_TARGETED_READY_POD_ACTIVATION"},
    ("S4_T7_T8", "C2"): {"COUNTERFACTUAL_ELIGIBLE_NO_MUTATION"},
    ("S4_T7_T8", "RBAAC"): {"ACTION_EXECUTED_QUEUE_AWARE_BOUNDED_CAPACITY_BURST"},
    ("S5_CAPACITY", "C2"): {"COUNTERFACTUAL_CAPACITY_EXHAUSTED_NO_MUTATION"},
    ("S5_CAPACITY", "RBAAC"): {"NO_ACTION_CAPACITY_EXHAUSTED"},
    ("S6_NO_ACTION", "C2"): {"BASELINE_NO_ACTION_SLO_COMPLIANT"},
    ("S6_NO_ACTION", "RBAAC"): {"NO_ACTION_NECESSARY_SLO_COMPLIANT_NO_SCALE"},
}


def load_json(path: Path, default: Any = None) -> Any:
    if not path.is_file():
        return default
    return json.loads(path.read_text(encoding="utf-8-sig"))


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    rows: list[dict[str, Any]] = []
    for number, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
        if not line.strip():
            continue
        value = json.loads(line)
        if not isinstance(value, dict):
            raise ValueError(f"JSONL_OBJECT_REQUIRED:{path}:{number}")
        rows.append(value)
    return rows


def as_rows(value: Any) -> list[dict[str, Any]]:
    if isinstance(value, dict):
        return [value]
    if isinstance(value, list):
        return [row for row in value if isinstance(row, dict)]
    return []


def parse_time(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError(f"TIMEZONE_MISSING:{value}")
    return parsed.astimezone(timezone.utc)


def delta(left: datetime | None, right: datetime | None) -> float | None:
    if left is None or right is None:
        return None
    return round((right - left).total_seconds(), 6)


def phase_evidence(root: Path) -> tuple[list[dict[str, Any]], datetime | None]:
    windows: list[dict[str, Any]] = []
    final_end = None
    for phase in PHASES:
        observation = root / "phases" / phase / "observation"
        summary = load_json(observation / "summary.json", {})
        reconciled = load_json(observation / "final-reconciliation.json", [])
        if not isinstance(summary, dict) or not isinstance(reconciled, list):
            continue
        start = parse_time(summary.get("actual_phase_start_utc"))
        if start is None:
            continue
        for index, row in enumerate(reconciled):
            if not isinstance(row, dict):
                continue
            end = datetime.fromtimestamp(start.timestamp() + (index + 1) * 15, timezone.utc)
            windows.append({
                "phase": phase,
                "index": index,
                "end": end,
                "good": row.get("final_slo_good") is True,
                "expected": row.get("expected"),
                "recorded": row.get("recorded"),
                "fully_recorded": row.get("fully_recorded"),
            })
        if reconciled:
            final_end = datetime.fromtimestamp(start.timestamp() + len(reconciled) * 15, timezone.utc)
    return windows, final_end


def recovery_evidence(root: Path) -> dict[str, Any]:
    reconciliation = load_json(root / "episode-final-reconciliation.json", {})
    windows, final_end = phase_evidence(root)
    if isinstance(reconciliation, dict) and "breach_confirmed_final" in reconciliation:
        return {
            "breach": parse_time(reconciliation.get("breach_at_utc")),
            "recovery": parse_time(reconciliation.get("recovery_at_utc")),
            "breach_confirmed": reconciliation.get("breach_confirmed_final") is True,
            "recovery_confirmed": reconciliation.get("recovery_confirmed_final") is True,
            "windows": windows,
            "followup_end": final_end,
        }
    bad = good = 0
    breach = recovered = None
    previous_phase = None
    for row in windows:
        if previous_phase is not None and row["phase"] != previous_phase:
            bad = good = 0
        if row["good"]:
            good += 1
            bad = 0
        else:
            bad += 1
            good = 0
        if row["phase"] == "high-challenge" and breach is None and bad >= 2:
            breach = row["end"]
        if row["phase"] != "high-challenge" and breach is not None and recovered is None and good >= 8:
            recovered = row["end"]
        previous_phase = row["phase"]
    return {
        "breach": breach,
        "recovery": recovered,
        "breach_confirmed": breach is not None,
        "recovery_confirmed": recovered is not None,
        "windows": windows,
        "followup_end": final_end,
    }


def hpa_current(document: Any) -> int | None:
    if not isinstance(document, dict):
        return None
    items = document.get("items")
    if not isinstance(items, list):
        items = [document]
    for item in items:
        if isinstance(item, dict) and item.get("metadata", {}).get("name") == "processing-hpa":
            value = item.get("status", {}).get("currentReplicas")
            return None if value is None else int(value)
    return None


def replica_seconds(root: Path, start: datetime | None, end: datetime | None) -> float | None:
    if start is None or end is None or end <= start:
        return None
    samples: list[tuple[datetime, int]] = []
    for directory in sorted((root / "k8s-raw").glob("sample-*")):
        receipt = load_json(directory / "receipt.json", {})
        captured = parse_time(receipt.get("captured_at_utc") if isinstance(receipt, dict) else None)
        current = hpa_current(load_json(directory / "hpa.json"))
        if captured is not None and current is not None:
            samples.append((captured, current))
    if not samples:
        return None
    samples.sort()
    before = [item for item in samples if item[0] <= start]
    current = before[-1][1] if before else samples[0][1]
    cursor = start
    total = 0.0
    for timestamp, replicas in samples:
        if timestamp <= start:
            continue
        if timestamp >= end:
            break
        total += current * (timestamp - cursor).total_seconds()
        cursor = timestamp
        current = replicas
    total += current * (end - cursor).total_seconds()
    return round(total, 6)


def validate_episode(root: Path, scenario: str, arm: str, block: int) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    if scenario not in TARGET_METRIC:
        errors.append(f"UNKNOWN_SCENARIO:{scenario}")
    if arm not in ("C2", "RBAAC"):
        errors.append(f"UNKNOWN_ARM:{arm}")
    if not root.is_dir():
        errors.append("EPISODE_DIRECTORY_MISSING")
        return {"valid": False, "errors": errors, "warnings": warnings, "episode_path": str(root)}

    events = load_jsonl(root / "canonical-stage-events.jsonl")
    boundaries = [str(row.get("boundary")) for row in events]
    expected_prefix = [f"T{i}" for i in range(len(boundaries))]
    if boundaries != expected_prefix:
        errors.append(f"NONSEQUENTIAL_BOUNDARIES:{boundaries}")
    times = {str(row.get("boundary")): parse_time(row.get("occurred_at_utc")) for row in events}

    outcomes = as_rows(load_json(root / "workload-outcomes.json"))
    if len(outcomes) != 3:
        errors.append(f"EXPECTED_THREE_WORKLOAD_OUTCOMES_FOUND_{len(outcomes)}")
    scheduled = successful = failed = 0
    for row in outcomes:
        try:
            phase_scheduled = int(row.get("scheduled", -1))
            phase_successful = int(row.get("successful", -1))
            phase_failed = int(row.get("failed", -1))
        except (TypeError, ValueError):
            errors.append("NONINTEGER_WORKLOAD_OUTCOME")
            continue
        if min(phase_scheduled, phase_successful, phase_failed) < 0 or phase_successful + phase_failed != phase_scheduled:
            errors.append(f"UNACCOUNTED_OUTCOMES:{row.get('phase')}")
        scheduled += max(0, phase_scheduled)
        successful += max(0, phase_successful)
        failed += max(0, phase_failed)

    action = load_json(root / "rbaac-action-record.json", {})
    if not isinstance(action, dict) or not action:
        errors.append("ACTION_RECORD_MISSING")
        action = {}
    recorded_arm = str(action.get("arm", ""))
    if recorded_arm and recorded_arm != arm:
        errors.append(f"ARM_MISMATCH:{recorded_arm}:{arm}")
    decision = str(action.get("decision", ""))
    decision_correct = decision in ACCEPTED_DECISIONS.get((scenario, arm), set())
    if not decision_correct:
        warnings.append(f"DECISION_NOT_IN_PREDECLARED_SET:{decision}")
    mutations = int(action.get("kubernetes_mutations_by_rbaac", 0) or 0)
    restoration = action.get("restoration_verified")
    restoration_field = "restoration_verified"
    if restoration is None and scenario == "S3_T6_T7":
        restore_files = [root / "s3-restore-deployment-patch.json", root / "s3-restore-service-patch.json"]
        if (action.get("scenario_restoration_verified") is True
                and parse_time(action.get("scenario_restored_at_utc")) is not None
                and all(path.is_file() for path in restore_files)):
            restoration = True
            restoration_field = "scenario_restoration_verified+timestamp+restore_patches"
            warnings.append("S3_SCENARIO_SPECIFIC_RESTORATION_EVIDENCE_ACCEPTED")
    if restoration is False:
        errors.append("RESTORATION_EXPLICITLY_NOT_VERIFIED")
    elif restoration is None and mutations > 0:
        errors.append("RESTORATION_EVIDENCE_MISSING_FOR_MUTATION")

    recovery = recovery_evidence(root)
    watcher = load_json(root / "online-t0t8-watcher-status.json", {})
    if isinstance(watcher, dict) and watcher.get("errors"):
        errors.append("WATCHER_ERRORS:" + "|".join(str(value) for value in watcher["errors"]))
    if scenario == "S6_NO_ACTION":
        assessment = load_json(root / "no-scale-stage-assessment.json", {})
        if not isinstance(assessment, dict) or assessment.get("qualified_no_scale_episode") is not True:
            errors.append("NO_SCALE_ASSESSMENT_NOT_QUALIFIED")
        if boundaries != ["T0", "T1"]:
            errors.append(f"NO_SCALE_BOUNDARIES_INVALID:{boundaries}")
        admission = "VALID_NO_SCALE"
    else:
        complete = boundaries == [f"T{i}" for i in range(9)]
        valid_censor = (
            boundaries == [f"T{i}" for i in range(8)]
            and isinstance(watcher, dict)
            and watcher.get("right_censored") is True
            and watcher.get("missing_boundaries") == ["T8"]
            and recovery["breach_confirmed"]
            and not recovery["recovery_confirmed"]
        )
        if not complete and not valid_censor:
            errors.append(f"STAGE_ADMISSION_FAILED:{boundaries}")
        admission = "VALID_COMPLETE_T0_T8" if complete else "VALID_RIGHT_CENSORED_T8"
        if valid_censor:
            warnings.append("VALID_RIGHT_CENSORED_T8")

    for window in recovery["windows"]:
        expected = window.get("expected")
        recorded = window.get("recorded")
        if expected is not None and recorded is not None and int(expected) != int(recorded):
            errors.append(f"INCOMPLETE_WINDOW:{window['phase']}:{window['index']}")
        if window.get("fully_recorded") is False:
            errors.append(f"WINDOW_NOT_FULLY_RECORDED:{window['phase']}:{window['index']}")

    breach = recovery["breach"]
    recovered = recovery["recovery"]
    followup_end = recovery["followup_end"]
    violation = None
    censored = False
    if breach is not None:
        if recovered is not None:
            violation = delta(breach, recovered)
        elif followup_end is not None and followup_end >= breach:
            violation = delta(breach, followup_end)
            censored = True
    start = times.get("T0")
    replica_cost = replica_seconds(root, start, followup_end)
    if replica_cost is None and scenario != "S6_NO_ACTION":
        warnings.append("REPLICA_SECONDS_UNAVAILABLE")

    metrics = {
        "t0_t1_seconds": delta(times.get("T0"), times.get("T1")),
        "t1_t2_seconds": delta(times.get("T1"), times.get("T2")),
        "t3_t6_seconds": delta(times.get("T3"), times.get("T6")),
        "t6_t7_seconds": delta(times.get("T6"), times.get("T7")),
        "t7_t8_seconds": delta(times.get("T7"), times.get("T8")),
        "t0_t8_seconds": delta(times.get("T0"), times.get("T8")),
    }
    return {
        "scenario": scenario,
        "block": block,
        "arm": arm,
        "episode": root.name,
        "episode_path": str(root.resolve()),
        "valid": not errors,
        "admission": admission,
        "boundaries": ",".join(boundaries),
        "target_metric": TARGET_METRIC.get(scenario),
        **metrics,
        "breach_confirmed": recovery["breach_confirmed"],
        "recovery_confirmed": recovery["recovery_confirmed"],
        "violation_seconds_or_censored": violation,
        "recovery_right_censored": censored,
        "scheduled": scheduled,
        "successful": successful,
        "failed": failed,
        "completion_rate": None if scheduled == 0 else round(successful / scheduled, 9),
        "replica_seconds": replica_cost,
        "decision": decision,
        "decision_correct": decision_correct,
        "rbaac_mutations": mutations,
        "restoration_verified": restoration,
        "restoration_evidence_field": restoration_field,
        "errors": errors,
        "warnings": warnings,
    }


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, indent=2, sort_keys=True), encoding="utf-8")
    temporary.replace(path)


def write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fields: list[str] = []
    for row in rows:
        for key in row:
            if key not in fields and key not in {"errors", "warnings"}:
                fields.append(key)
    temporary = path.with_suffix(path.suffix + ".tmp")
    with temporary.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    temporary.replace(path)


def read_receipts(receipts: Path) -> list[dict[str, Any]]:
    rows = []
    for path in sorted(receipts.glob("*.json")):
        value = load_json(path, {})
        if isinstance(value, dict) and value.get("valid") is True:
            rows.append(value)
    return sorted(rows, key=lambda row: (str(row["scenario"]), int(row["block"]), str(row["arm"])))


def summarize(receipts: Path, output: Path) -> None:
    episodes = read_receipts(receipts)
    write_csv(output / "replication-episode-summary.csv", episodes)
    grouped: dict[tuple[str, int], dict[str, dict[str, Any]]] = defaultdict(dict)
    for row in episodes:
        grouped[(str(row["scenario"]), int(row["block"]))][str(row["arm"])] = row
    pairs: list[dict[str, Any]] = []
    for (scenario, block), arms in sorted(grouped.items()):
        if set(arms) != {"C2", "RBAAC"}:
            continue
        target = TARGET_METRIC[scenario]
        c2, treatment = arms["C2"], arms["RBAAC"]
        pair: dict[str, Any] = {"scenario": scenario, "block": block, "target_metric": target}
        for metric in ("t0_t8_seconds", "t1_t2_seconds", "t3_t6_seconds", "t6_t7_seconds",
                       "t7_t8_seconds", "violation_seconds_or_censored", "completion_rate", "replica_seconds"):
            left, right = c2.get(metric), treatment.get(metric)
            pair[f"c2_{metric}"] = left
            pair[f"rbaac_{metric}"] = right
            pair[f"difference_{metric}"] = None if left is None or right is None else round(float(right) - float(left), 6)
        pair["target_difference_seconds"] = pair.get(f"difference_{target}")
        baseline = c2.get(target)
        difference = pair["target_difference_seconds"]
        pair["target_percent_change"] = None if baseline in (None, 0) or difference is None else round(100 * difference / float(baseline), 3)
        pairs.append(pair)
    write_csv(output / "replication-paired-summary.csv", pairs)

    arm_groups: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for row in episodes:
        arm_groups[(str(row["scenario"]), str(row["arm"]))].append(row)
    scenario_rows = []
    for (scenario, arm), group in sorted(arm_groups.items()):
        target = TARGET_METRIC[scenario]
        values = [float(row[target]) for row in group if row.get(target) is not None]
        scheduled = sum(int(row["scheduled"]) for row in group)
        successful = sum(int(row["successful"]) for row in group)
        scenario_rows.append({
            "scenario": scenario,
            "arm": arm,
            "n": len(group),
            "target_metric": target,
            "target_mean_seconds": None if not values else round(statistics.fmean(values), 6),
            "target_median_seconds": None if not values else round(statistics.median(values), 6),
            "target_sd_seconds": None if len(values) < 2 else round(statistics.stdev(values), 6),
            "scheduled": scheduled,
            "successful": successful,
            "completion_rate": None if scheduled == 0 else round(successful / scheduled, 9),
            "decision_correct": sum(bool(row["decision_correct"]) for row in group),
            "rbaac_mutations": sum(int(row["rbaac_mutations"]) for row in group),
        })
    write_csv(output / "replication-scenario-summary.csv", scenario_rows)
    manifest = {
        "schema": "NET470-RBAAC-REPLICATION-SERIES-R18",
        "valid_episodes": len(episodes),
        "complete_matched_blocks": len(pairs),
        "scenario_valid_episodes": {scenario: sum(row["scenario"] == scenario for row in episodes) for scenario in TARGET_METRIC},
        "scenario_complete_blocks": {scenario: sum(row["scenario"] == scenario for row in pairs) for scenario in TARGET_METRIC},
        "generated_at_utc": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
    }
    write_json(output / "replication-manifest.json", manifest)


def main() -> int:
    parser = argparse.ArgumentParser()
    subparsers = parser.add_subparsers(dest="command", required=True)
    validate = subparsers.add_parser("validate")
    validate.add_argument("--episode", type=Path, required=True)
    validate.add_argument("--scenario", choices=sorted(TARGET_METRIC), required=True)
    validate.add_argument("--arm", choices=("C2", "RBAAC"), required=True)
    validate.add_argument("--block", type=int, required=True)
    validate.add_argument("--receipt", type=Path, required=True)
    summary = subparsers.add_parser("summarize")
    summary.add_argument("--receipts", type=Path, required=True)
    summary.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "validate":
        try:
            result = validate_episode(args.episode.resolve(), args.scenario, args.arm, args.block)
        except Exception as exc:  # preserve a machine-readable failure receipt
            result = {"valid": False, "episode_path": str(args.episode), "errors": [f"VALIDATOR_EXCEPTION:{type(exc).__name__}:{exc}"], "warnings": []}
        write_json(args.receipt, result)
        print(f"EPISODE_VALIDATION={'VALID' if result['valid'] else 'INVALID'} SCENARIO={args.scenario} BLOCK={args.block} ARM={args.arm}")
        for error in result.get("errors", []):
            print(f"ERROR={error}")
        for warning in result.get("warnings", []):
            print(f"WARNING={warning}")
        return 0 if result["valid"] else 2
    summarize(args.receipts.resolve(), args.output.resolve())
    print(f"REPLICATION_SUMMARY_UPDATED={args.output.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
