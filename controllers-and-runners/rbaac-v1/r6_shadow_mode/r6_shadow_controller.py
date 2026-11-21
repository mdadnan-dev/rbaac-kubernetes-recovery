#!/usr/bin/env python3
"""RBAAC R6 observation and shadow-decision engine.

This program is intentionally incapable of changing Kubernetes.  It reads a
single evidence document and emits an auditable Algorithm 1 diagnosis plus an
Algorithm 2 shadow recommendation.  A1 is only a recommendation; A0 is the
fail-closed default.
"""

from __future__ import annotations

import argparse
import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


BOUNDARIES = [f"T{i}" for i in range(9)]


def parse_time(value: str) -> datetime:
    if not value:
        raise ValueError("timestamp is empty")
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)


def load_json(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8-sig") as handle:
        value = json.load(handle)
    if not isinstance(value, dict):
        raise ValueError(f"{path} must contain a JSON object")
    return value


def unique(items: list[str]) -> list[str]:
    return list(dict.fromkeys(items))


def qualify_slo(evidence: dict[str, Any], config: dict[str, Any], asof: datetime) -> dict[str, Any]:
    threshold = float(config["slo_threshold_ms"])
    windows = []
    for raw in evidence.get("slo_windows", []):
        if not raw.get("complete_asof", False) or raw.get("p95_ms") is None:
            continue
        try:
            end = parse_time(raw["window_end_utc"])
            p95 = float(raw["p95_ms"])
        except (KeyError, TypeError, ValueError):
            continue
        windows.append((end, p95, raw))
    windows.sort(key=lambda item: item[0])

    blockers: list[str] = []
    if not windows:
        return {
            "qualified_breach": False,
            "complete_windows": 0,
            "violation_streak": 0,
            "latest_window_age_seconds": None,
            "latest_window_end_utc": None,
            "blockers": ["NO_COMPLETE_SLO_WINDOW", "FRESH_SLO_WINDOW_NOT_PROVEN", "TWO_COMPLETE_VIOLATING_WINDOWS_NOT_PROVEN"],
        }

    latest_end = windows[-1][0]
    age = (asof - latest_end).total_seconds()
    if age < 0:
        blockers.append("SLO_WINDOW_FROM_FUTURE")
    if age > float(config["max_window_age_seconds"]):
        blockers.append("FRESH_SLO_WINDOW_NOT_PROVEN")

    streak = 0
    for _, p95, _ in reversed(windows):
        if p95 > threshold:
            streak += 1
        else:
            break
    if streak < int(config["min_complete_violation_streak"]):
        blockers.append("TWO_COMPLETE_VIOLATING_WINDOWS_NOT_PROVEN")

    return {
        "qualified_breach": not blockers,
        "complete_windows": len(windows),
        "violation_streak": streak,
        "latest_window_age_seconds": round(age, 6),
        "latest_window_end_utc": latest_end.isoformat().replace("+00:00", "Z"),
        "blockers": blockers,
    }


def diagnose_stage(
    evidence: dict[str, Any], config: dict[str, Any], budgets: dict[str, Any], asof: datetime
) -> dict[str, Any]:
    blockers: list[str] = []
    accepted: dict[str, datetime] = {}
    for event in evidence.get("stage_events", []):
        boundary = event.get("boundary") or event.get("stage_boundary")
        if boundary not in BOUNDARIES:
            continue
        if not event.get("qualified", False) or not event.get("provenance_attested", False):
            continue
        try:
            occurred = parse_time(event["occurred_at_utc"])
        except (KeyError, TypeError, ValueError):
            continue
        if occurred <= asof and (boundary not in accepted or occurred < accepted[boundary]):
            accepted[boundary] = occurred

    if "T0" not in accepted:
        blockers.append("T0_ARRIVAL_NOT_PROVEN")
    contiguous = 0
    previous: datetime | None = None
    for boundary in BOUNDARIES:
        if boundary not in accepted:
            break
        current = accepted[boundary]
        if previous is not None and current < previous:
            blockers.append("STAGE_BOUNDARY_ORDER_INVALID")
            break
        contiguous += 1
        previous = current

    if contiguous == 0:
        active_stage = None
    elif contiguous >= len(BOUNDARIES):
        active_stage = None
        blockers.append("RECOVERY_PATH_ALREADY_COMPLETE")
    else:
        active_stage = f"T{contiguous - 1}_T{contiguous}"

    if active_stage is None or previous is None:
        return {
            "qualified_live_diagnosis": False,
            "stage": active_stage,
            "known_contiguous_boundaries": contiguous,
            "elapsed_seconds": None,
            "budget_seconds": None,
            "normalized_excess": None,
            "evidence_fraction": 0.0,
            "temporal_actionability": 0,
            "diagnosis_score": 0.0,
            "blockers": unique(blockers or ["NO_QUALIFIED_ACTIVE_STAGE"]),
        }

    budget_record = budgets.get("budgets", {}).get(active_stage)
    if not budget_record or float(budget_record.get("budget_seconds", 0)) <= 0:
        blockers.append("ACTIVE_STAGE_BUDGET_MISSING")
        budget = None
    else:
        budget = float(budget_record["budget_seconds"])
    elapsed = max(0.0, (asof - previous).total_seconds())
    excess = max(0.0, (elapsed - budget) / budget) if budget else None

    checks = evidence.get("supporting_checks", {}).get(active_stage, {})
    if not isinstance(checks, dict) or not checks:
        evidence_fraction = 0.0
        blockers.append("INDEPENDENT_STAGE_CHECKS_UNVERIFIED")
    else:
        values = [bool(value) for value in checks.values()]
        evidence_fraction = sum(values) / len(values)
        if not all(values):
            blockers.append("INDEPENDENT_STAGE_CHECKS_INCOMPLETE")

    temporal = int(active_stage in config.get("actionable_stages", {}))
    if not temporal:
        blockers.append("ACTIVE_STAGE_NOT_TEMPORALLY_ACTIONABLE")
    score = (excess or 0.0) * evidence_fraction * temporal
    if score < float(config["diagnosis_threshold_eta"]):
        blockers.append("ALGORITHM1_THRESHOLD_NOT_MET")

    return {
        "qualified_live_diagnosis": not blockers,
        "stage": active_stage,
        "known_contiguous_boundaries": contiguous,
        "elapsed_seconds": round(elapsed, 6),
        "budget_seconds": budget,
        "normalized_excess": round(excess, 6) if excess is not None else None,
        "evidence_fraction": round(evidence_fraction, 6),
        "temporal_actionability": temporal,
        "diagnosis_score": round(score, 6),
        "blockers": unique(blockers),
    }


def evaluate_a1(
    evidence: dict[str, Any], config: dict[str, Any], diagnosis: dict[str, Any], asof: datetime
) -> dict[str, Any]:
    blockers: list[str] = []
    action = evidence.get("action_evidence", {}).get("A1", {})
    hpa = evidence.get("hpa", {})
    current_min = hpa.get("min_replicas")
    max_replicas = hpa.get("max_replicas")
    current_replicas = hpa.get("current_replicas")
    target = None

    if diagnosis.get("stage") not in config.get("actionable_stages", {}):
        blockers.append("NOT_ACTIONABLE_A1_STAGE")
    try:
        current_min = int(current_min)
        max_replicas = int(max_replicas)
        current_replicas = int(current_replicas)
        target = min(max_replicas, max(current_min, current_replicas) + 1)
        if target <= current_min:
            blockers.append("HPA_FLOOR_ALREADY_AT_LIMIT")
    except (TypeError, ValueError):
        blockers.append("HPA_REPLICA_LIMITS_INCOMPLETE")

    if not hpa.get("resource_version"):
        blockers.append("HPA_RESOURCE_VERSION_MISSING")
    if bool(hpa.get("pending_pods", 0)):
        blockers.append("PENDING_PODS_PRESENT")
    if int(hpa.get("ready_endpoints", 0) or 0) < 1:
        blockers.append("NO_READY_ENDPOINT")

    last_action = evidence.get("last_shadow_action_at_utc")
    if last_action:
        try:
            if (asof - parse_time(last_action)).total_seconds() < float(config["cooldown_seconds"]):
                blockers.append("ACTION_COOLDOWN_ACTIVE")
        except ValueError:
            blockers.append("LAST_ACTION_TIMESTAMP_INVALID")

    if not action.get("provenance_attested", False):
        blockers.append("ACTION_EVIDENCE_PROVENANCE_NOT_ATTESTED")
    if int(action.get("matched_pairs", 0) or 0) < int(config["minimum_matched_pairs"]):
        blockers.append("MATCHED_ACTION_BENEFIT_NOT_VERIFIED")

    numeric_fields = [
        "benefit_estimate",
        "incremental_cpu",
        "cpu_safe_limit",
        "incremental_memory",
        "memory_safe_limit",
    ]
    values: dict[str, float] = {}
    for field in numeric_fields:
        try:
            values[field] = float(action[field])
            if not math.isfinite(values[field]):
                raise ValueError
        except (KeyError, TypeError, ValueError):
            blockers.append("CPU_MEMORY_RESOURCE_COST_INCOMPLETE" if field != "benefit_estimate" else "MATCHED_ACTION_BENEFIT_NOT_VERIFIED")

    utility = None
    cost = None
    if all(field in values for field in numeric_fields):
        if values["cpu_safe_limit"] <= 0 or values["memory_safe_limit"] <= 0:
            blockers.append("RESOURCE_SAFE_LIMIT_INVALID")
        else:
            cost = 0.5 * (
                min(1.0, max(0.0, values["incremental_cpu"]) / values["cpu_safe_limit"])
                + min(1.0, max(0.0, values["incremental_memory"]) / values["memory_safe_limit"])
            )
            alpha = float(config["utility_alpha"])
            utility = alpha * max(0.0, min(1.0, values["benefit_estimate"])) - (1.0 - alpha) * cost
            if utility < float(config["utility_threshold_zeta"]):
                blockers.append("ACTION_UTILITY_BELOW_THRESHOLD")

    return {
        "action": "A1",
        "target_min_replicas": target,
        "estimated_benefit": values.get("benefit_estimate"),
        "normalized_resource_cost": round(cost, 6) if cost is not None else None,
        "utility": round(utility, 6) if utility is not None else None,
        "guard_feasible": not blockers,
        "blockers": unique(blockers),
    }


def decide(evidence: dict[str, Any], config: dict[str, Any], budgets: dict[str, Any]) -> dict[str, Any]:
    asof = parse_time(evidence["asof_utc"])
    slo = qualify_slo(evidence, config, asof)
    diagnosis = diagnose_stage(evidence, config, budgets, asof)
    a1 = evaluate_a1(evidence, config, diagnosis, asof)
    blockers = unique(slo["blockers"] + diagnosis["blockers"] + a1["blockers"])
    recommend_a1 = slo["qualified_breach"] and diagnosis["qualified_live_diagnosis"] and a1["guard_feasible"]
    return {
        "schema": "RBAAC-V1-R6-SHADOW-DECISION-R01",
        "asof_utc": evidence["asof_utc"],
        "mode": "SHADOW_ONLY",
        "recommendation": "A1" if recommend_a1 else "A0",
        "target_min_replicas": a1["target_min_replicas"] if recommend_a1 else None,
        "qualified_breach": slo["qualified_breach"],
        "algorithm1_diagnosis": diagnosis,
        "algorithm2_action_evaluation": a1,
        "slo_evaluation": slo,
        "blocking_or_context_reasons": [] if recommend_a1 else blockers,
        "authorized_live": False,
        "live_action_authorized": False,
        "kubernetes_mutations": 0,
        "limitations": [
            "Shadow recommendation only; this program contains no Kubernetes write path",
            "A1 recommendation is not evidence of corrective-action effectiveness",
            "Independent provenance and matched-pilot inputs remain externally auditable",
        ],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="RBAAC R6 fail-closed shadow controller")
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--budgets", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()

    result = decide(load_json(args.input), load_json(args.config), load_json(args.budgets))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))
    print(f"R6_SHADOW_DECISION={result['recommendation']}; KUBERNETES_MUTATIONS=0; OUTPUT={args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
