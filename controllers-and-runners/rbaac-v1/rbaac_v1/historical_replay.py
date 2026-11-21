"""Read-only, as-of replay of *existing* NET470 SLO windows and stage events.

Important epistemic limit: timestamped event occurrence does not prove its
telemetry was observable to a live controller at the same instant. This is an
OFFLINE event-time replay, not an online RBAAC validation. No Kubernetes API,
file mutation outside explicit output, or controller action execution.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

STAGES = tuple(f"T{i}_T{i+1}" for i in range(8))
POLICY = {
    "slo_p95_ms": 123.472,
    "breach_windows": 2,
    "recovery_windows": 8,
    "window_seconds": 15.0,
    "horizon_seconds": 300.0,
}


def dt(value: str) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("timestamp missing")
    parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("timestamp must contain timezone")
    return parsed.astimezone(timezone.utc)


def utcstr(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def read_episode(episode: Path, budgets_file: Path) -> tuple[list[dict[str, Any]], dict[str, Any], dict[str, Any]]:
    slo_path = episode / "analysis" / "slo-windows.csv"
    events_path = episode / "analysis" / "T0-T8-events.json"
    if not slo_path.is_file():
        raise FileNotFoundError(f"missing: {slo_path}")
    if not events_path.is_file():
        raise FileNotFoundError(f"missing: {events_path}")
    with slo_path.open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    if not rows:
        raise ValueError("no SLO windows")
    required = {"phase_id", "window_index_in_phase", "window_start_utc", "window_end_utc",
                "scheduled", "expected", "completed", "errors", "p95_ms", "complete", "slo_good"}
    if not required.issubset(rows[0]):
        raise ValueError(f"SLO columns missing: {sorted(required-set(rows[0]))}")
    with events_path.open(encoding="utf-8") as f:
        events = json.load(f)
    with budgets_file.open(encoding="utf-8-sig") as f:
        calibration = json.load(f)
    if calibration.get("schema") != "NET470-PART2-STAGE-BUDGETS-V1" or calibration.get("source_treatment") != "C2":
        raise ValueError("budget provenance not recognized; do not mix calibration artifacts")
    for stage in STAGES:
        entry = calibration.get("budgets", {}).get(stage)
        if not isinstance(entry, dict) or not math.isfinite(float(entry.get("budget_seconds", 0))) or float(entry["budget_seconds"]) <= 0:
            raise ValueError(f"missing/invalid budget: {stage}")
    return rows, events, calibration


def asof_stage(events: dict[str, Any], at: datetime) -> dict[str, Any]:
    """Use event OCCURRENCE times <= at, never future boundaries.

    Event collector arrival latency is not available in the historical summary,
    so the resulting stage is retrospective as-of, NOT live-qualified.
    """
    observed=[]
    for i in range(9):
        name = f"T{i}"
        if name not in events or not events[name]:
            break
        when = dt(events[name])
        if when <= at:
            if observed and when < observed[-1][1]:
                raise ValueError("nonmonotonic T0–T8 event sequence")
            observed.append((name, when))
        else:
            break
    if not observed:
        return {"stage": None, "stage_elapsed_seconds": None, "event_status": "BEFORE_T0"}
    last_name,last_time=observed[-1]
    index=int(last_name[1:])
    if index == 8:
        return {"stage": None, "stage_elapsed_seconds": None, "event_status": "T8_RECORDED_STAGE_PATH_COMPLETE"}
    stage=f"T{index}_T{index+1}"
    notes=[]
    if stage in ("T0_T1", "T1_T2") and events.get("T1_classification", "").startswith("INTERVAL_CENSORED"):
        notes.append("T1_BOUNDARY_INTERVAL_CENSORED")
    return {"stage": stage, "stage_elapsed_seconds": (at-last_time).total_seconds(),
            "stage_start_utc": utcstr(last_time), "event_status": "EVENT_TIME_REPLAY_NOT_LIVE_PROVEN",
            "measurement_notes": notes}


def _boolean(value: str, name: str) -> bool:
    if str(value).lower() not in ("true", "false"):
        raise ValueError(f"invalid {name}: {value}")
    return str(value).lower()=="true"


def replay(rows: list[dict[str, Any]], events: dict[str, Any], calibration: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    ordered=sorted(rows, key=lambda r:dt(r["window_end_utc"]))
    bad=good=0
    breach=False
    recovered=False
    official_tb=dt(events["TB"]) if events.get("TB") else None
    official_tr=dt(events["TR"]) if events.get("TR") else None
    first_bad_window=None
    first_confirm_end=None
    last_end=None
    log=[]
    for row in ordered:
        at=dt(row["window_end_utc"])
        start=dt(row["window_start_utc"])
        if last_end is not None and at<=last_end:
            raise ValueError("duplicate or unordered SLO window end times")
        last_end=at
        if abs((at-start).total_seconds()-POLICY["window_seconds"])>0.01:
            raise ValueError("window duration differs from frozen 15-second policy")
        complete=_boolean(row["complete"],"complete")
        documented_good=_boolean(row["slo_good"],"slo_good")
        completed=int(row["completed"])
        errors=int(row["errors"])
        p95=float(row["p95_ms"])
        if not math.isfinite(p95) or p95<0 or completed<0 or errors<0:
            raise ValueError("invalid SLO window numerical fields")
        derived_good=(complete and completed>0 and errors==0 and p95<=POLICY["slo_p95_ms"])
        if documented_good!=derived_good:
            # Keep both readings; do not silently correct source data.
            raise ValueError("recorded SLO-good flag conflicts with frozen numeric policy")
        if row["phase_id"]=="high-challenge" and not breach:
            bad = 0 if derived_good else bad+1
            if bad==1:
                first_bad_window=start
            if bad>=POLICY["breach_windows"]:
                breach=True
                first_confirm_end=at
        # Recovery confirmation only once breach confirmed, and not during high load.
        if breach and not recovered:
            if row["phase_id"] in ("low-recovery", "post-observation"):
                good=good+1 if derived_good else 0
                if good>=POLICY["recovery_windows"]:
                    recovered=True
            elif row["phase_id"]=="high-challenge":
                good=0
        state=asof_stage(events,at)
        stage=state.get("stage")
        budget=None if stage is None else float(calibration["budgets"][stage]["budget_seconds"])
        elapsed=state.get("stage_elapsed_seconds")
        excess=None if budget is None or elapsed is None else max(0.0, (elapsed-budget)/budget)
        # Historical evidence is not a qualified online signal (no availability timestamp).
        # Do not call core.decide() using fabricated CPU, queue, memory, or action-benefit pilot values.
        log.append({
            "window_end_utc":utcstr(at), "phase":row["phase_id"],
            "window_index_in_phase":int(row["window_index_in_phase"]),
            "p95_ms":p95, "window_complete":complete,
            "slo_good":derived_good,"breach_confirmed_asof":breach,
            "breach_streak":bad,"recovery_streak":good,
            "recovery_confirmed_asof":recovered,
            "active_stage_asof_event_time":stage,
            "stage_elapsed_seconds":None if elapsed is None else round(elapsed,6),
            "stage_budget_seconds":budget,
            "normalized_elapsed_excess":None if excess is None else round(excess,6),
            "stage_observation_quality":state["event_status"],
            "measurement_notes":state.get("measurement_notes",[]),
            "controller_action":"A0", "authorized_live":False,
            "decision_reason":"historical_event_time_replay_unqualified_for_online_action",
            "historical_record_only":True,
        })
    summary={
        "schema":"RBAAC-V1-HISTORICAL-REPLAY-R01",
        "windows":len(log),"recorded_breach":official_tb is not None,
        "breach_confirmed_replay":breach,
        "recorded_TB_utc":utcstr(official_tb) if official_tb else None,
        "first_noncompliant_window_start_utc":utcstr(first_bad_window) if first_bad_window else None,
        "replay_second_bad_window_end_utc":utcstr(first_confirm_end) if first_confirm_end else None,
        "TB_semantics_confirmed":False,
        "recorded_TR_utc":utcstr(official_tr) if official_tr else None,
        "recovery_confirmed_replay":recovered,
        "frozen_policy":POLICY,
        "calibration_source":calibration.get("schema"),
        "calibration_treatment":calibration.get("source_treatment"),
        "calibration_t7_t8_n":calibration["budgets"]["T7_T8"]["n"],
        "limitations":[
            "This is retrospective event-time replay. Event occurrence is not collector availability; online stage diagnosis is NOT validated.",
            "T1 may be interval censored; coincident boundaries are not proof of zero HPA delay.",
            "No pilot-calibrated action benefit, action-specific CPU/memory increment, queue evidence or full guarded Kubernetes action.",
            "Do not interpret this historical replay as a controlled injected-bottleneck experiment.",
            "Recorded TB/TR definitions and replay confirmation boundaries require source-logic reconciliation."
        ]
    }
    return log,summary


def main(argv: list[str]|None=None)->int:
    parser=argparse.ArgumentParser(description="Read-only historical SLO/T0–T8 replay; no Kubernetes actions")
    parser.add_argument("--episode",type=Path,required=True)
    parser.add_argument("--budgets",type=Path,required=True)
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--summary",type=Path,required=True)
    args=parser.parse_args(argv)
    rows,events,budgets=read_episode(args.episode,args.budgets)
    log,summary=replay(rows,events,budgets)
    if args.output.resolve()==args.summary.resolve():
        raise ValueError("summary and log paths must differ")
    # Refuse all writes inside historical episode directory.
    for target in (args.output,args.summary):
        if target.resolve().is_relative_to(args.episode.resolve()):
            raise ValueError("output must be outside historical episode directory")
    for target in (args.output,args.summary):
        if target.exists():
            raise FileExistsError(f"refusing overwrite: {target}")
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.summary.parent.mkdir(parents=True,exist_ok=True)
    with args.output.open("x",encoding="utf-8") as f:
        for record in log:
            f.write(json.dumps(record,sort_keys=True)+"\n")
    with args.summary.open("x",encoding="utf-8") as f:
        json.dump(summary,f,indent=2,sort_keys=True)
    print("RBAAC_HISTORICAL_REPLAY=PASS")
    print(f"WINDOWS={summary['windows']}")
    print(f"BREACH_CONFIRMED={summary['breach_confirmed_replay']}")
    print(f"RECOVERY_CONFIRMED={summary['recovery_confirmed_replay']}")
    print("LIVE_ACTIONS=DISABLED")
    print(f"DECISION_LOG={args.output}")
    print(f"SUMMARY={args.summary}")
    return 0

if __name__=="__main__":
    raise SystemExit(main())
