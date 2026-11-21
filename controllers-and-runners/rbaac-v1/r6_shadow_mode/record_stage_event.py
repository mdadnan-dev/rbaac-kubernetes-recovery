#!/usr/bin/env python3
"""Append-only, source-qualified T0-T8 recovery event recorder."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


BOUNDARIES = [f"T{i}" for i in range(9)]
SOURCE_POLICY = {
    "T0": "WORKLOAD_RUNNER_PHASE_TRANSITION",
    "T1": "SLO_MONITOR_METRIC_OBSERVATION",
    "T2": "KUBERNETES_HPA_SUCCESSFUL_RESCALE_EVENT",
    "T3": "KUBERNETES_POD_CREATION_TIMESTAMP",
    "T4": "KUBERNETES_POD_SCHEDULED_TRANSITION",
    "T5": "KUBERNETES_CONTAINER_STARTED_AT",
    "T6": "KUBERNETES_POD_READY_TRANSITION",
    "T7": "APPLICATION_REQUEST_TRACE_NEW_POD_ACTIVATION",
    "T8": "SLO_MONITOR_FIRST_COMPLETE_COMPLIANT_WINDOW",
}


def parse_time(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("timestamp must include a UTC offset or Z")
    return parsed.astimezone(timezone.utc)


def canonical(value: dict[str, Any]) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def read_records(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    records = []
    for number, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
        if not line.strip():
            continue
        value = json.loads(line)
        if not isinstance(value, dict):
            raise ValueError(f"line {number} is not a JSON object")
        records.append(value)
    return records


def validate_chain(records: list[dict[str, Any]], episode_id: str | None = None) -> None:
    previous_hash = None
    previous_time = None
    for index, record in enumerate(records):
        expected_boundary = BOUNDARIES[index]
        if record.get("boundary") != expected_boundary:
            raise ValueError(f"expected {expected_boundary} at record {index + 1}")
        if episode_id is not None and record.get("episode_id") != episode_id:
            raise ValueError("event file contains a different episode_id")
        if record.get("previous_record_sha256") != previous_hash:
            raise ValueError(f"hash-chain predecessor mismatch at {expected_boundary}")
        stored_hash = record.get("record_sha256")
        body = dict(record)
        body.pop("record_sha256", None)
        calculated = hashlib.sha256(canonical(body)).hexdigest()
        if stored_hash != calculated:
            raise ValueError(f"record hash mismatch at {expected_boundary}")
        occurred = parse_time(record["occurred_at_utc"])
        if previous_time is not None and occurred < previous_time:
            raise ValueError(f"event time moves backwards at {expected_boundary}")
        previous_time = occurred
        previous_hash = stored_hash


def atomic_write(path: Path, records: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    content = "".join(json.dumps(record, sort_keys=True) + "\n" for record in records)
    descriptor, temporary_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_name, path)
    finally:
        if os.path.exists(temporary_name):
            os.unlink(temporary_name)


def record_event(args: argparse.Namespace) -> dict[str, Any]:
    records = read_records(args.events)
    validate_chain(records, args.episode_id)
    expected = BOUNDARIES[len(records)] if len(records) < len(BOUNDARIES) else None
    if expected is None:
        raise ValueError("episode already contains T0 through T8")
    if args.boundary != expected:
        raise ValueError(f"next boundary must be {expected}; received {args.boundary}")

    expected_source = SOURCE_POLICY[args.boundary]
    if args.source_type != expected_source:
        raise ValueError(
            f"{args.boundary} requires source_type {expected_source}; received {args.source_type}"
        )
    occurred = parse_time(args.occurred_at)
    observed = datetime.now(timezone.utc)
    if occurred > observed and (occurred - observed).total_seconds() > 5:
        raise ValueError("occurred_at_utc is more than five seconds in the future")
    if records and occurred < parse_time(records[-1]["occurred_at_utc"]):
        raise ValueError("occurred_at_utc precedes the previous boundary")
    if any(record.get("native_event_id") == args.native_event_id for record in records):
        raise ValueError("native_event_id is already present in this episode")

    previous_hash = records[-1]["record_sha256"] if records else None
    record = {
        "schema": "RBAAC-V1-CANONICAL-STAGE-EVENT-R01",
        "episode_id": args.episode_id,
        "boundary": args.boundary,
        "occurred_at_utc": occurred.isoformat().replace("+00:00", "Z"),
        "observed_at_utc": observed.isoformat().replace("+00:00", "Z"),
        "source_type": args.source_type,
        "source_identity": args.source_identity,
        "native_event_id": args.native_event_id,
        "qualified": bool(args.attest),
        "provenance_attested": bool(args.attest),
        "attestation": args.attestation if args.attest else "NOT_ATTESTED_CANDIDATE_ONLY",
        "previous_record_sha256": previous_hash,
    }
    record["record_sha256"] = hashlib.sha256(canonical(record)).hexdigest()
    records.append(record)
    validate_chain(records, args.episode_id)
    atomic_write(args.events, records)
    return record


def main() -> int:
    parser = argparse.ArgumentParser(description="Record one sequential canonical T0-T8 event")
    parser.add_argument("--events", required=True, type=Path)
    parser.add_argument("--episode-id", required=True)
    parser.add_argument("--boundary", required=True, choices=BOUNDARIES)
    parser.add_argument("--occurred-at", required=True)
    parser.add_argument("--source-type", required=True, choices=sorted(SOURCE_POLICY.values()))
    parser.add_argument("--source-identity", required=True)
    parser.add_argument("--native-event-id", required=True)
    parser.add_argument("--attest", action="store_true")
    parser.add_argument("--attestation", default="")
    parser.add_argument("--validate-only", action="store_true")
    args = parser.parse_args()

    if args.validate_only:
        records = read_records(args.events)
        validate_chain(records, args.episode_id)
        print(f"STAGE_EVENT_CHAIN=VALID; RECORDS={len(records)}; FILE={args.events}")
        return 0

    if args.attest and not args.attestation.strip():
        parser.error("--attest requires a non-empty --attestation")
    record = record_event(args)
    print(json.dumps(record, indent=2))
    print(
        f"STAGE_EVENT_RECORDED={record['boundary']}; QUALIFIED={str(record['qualified']).upper()}; "
        f"KUBERNETES_MUTATIONS=0; FILE={args.events}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
