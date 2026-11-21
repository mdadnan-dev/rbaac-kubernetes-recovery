"""Read-only consolidation, statistics, and figures for the NET470 RBAAC study."""
from __future__ import annotations

import argparse
import bisect
import csv
import json
import math
import random
import statistics
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

SLO_MS = 123.472
PHASES = ("high-challenge", "low-recovery", "post-observation")
SCENARIO_LABELS = {
    "S1_T1_T2": "S1: T1–T2",
    "S2_T3_T6": "S2: T3–T6",
    "S3_T6_T7": "S3: T6–T7",
    "S4_T7_T8": "S4: T7–T8",
    "S5_CAPACITY": "S5: Capacity",
    "S6_NO_ACTION": "S6: No action",
}
ARM_COLORS = {"C2": "#4C78A8", "RBAAC": "#E45756"}


def parse_time(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError(f"timezone missing: {value}")
    return parsed.astimezone(timezone.utc)


def iso(value: datetime | None) -> str | None:
    return None if value is None else value.isoformat().replace("+00:00", "Z")


def load_json(path: Path, default: Any = None) -> Any:
    if not path.is_file():
        return default
    return json.loads(path.read_text(encoding="utf-8-sig"))


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        if not line.strip():
            continue
        try:
            value = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            rows.append(value)
    return rows


def as_rows(value: Any) -> list[dict[str, Any]]:
    if isinstance(value, dict):
        return [value]
    if isinstance(value, list):
        return [row for row in value if isinstance(row, dict)]
    return []


def delta_seconds(left: datetime | None, right: datetime | None) -> float | None:
    if left is None or right is None:
        return None
    return round((right - left).total_seconds(), 6)


def mean(values: Iterable[float | int | None]) -> float | None:
    filtered = [float(value) for value in values if value is not None and math.isfinite(float(value))]
    return None if not filtered else statistics.fmean(filtered)


def median(values: Iterable[float | int | None]) -> float | None:
    filtered = [float(value) for value in values if value is not None and math.isfinite(float(value))]
    return None if not filtered else statistics.median(filtered)


def stdev(values: Iterable[float | int | None]) -> float | None:
    filtered = [float(value) for value in values if value is not None and math.isfinite(float(value))]
    return None if len(filtered) < 2 else statistics.stdev(filtered)


def round_or_none(value: float | None, digits: int = 6) -> float | None:
    return None if value is None or not math.isfinite(value) else round(value, digits)


def write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    fields: list[str] = []
    for row in rows:
        for key in row:
            if key not in fields:
                fields.append(key)
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def phase_evidence(root: Path) -> tuple[list[dict[str, Any]], datetime | None]:
    all_windows: list[dict[str, Any]] = []
    final_end = None
    for phase in PHASES:
        observation = root / "phases" / phase / "observation"
        summary = load_json(observation / "summary.json", {})
        windows = load_json(observation / "final-reconciliation.json", [])
        if not isinstance(summary, dict) or not isinstance(windows, list):
            continue
        start = parse_time(summary.get("actual_phase_start_utc"))
        if start is None:
            continue
        for index, window in enumerate(windows):
            if not isinstance(window, dict):
                continue
            end = start.timestamp() + (index + 1) * 15
            all_windows.append(
                {
                    "phase": phase,
                    "window": index,
                    "end": datetime.fromtimestamp(end, timezone.utc),
                    "good": window.get("final_slo_good") is True,
                    "p95_ms": window.get("p95_ms"),
                    "expected": window.get("expected"),
                    "recorded": window.get("recorded"),
                    "completed": window.get("completed"),
                    "fully_recorded": window.get("fully_recorded"),
                }
            )
        if windows:
            final_end = datetime.fromtimestamp(start.timestamp() + len(windows) * 15, timezone.utc)
    return all_windows, final_end


def retrospective_recovery(root: Path) -> dict[str, Any]:
    reconciliation = load_json(root / "episode-final-reconciliation.json", {})
    if isinstance(reconciliation, dict) and "breach_confirmed_final" in reconciliation:
        breach = parse_time(reconciliation.get("breach_at_utc"))
        recovery = parse_time(reconciliation.get("recovery_at_utc"))
        windows, final_end = phase_evidence(root)
        return {
            "breach": breach,
            "recovery": recovery,
            "breach_confirmed": reconciliation.get("breach_confirmed_final") is True,
            "recovery_confirmed": reconciliation.get("recovery_confirmed_final") is True,
            "followup_end": final_end,
            "windows": windows,
        }

    windows, final_end = phase_evidence(root)
    bad = 0
    good = 0
    breach = None
    recovery = None
    previous_phase = None
    for window in windows:
        phase = window["phase"]
        if previous_phase is not None and phase != previous_phase:
            bad = 0
            good = 0
        if window["good"]:
            good += 1
            bad = 0
        else:
            bad += 1
            good = 0
        if phase == "high-challenge" and breach is None and bad >= 2:
            breach = window["end"]
        if phase != "high-challenge" and breach is not None and recovery is None and good >= 8:
            recovery = window["end"]
        previous_phase = phase
    return {
        "breach": breach,
        "recovery": recovery,
        "breach_confirmed": breach is not None,
        "recovery_confirmed": recovery is not None,
        "followup_end": final_end,
        "windows": windows,
    }


def hpa_current(document: Any) -> int | None:
    if not isinstance(document, dict):
        return None
    items = document.get("items")
    if not isinstance(items, list):
        items = [document]
    for item in items:
        if not isinstance(item, dict):
            continue
        if item.get("metadata", {}).get("name") == "processing-hpa":
            value = item.get("status", {}).get("currentReplicas")
            return None if value is None else int(value)
    return None


def hpa_samples(root: Path) -> list[tuple[datetime, int]]:
    samples: list[tuple[datetime, int]] = []
    raw = root / "k8s-raw"
    if not raw.is_dir():
        return samples
    for directory in sorted(raw.glob("sample-*")):
        receipt = load_json(directory / "receipt.json", {})
        captured = parse_time(receipt.get("captured_at_utc") if isinstance(receipt, dict) else None)
        hpa = load_json(directory / "hpa.json")
        current = hpa_current(hpa)
        if captured is not None and current is not None:
            samples.append((captured, current))
    return sorted(samples)


def replica_seconds(samples: list[tuple[datetime, int]], start: datetime | None, end: datetime | None) -> float | None:
    if not samples or start is None or end is None or end <= start:
        return None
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


def evaluate_episode(spec: dict[str, Any], data_root: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    root = data_root / spec["episode_dir"]
    errors: list[str] = []
    warnings: list[str] = []
    if not root.is_dir():
        errors.append("EPISODE_DIRECTORY_MISSING")
        return ({**spec, "episode_path": str(root), "valid": False}, {"errors": errors, "warnings": warnings})

    events = load_jsonl(root / "canonical-stage-events.jsonl")
    boundaries = [row.get("boundary") for row in events]
    expected_prefix = [f"T{i}" for i in range(len(boundaries))]
    if boundaries != expected_prefix:
        errors.append(f"NONSEQUENTIAL_BOUNDARIES:{boundaries}")
    event_times = {row.get("boundary"): parse_time(row.get("occurred_at_utc")) for row in events}

    outcomes = as_rows(load_json(root / "workload-outcomes.json"))
    if len(outcomes) != 3:
        errors.append(f"EXPECTED_THREE_WORKLOAD_OUTCOMES_FOUND_{len(outcomes)}")
    scheduled = successful = failed = 0
    for outcome in outcomes:
        phase_scheduled = int(outcome.get("scheduled", -1))
        phase_successful = int(outcome.get("successful", -1))
        phase_failed = int(outcome.get("failed", -1))
        if min(phase_scheduled, phase_successful, phase_failed) < 0 or phase_successful + phase_failed != phase_scheduled:
            errors.append(f"UNACCOUNTED_OUTCOMES:{outcome.get('phase')}")
        scheduled += max(0, phase_scheduled)
        successful += max(0, phase_successful)
        failed += max(0, phase_failed)

    action = load_json(root / "rbaac-action-record.json", {})
    if not isinstance(action, dict) or not action:
        errors.append("ACTION_RECORD_MISSING")
        action = {}
    decision = str(action.get("decision", ""))
    decision_correct = decision in spec.get("accepted_decisions", [])
    if not decision_correct:
        warnings.append(f"DECISION_NOT_IN_PREDECLARED_SET:{decision}")
    mutations = int(action.get("kubernetes_mutations_by_rbaac", 0) or 0)
    restoration_verified = action.get("restoration_verified")
    restoration_evidence_field = "restoration_verified"

    # S3 uses its frozen scenario schema because the controller mutation
    # activates one selected Ready pod and the matched-scenario teardown
    # restores both the Deployment and Service.  Admit that evidence only
    # when the explicit verification flag, timestamp, and both frozen restore
    # patches are present; do not treat a missing generic field as sufficient.
    if restoration_verified is None and spec["scenario"] == "S3_T6_T7":
        s3_verified = action.get("scenario_restoration_verified") is True
        s3_restored_at = parse_time(action.get("scenario_restored_at_utc"))
        s3_restore_files = [
            root / "s3-restore-deployment-patch.json",
            root / "s3-restore-service-patch.json",
        ]
        if s3_verified and s3_restored_at is not None and all(path.is_file() for path in s3_restore_files):
            restoration_verified = True
            restoration_evidence_field = "scenario_restoration_verified+timestamp+restore_patches"
            warnings.append("S3_SCENARIO_SPECIFIC_RESTORATION_EVIDENCE_ACCEPTED")
    if restoration_verified is False:
        errors.append("RESTORATION_EXPLICITLY_NOT_VERIFIED")
    elif restoration_verified is None and mutations > 0:
        errors.append("RESTORATION_EVIDENCE_MISSING_FOR_MUTATION")

    recovery = retrospective_recovery(root)
    breach = recovery["breach"]
    recovered = recovery["recovery"]
    followup_end = recovery["followup_end"]
    violation = None
    recovery_censored = False
    if breach is not None:
        if recovered is not None:
            violation = (recovered - breach).total_seconds()
        elif followup_end is not None and followup_end >= breach:
            violation = (followup_end - breach).total_seconds()
            recovery_censored = True

    watcher = load_json(root / "online-t0t8-watcher-status.json", {})
    watcher_errors = watcher.get("errors", []) if isinstance(watcher, dict) else []
    if watcher_errors:
        errors.append("WATCHER_ERRORS:" + "|".join(str(x) for x in watcher_errors))
    if spec["scenario"] == "S6_NO_ACTION":
        no_scale = load_json(root / "no-scale-stage-assessment.json", {})
        if not isinstance(no_scale, dict) or no_scale.get("qualified_no_scale_episode") is not True:
            errors.append("NO_SCALE_ASSESSMENT_NOT_QUALIFIED")
        if boundaries != ["T0", "T1"]:
            warnings.append(f"NO_SCALE_BOUNDARIES_UNEXPECTED:{boundaries}")
    else:
        complete = boundaries == [f"T{i}" for i in range(9)]
        valid_t8_censoring = (
            boundaries == [f"T{i}" for i in range(8)]
            and isinstance(watcher, dict)
            and watcher.get("right_censored") is True
            and watcher.get("missing_boundaries") == ["T8"]
            and recovery["breach_confirmed"]
            and not recovery["recovery_confirmed"]
        )
        if not complete and not valid_t8_censoring:
            errors.append(f"STAGE_ADMISSION_FAILED:{boundaries}")
        if valid_t8_censoring:
            warnings.append("VALID_RIGHT_CENSORED_T8")

    windows = recovery["windows"]
    for window in windows:
        expected = window.get("expected")
        recorded = window.get("recorded")
        fully_recorded = window.get("fully_recorded")
        if expected is not None and recorded is not None and int(expected) != int(recorded):
            errors.append(f"INCOMPLETE_WINDOW:{window['phase']}:{window['window']}")
        if fully_recorded is False:
            errors.append(f"WINDOW_NOT_FULLY_RECORDED:{window['phase']}:{window['window']}")

    start = event_times.get("T0")
    samples = hpa_samples(root)
    replica_cost = replica_seconds(samples, start, followup_end)
    if replica_cost is None and spec["scenario"] != "S6_NO_ACTION":
        warnings.append("REPLICA_SECONDS_UNAVAILABLE")

    row = {
        "scenario": spec["scenario"],
        "block": int(spec["block"]),
        "arm": spec["arm"],
        "episode": spec["episode_dir"],
        "episode_path": str(root),
        "valid": len(errors) == 0,
        "admission": "VALID_NO_SCALE" if spec["scenario"] == "S6_NO_ACTION" else (
            "VALID_COMPLETE_T0_T8" if "T8" in boundaries else "VALID_RIGHT_CENSORED_T8"
        ),
        "boundaries": ",".join(str(x) for x in boundaries),
        "target_metric": spec["target_metric"],
        "t0_t1_seconds": delta_seconds(event_times.get("T0"), event_times.get("T1")),
        "t1_t2_seconds": delta_seconds(event_times.get("T1"), event_times.get("T2")),
        "t2_t3_seconds": delta_seconds(event_times.get("T2"), event_times.get("T3")),
        "t3_t4_seconds": delta_seconds(event_times.get("T3"), event_times.get("T4")),
        "t4_t5_seconds": delta_seconds(event_times.get("T4"), event_times.get("T5")),
        "t5_t6_seconds": delta_seconds(event_times.get("T5"), event_times.get("T6")),
        "t3_t6_seconds": delta_seconds(event_times.get("T3"), event_times.get("T6")),
        "t6_t7_seconds": delta_seconds(event_times.get("T6"), event_times.get("T7")),
        "t7_t8_seconds": delta_seconds(event_times.get("T7"), event_times.get("T8")),
        "t0_t8_seconds": delta_seconds(event_times.get("T0"), event_times.get("T8")),
        "t0_followup_seconds": delta_seconds(event_times.get("T0"), followup_end),
        "breach_confirmed": recovery["breach_confirmed"],
        "breach_at_utc": iso(breach),
        "recovery_confirmed": recovery["recovery_confirmed"],
        "recovery_at_utc": iso(recovered),
        "violation_seconds_or_censored": round_or_none(violation),
        "recovery_right_censored": recovery_censored,
        "scheduled": scheduled,
        "successful": successful,
        "failed": failed,
        "completion_rate": None if scheduled == 0 else round(successful / scheduled, 9),
        "replica_seconds": replica_cost,
        "decision": decision,
        "decision_correct": decision_correct,
        "rbaac_mutations": mutations,
        "restoration_verified": restoration_verified,
        "restoration_evidence_field": restoration_evidence_field,
    }
    return row, {"episode": spec["episode_dir"], "errors": errors, "warnings": warnings}


def rmst(times: list[float], events: list[bool], horizon: float) -> float | None:
    observations = [(min(max(0.0, float(t)), horizon), bool(e) and float(t) <= horizon) for t, e in zip(times, events)]
    if not observations:
        return None
    at_risk = len(observations)
    survival = 1.0
    previous = 0.0
    area = 0.0
    for time in sorted(set(t for t, _ in observations if t <= horizon)):
        area += survival * (time - previous)
        deaths = sum(1 for t, event in observations if t == time and event)
        censored = sum(1 for t, event in observations if t == time and not event)
        if at_risk > 0 and deaths:
            survival *= 1.0 - deaths / at_risk
        at_risk -= deaths + censored
        previous = time
    if previous < horizon:
        area += survival * (horizon - previous)
    return area


def bootstrap_ci(values: list[float], seed: int = 470, repetitions: int = 10000) -> tuple[float | None, float | None]:
    if len(values) < 2:
        return None, None
    rng = random.Random(seed)
    estimates = []
    for _ in range(repetitions):
        sample = [values[rng.randrange(len(values))] for _ in values]
        estimates.append(statistics.fmean(sample))
    estimates.sort()
    return estimates[int(0.025 * repetitions)], estimates[min(repetitions - 1, int(0.975 * repetitions))]


def pair_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_pair: dict[tuple[str, int], dict[str, dict[str, Any]]] = defaultdict(dict)
    for row in rows:
        by_pair[(row["scenario"], int(row["block"]))][row["arm"]] = row
    metrics = (
        "t0_t8_seconds", "t1_t2_seconds", "t3_t6_seconds", "t6_t7_seconds",
        "t7_t8_seconds", "violation_seconds_or_censored", "completion_rate",
        "replica_seconds", "rbaac_mutations",
    )
    result = []
    for (scenario, block), arms in sorted(by_pair.items()):
        if set(arms) != {"C2", "RBAAC"}:
            continue
        row: dict[str, Any] = {"scenario": scenario, "block": block}
        for metric in metrics:
            control = arms["C2"].get(metric)
            treatment = arms["RBAAC"].get(metric)
            row[f"c2_{metric}"] = control
            row[f"rbaac_{metric}"] = treatment
            row[f"difference_{metric}"] = None if control is None or treatment is None else round(float(treatment) - float(control), 6)
        target = arms["RBAAC"]["target_metric"]
        row["target_metric"] = target
        row["target_difference_seconds"] = row.get(f"difference_{target}")
        c2_target = arms["C2"].get(target)
        difference = row["target_difference_seconds"]
        row["target_percent_change"] = None if c2_target in (None, 0) or difference is None else round(100 * difference / float(c2_target), 3)
        result.append(row)
    return result


def summary_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    groups: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        groups[(row["scenario"], row["arm"])].append(row)
    result = []
    for (scenario, arm), group in sorted(groups.items()):
        breaches = [row for row in group if row["breach_confirmed"]]
        times = [float(row["violation_seconds_or_censored"]) for row in breaches if row["violation_seconds_or_censored"] is not None]
        events = [bool(row["recovery_confirmed"]) for row in breaches if row["violation_seconds_or_censored"] is not None]
        target = group[0]["target_metric"]
        result.append({
            "scenario": scenario,
            "arm": arm,
            "n": len(group),
            "target_metric": target,
            "target_mean_seconds": round_or_none(mean(row.get(target) for row in group)),
            "target_median_seconds": round_or_none(median(row.get(target) for row in group)),
            "target_sd_seconds": round_or_none(stdev(row.get(target) for row in group)),
            "observed_t0_t8_mean_seconds": round_or_none(mean(row.get("t0_t8_seconds") for row in group)),
            "breaches": len(breaches),
            "recoveries": sum(bool(row["recovery_confirmed"]) for row in breaches),
            "right_censored_recoveries": sum(bool(row["recovery_right_censored"]) for row in breaches),
            "rmst_600_seconds": round_or_none(rmst(times, events, 600.0)) if times else None,
            "mean_violation_or_censor_seconds": round_or_none(mean(times)),
            "mean_replica_seconds": round_or_none(mean(row.get("replica_seconds") for row in group)),
            "successful": sum(int(row["successful"]) for row in group),
            "scheduled": sum(int(row["scheduled"]) for row in group),
            "completion_rate": round(sum(int(row["successful"]) for row in group) / sum(int(row["scheduled"]) for row in group), 9),
            "decision_correct": sum(bool(row["decision_correct"]) for row in group),
            "mutations": sum(int(row["rbaac_mutations"]) for row in group),
        })
    return result


def paired_effect_summary(pairs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in pairs:
        groups[row["scenario"]].append(row)
    result = []
    for scenario, group in sorted(groups.items()):
        values = [float(row["target_difference_seconds"]) for row in group if row.get("target_difference_seconds") is not None]
        low, high = bootstrap_ci(values)
        result.append({
            "scenario": scenario,
            "matched_blocks": len(group),
            "target_metric": group[0]["target_metric"],
            "mean_rbaac_minus_c2_seconds": round_or_none(mean(values)),
            "median_rbaac_minus_c2_seconds": round_or_none(median(values)),
            "bootstrap_95_ci_low": round_or_none(low),
            "bootstrap_95_ci_high": round_or_none(high),
            "inference": "DESCRIPTIVE_ONLY_N_LT_3" if len(values) < 3 else "EXPLORATORY_BOOTSTRAP_INTERVAL",
        })
    return result


def scatter_by_scenario(ax: Any, rows: list[dict[str, Any]], metric: str, scenarios: list[str], title: str, ylabel: str, censored_metric: bool = False) -> None:
    positions = {scenario: index for index, scenario in enumerate(scenarios)}
    for row in rows:
        if row["scenario"] not in positions:
            continue
        value = row.get(metric)
        if value is None and censored_metric:
            value = row.get("t0_followup_seconds")
        if value is None:
            continue
        offset = -0.12 if row["arm"] == "C2" else 0.12
        marker = "^" if censored_metric and row.get(metric) is None else "o"
        ax.scatter(positions[row["scenario"]] + offset, value, color=ARM_COLORS[row["arm"]], marker=marker, s=45, alpha=0.9)
    ax.set_xticks(range(len(scenarios)), [SCENARIO_LABELS[x] for x in scenarios], rotation=25, ha="right")
    ax.set_ylabel(ylabel)
    ax.set_title(title)
    ax.grid(axis="y", alpha=0.25)


def figure_targeted(rows: list[dict[str, Any]], output: Path) -> None:
    scenarios = ["S1_T1_T2", "S2_T3_T6", "S3_T6_T7", "S4_T7_T8"]
    fig, axes = plt.subplots(1, 4, figsize=(13, 3.7), constrained_layout=True)
    for ax, scenario in zip(axes, scenarios):
        subset = [row for row in rows if row["scenario"] == scenario]
        metric = subset[0]["target_metric"]
        for block in sorted(set(int(row["block"]) for row in subset)):
            pair = {row["arm"]: row for row in subset if int(row["block"]) == block}
            if set(pair) == {"C2", "RBAAC"} and pair["C2"].get(metric) is not None and pair["RBAAC"].get(metric) is not None:
                ax.plot([0, 1], [pair["C2"][metric], pair["RBAAC"][metric]], color="#999999", linewidth=1, alpha=0.8)
            for index, arm in enumerate(("C2", "RBAAC")):
                value = pair.get(arm, {}).get(metric)
                if value is not None:
                    ax.scatter(index, value, color=ARM_COLORS[arm], s=55, zorder=3)
        ax.set_xticks([0, 1], ["C2", "RBAAC"])
        ax.set_title(SCENARIO_LABELS[scenario])
        ax.set_ylabel("Target-stage delay (s)")
        ax.grid(axis="y", alpha=0.25)
    fig.suptitle("Matched target-stage delays (individual blocks; lines join matched episodes)")
    fig.savefig(output, dpi=220)
    plt.close(fig)


def figure_recovery(rows: list[dict[str, Any]], output: Path) -> None:
    scenarios = list(SCENARIO_LABELS)
    fig, axes = plt.subplots(1, 2, figsize=(13, 4.2), constrained_layout=True)
    scatter_by_scenario(axes[0], rows, "t0_t8_seconds", scenarios[:-1], "T0–T8 path duration", "Seconds", censored_metric=True)
    for row in rows:
        if row["scenario"] == "S6_NO_ACTION" or row.get("violation_seconds_or_censored") is None:
            continue
        x = scenarios[:-1].index(row["scenario"]) + (-0.12 if row["arm"] == "C2" else 0.12)
        marker = "^" if row["recovery_right_censored"] else "o"
        axes[1].scatter(x, row["violation_seconds_or_censored"], color=ARM_COLORS[row["arm"]], marker=marker, s=45)
    axes[1].set_xticks(range(len(scenarios) - 1), [SCENARIO_LABELS[x] for x in scenarios[:-1]], rotation=25, ha="right")
    axes[1].set_ylabel("Breach-to-recovery/censor time (s)")
    axes[1].set_title("SLO-violation duration (triangles are censored)")
    axes[1].grid(axis="y", alpha=0.25)
    handles = [plt.Line2D([], [], marker="o", linestyle="", color=ARM_COLORS[a], label=a) for a in ("C2", "RBAAC")]
    handles.append(plt.Line2D([], [], marker="^", linestyle="", color="#555555", label="Right-censored"))
    fig.legend(handles=handles, loc="upper center", ncol=3)
    fig.savefig(output, dpi=220)
    plt.close(fig)


def figure_resource(rows: list[dict[str, Any]], output: Path) -> None:
    scenarios = list(SCENARIO_LABELS)
    fig, axes = plt.subplots(1, 3, figsize=(14, 4.2), constrained_layout=True)
    scatter_by_scenario(axes[0], rows, "replica_seconds", scenarios, "Processing replica-seconds", "Replica-seconds")
    scatter_by_scenario(axes[1], rows, "completion_rate", scenarios, "Successful request completion", "Completion rate")
    scatter_by_scenario(axes[2], rows, "rbaac_mutations", scenarios, "Controller mutation count", "Mutations")
    axes[1].set_ylim(0.95, 1.002)
    handles = [plt.Line2D([], [], marker="o", linestyle="", color=ARM_COLORS[a], label=a) for a in ("C2", "RBAAC")]
    fig.legend(handles=handles, loc="upper center", ncol=2)
    fig.savefig(output, dpi=220)
    plt.close(fig)


def live_completion_times(root: Path) -> list[datetime]:
    times = []
    for path in root.glob("phases/high-challenge/telemetry/canonical/*/live_request_results.jsonl"):
        for row in load_jsonl(path):
            value = parse_time(row.get("client_completed_at_utc"))
            if value is not None:
                times.append(value)
    return sorted(times)


def plot_timeseries(rows: list[dict[str, Any]], scenario: str, output: Path) -> None:
    candidates = [row for row in rows if row["scenario"] == scenario]
    max_block = max(int(row["block"]) for row in candidates)
    selected = {row["arm"]: row for row in candidates if int(row["block"]) == max_block}
    fig, axes = plt.subplots(2, 3, figsize=(14, 7), sharex=True, constrained_layout=True)
    for row_index, arm in enumerate(("C2", "RBAAC")):
        row = selected.get(arm)
        if row is None:
            continue
        root = Path(row["episode_path"])
        events = {event.get("boundary"): parse_time(event.get("occurred_at_utc")) for event in load_jsonl(root / "canonical-stage-events.jsonl")}
        t0 = events.get("T0")
        recovery = retrospective_recovery(root)
        windows = [window for window in recovery["windows"] if window["phase"] == "high-challenge"]
        p95_x = [(window["end"] - t0).total_seconds() for window in windows if t0 and window.get("p95_ms") is not None]
        p95_y = [float(window["p95_ms"]) for window in windows if t0 and window.get("p95_ms") is not None]
        axes[row_index, 0].plot(p95_x, p95_y, marker="o", color=ARM_COLORS[arm], linewidth=1)
        axes[row_index, 0].axhline(SLO_MS, color="#333333", linestyle="--", linewidth=1)
        axes[row_index, 0].set_ylabel(f"{arm}\np95 (ms)")

        samples = hpa_samples(root)
        sample_x = [(timestamp - t0).total_seconds() for timestamp, _ in samples if t0 and 0 <= (timestamp - t0).total_seconds() <= 300]
        sample_y = [replicas for timestamp, replicas in samples if t0 and 0 <= (timestamp - t0).total_seconds() <= 300]
        axes[row_index, 2].step(sample_x, sample_y, where="post", color=ARM_COLORS[arm])
        axes[row_index, 2].set_ylabel(f"{arm}\nreplicas")

        completions = live_completion_times(root)
        completion_seconds = [(value - t0).total_seconds() for value in completions] if t0 else []
        backlog_x, backlog_y = [], []
        for timestamp, _ in samples:
            elapsed = (timestamp - t0).total_seconds() if t0 else -1
            if 0 <= elapsed <= 300:
                expected = min(6000, math.floor(elapsed * 20) + 1)
                completed = bisect.bisect_right(completion_seconds, elapsed)
                backlog_x.append(elapsed)
                backlog_y.append(max(0, expected - completed))
        axes[row_index, 1].plot(backlog_x, backlog_y, color=ARM_COLORS[arm])
        axes[row_index, 1].set_ylabel(f"{arm}\nbacklog proxy")

        action = load_json(root / "rbaac-action-record.json", {})
        action_time = parse_time(action.get("action_at_utc") if isinstance(action, dict) else None)
        if action_time is not None and t0 is not None:
            action_x = (action_time - t0).total_seconds()
            for column in range(3):
                axes[row_index, column].axvline(action_x, color="#7A5195", linestyle=":", linewidth=1.5)
        for column in range(3):
            axes[row_index, column].grid(alpha=0.2)
            axes[row_index, column].set_xlim(0, 300)
    axes[0, 0].set_title("p95 latency")
    axes[0, 1].set_title("Schedule-minus-completion backlog proxy")
    axes[0, 2].set_title("Processing replicas")
    for column in range(3):
        axes[1, column].set_xlabel("Seconds since T0")
    fig.suptitle(f"{SCENARIO_LABELS[scenario]} representative matched block {max_block}")
    fig.savefig(output, dpi=220)
    plt.close(fig)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--validate-only", action="store_true")
    args = parser.parse_args()

    repo = args.repo_root.resolve()
    manifest = load_json(args.manifest)
    if not isinstance(manifest, dict) or not isinstance(manifest.get("episodes"), list):
        parser.error("invalid manifest")
    specs = manifest["episodes"]
    if len(specs) != 18:
        parser.error(f"manifest must contain 18 episodes; found {len(specs)}")
    data_root = repo / "data" / "rbaac-v1"

    rows: list[dict[str, Any]] = []
    validation: list[dict[str, Any]] = []
    for spec in specs:
        row, receipt = evaluate_episode(spec, data_root)
        rows.append(row)
        validation.append(receipt)
        status = "VALID" if row.get("valid") else "INVALID"
        print(f"EPISODE_VALIDATION={status} SCENARIO={spec['scenario']} BLOCK={spec['block']} ARM={spec['arm']} EPISODE={spec['episode_dir']}")
        for error in receipt["errors"]:
            print(f"  ERROR={error}")
        for warning in receipt["warnings"]:
            print(f"  WARNING={warning}")

    invalid = [receipt for receipt in validation if receipt["errors"]]
    print(f"VALID_EPISODES={len(rows)-len(invalid)}/18")
    print(f"INVALID_EPISODES={len(invalid)}")
    if args.validate_only:
        print("VALIDATION_ONLY=TRUE FILES_WRITTEN=0 KUBERNETES_MUTATIONS=0")
        return 2 if invalid else 0
    if invalid:
        print("ANALYSIS_ABORTED=INVALID_EPISODES_PRESENT")
        return 2
    if args.output is None:
        parser.error("--output is required unless --validate-only is used")

    output = args.output.resolve()
    if output.exists():
        parser.error("output directory already exists")
    figures = output / "figures"
    figures.mkdir(parents=True)
    report = {
        "schema": "NET470-RBAAC-MASTER-ANALYSIS-VALIDATION-R01",
        "manifest_schema": manifest.get("schema"),
        "episode_count": len(rows),
        "valid_episode_count": len(rows),
        "invalid_episode_count": 0,
        "right_censored_t8_count": sum(row["admission"] == "VALID_RIGHT_CENSORED_T8" for row in rows),
        "no_scale_count": sum(row["admission"] == "VALID_NO_SCALE" for row in rows),
        "decision_correct_count": sum(bool(row["decision_correct"]) for row in rows),
        "validation": validation,
        "limitations": [
            "The 18-episode design is exploratory and uneven across scenarios",
            "S1, S3 and S4 have two matched blocks; S2, S5 and S6 have one",
            "Backlog is schedule-minus-completion unless direct queue telemetry exists",
            "T8-only censoring is retained rather than imputed as observed recovery",
            "No universal superiority claim is supported",
        ],
    }
    (output / "validation-report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    write_csv(output / "master-episode-table.csv", rows)
    pairs = pair_rows(rows)
    write_csv(output / "paired-differences.csv", pairs)
    summaries = summary_rows(rows)
    write_csv(output / "scenario-arm-summary.csv", summaries)
    write_csv(output / "paired-effect-summary.csv", paired_effect_summary(pairs))
    write_csv(output / "decision-correctness.csv", [
        {key: row[key] for key in ("scenario", "block", "arm", "episode", "decision", "decision_correct", "rbaac_mutations", "restoration_verified")}
        for row in rows
    ])

    figure_targeted(rows, figures / "fig1_targeted_stage_delays.png")
    figure_recovery(rows, figures / "fig2_recovery_and_violation.png")
    figure_resource(rows, figures / "fig3_resource_and_reliability.png")
    plot_timeseries(rows, "S3_T6_T7", figures / "fig4_s3_timeseries.png")
    plot_timeseries(rows, "S4_T7_T8", figures / "fig5_s4_timeseries.png")

    print("MASTER_ANALYSIS_COMPLETE=TRUE")
    print(f"OUTPUT={output}")
    print("KUBERNETES_MUTATIONS=0")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
