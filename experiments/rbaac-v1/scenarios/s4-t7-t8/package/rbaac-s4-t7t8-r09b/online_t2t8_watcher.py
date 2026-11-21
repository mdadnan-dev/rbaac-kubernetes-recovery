"""Canonical online T2-T8 watcher for the C5-R3 matched pilot.

The watcher never mutates Kubernetes. It appends a boundary only when the
declared native source is present, causally follows the preceding boundary,
and has independently recorded availability. Missing stages remain missing.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable


SCHEMA = "RBAAC-V1-CANONICAL-STAGE-EVENT-R01"
BOUNDARIES = tuple(f"T{i}" for i in range(9))
SOURCE_TYPES = {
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


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def parse_time(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("timestamp is missing timezone")
    return parsed.astimezone(timezone.utc)


def json_digest(value: dict[str, Any]) -> str:
    raw = json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def line_digest(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def read_jsonl(path: Path) -> list[tuple[str, dict[str, Any]]]:
    if not path.is_file():
        return []
    records: list[tuple[str, dict[str, Any]]] = []
    for raw in path.read_text(encoding="utf-8-sig", errors="strict").splitlines():
        if not raw.strip():
            continue
        try:
            value = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            records.append((raw, value))
    return records


def load_chain(path: Path, episode_id: str) -> list[dict[str, Any]]:
    records = [value for _, value in read_jsonl(path)]
    if len(records) < 2:
        raise ValueError("canonical chain must already contain T0 and T1")
    previous_hash = None
    previous_time = None
    for index, row in enumerate(records):
        expected = BOUNDARIES[index]
        if row.get("episode_id") != episode_id or row.get("boundary") != expected:
            raise ValueError(f"invalid episode or boundary at chain index {index}")
        if row.get("source_type") != SOURCE_TYPES[expected]:
            raise ValueError(f"invalid source type for {expected}")
        if row.get("previous_record_sha256") != previous_hash:
            raise ValueError(f"broken hash chain at {expected}")
        stored = row.get("record_sha256")
        body = dict(row)
        body.pop("record_sha256", None)
        if stored != json_digest(body):
            raise ValueError(f"invalid record digest at {expected}")
        occurred = parse_time(row["occurred_at_utc"])
        observed = parse_time(row["observed_at_utc"])
        if observed < occurred or (previous_time and occurred < previous_time):
            raise ValueError(f"nonmonotonic time at {expected}")
        previous_hash = stored
        previous_time = occurred
    return records


def append_event(
    path: Path,
    episode_id: str,
    boundary: str,
    occurred_at: str,
    source_identity: str,
    native_event_id: str,
    attestation: str,
) -> dict[str, Any]:
    chain = load_chain(path, episode_id)
    expected = BOUNDARIES[len(chain)] if len(chain) < len(BOUNDARIES) else None
    if boundary != expected:
        raise ValueError(f"expected {expected}, cannot append {boundary}")
    previous_time = parse_time(chain[-1]["occurred_at_utc"])
    occurred = parse_time(occurred_at)
    observed_at = utc_now()
    observed = parse_time(observed_at)
    if occurred < previous_time:
        raise ValueError(f"{boundary} native time precedes prior boundary")
    if observed < occurred:
        raise ValueError(f"{boundary} availability precedes native time")
    row: dict[str, Any] = {
        "schema": SCHEMA,
        "episode_id": episode_id,
        "boundary": boundary,
        "occurred_at_utc": occurred_at,
        "observed_at_utc": observed_at,
        "source_type": SOURCE_TYPES[boundary],
        "source_identity": source_identity,
        "native_event_id": native_event_id,
        "qualified": True,
        "provenance_attested": True,
        "attestation": attestation,
        "previous_record_sha256": chain[-1]["record_sha256"],
    }
    row["record_sha256"] = json_digest(row)
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(row, ensure_ascii=False) + "\n")
        handle.flush()
    return row


def event_timestamp(event: dict[str, Any]) -> str | None:
    return (
        event.get("eventTime")
        or event.get("lastTimestamp")
        or event.get("firstTimestamp")
        or event.get("metadata", {}).get("creationTimestamp")
    )


def hpa_rescale_candidates(
    event_document: dict[str, Any], not_before: datetime
) -> list[dict[str, Any]]:
    candidates = []
    for event in event_document.get("items") or []:
        involved = event.get("involvedObject") or {}
        timestamp = event_timestamp(event)
        if (
            event.get("reason") == "SuccessfulRescale"
            and involved.get("kind") == "HorizontalPodAutoscaler"
            and involved.get("name") == "processing-hpa"
            and timestamp
            and parse_time(timestamp) >= not_before
        ):
            candidates.append(event)
    return sorted(candidates, key=lambda item: parse_time(event_timestamp(item) or ""))


def processing_pod_candidates(
    pod_document: dict[str, Any], not_before: datetime
) -> list[dict[str, Any]]:
    result = []
    for pod in pod_document.get("items") or []:
        metadata = pod.get("metadata") or {}
        created = metadata.get("creationTimestamp")
        labels = metadata.get("labels") or {}
        name = metadata.get("name", "")
        is_processing = (
            name.startswith("processing-")
            or labels.get("app") == "processing"
            or labels.get("app.kubernetes.io/name") == "processing"
        )
        if is_processing and created and parse_time(created) >= not_before:
            result.append(pod)
    return sorted(
        result,
        key=lambda item: parse_time(item.get("metadata", {}).get("creationTimestamp")),
    )


def condition_time(pod: dict[str, Any], condition_type: str) -> str | None:
    for condition in pod.get("status", {}).get("conditions") or []:
        if condition.get("type") == condition_type and condition.get("status") == "True":
            return condition.get("lastTransitionTime")
    return None


def container_started_time(pod: dict[str, Any]) -> str | None:
    times = []
    for status in pod.get("status", {}).get("containerStatuses") or []:
        started = (status.get("state", {}).get("running") or {}).get("startedAt")
        if started:
            times.append(started)
    return min(times, key=parse_time) if times else None


def decode_possible_json(value: Any) -> Any:
    if not isinstance(value, str):
        return value
    text = value.strip()
    if not text or text[0] not in "{[":
        return value
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return value


def walk_objects(value: Any) -> Iterable[dict[str, Any]]:
    value = decode_possible_json(value)
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from walk_objects(child)
    elif isinstance(value, list):
        for child in value:
            yield from walk_objects(child)


def activation_from_object(
    value: dict[str, Any], target_uid: str, target_name: str
) -> dict[str, str] | None:
    for candidate in walk_objects(value):
        identities = candidate.get("identities") or {}
        processing = identities.get("processing") or {}
        if not isinstance(processing, dict):
            continue
        if processing.get("pod_uid") != target_uid:
            continue
        if target_name and processing.get("pod_name") != target_name:
            continue
        timestamps = candidate.get("timestamps") or {}
        occurred = (
            timestamps.get("processing_started_at_utc")
            or timestamps.get("processing_completed_at_utc")
        )
        request_id = candidate.get("request_id") or value.get("request_id")
        if occurred and request_id:
            return {"occurred_at_utc": occurred, "request_id": str(request_id)}
    return None


def iter_request_records(root: Path) -> Iterable[tuple[Path, str, dict[str, Any]]]:
    for path in sorted(root.glob("phases/high-challenge/telemetry/canonical/*/live_request_results.jsonl")):
        for raw, value in read_jsonl(path):
            yield path, raw, value
    for path in sorted(root.glob("phases/high-challenge/workload/*.csv")):
        try:
            with path.open(encoding="utf-8-sig", newline="") as handle:
                for row in csv.DictReader(handle):
                    raw = json.dumps(row, sort_keys=True, ensure_ascii=False)
                    yield path, raw, row
        except (OSError, csv.Error):
            continue


def first_activation(
    root: Path, target_uid: str, target_name: str, not_before: datetime
) -> tuple[Path, str, dict[str, str]] | None:
    matches = []
    for path, raw, value in iter_request_records(root):
        found = activation_from_object(value, target_uid, target_name)
        if found and parse_time(found["occurred_at_utc"]) >= not_before:
            matches.append((path, raw, found))
    if not matches:
        return None
    return min(matches, key=lambda item: parse_time(item[2]["occurred_at_utc"]))


def first_t8(
    slo_path: Path, not_before: datetime
) -> tuple[str, dict[str, Any]] | None:
    candidates = []
    for raw, row in read_jsonl(slo_path):
        if row.get("complete_asof") is not True or row.get("slo_good_asof") is not True:
            continue
        start = row.get("window_start_utc")
        end = row.get("window_end_utc")
        if start and end and parse_time(start) >= not_before:
            candidates.append((raw, row))
    if not candidates:
        return None
    return min(candidates, key=lambda item: parse_time(item[1]["window_end_utc"]))


def first_t8_in_episode(
    episode_root: Path, not_before: datetime
) -> tuple[Path, str, dict[str, Any]] | None:
    candidates = []
    for phase in ("high-challenge", "low-recovery", "post-observation"):
        path = episode_root / "phases" / phase / "observation" / "online-slo.jsonl"
        found = first_t8(path, not_before)
        if found:
            raw, row = found
            candidates.append((path, raw, row))
    if not candidates:
        return None
    return min(candidates, key=lambda item: parse_time(item[2]["window_end_utc"]))


class Kubectl:
    def __init__(self, context: str, namespace: str):
        self.context = context
        self.namespace = namespace

    def get(self, resource: str, *extra: str) -> dict[str, Any]:
        command = [
            "kubectl", "--context", self.context, "-n", self.namespace,
            "get", resource, *extra, "-o", "json",
        ]
        completed = subprocess.run(
            command, check=False, capture_output=True, text=True, encoding="utf-8"
        )
        if completed.returncode:
            raise RuntimeError(
                f"kubectl failed for {resource}: {completed.stderr.strip()}"
            )
        return json.loads(completed.stdout)


def write_status(path: Path, status: dict[str, Any]) -> None:
    path.write_text(json.dumps(status, indent=2) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--episode-root", type=Path, required=True)
    parser.add_argument("--events-file", type=Path, required=True)
    parser.add_argument("--episode-id", required=True)
    parser.add_argument("--context", default="net470-v3")
    parser.add_argument("--namespace", default="net470-v3")
    parser.add_argument("--poll-seconds", type=float, default=1.0)
    parser.add_argument("--max-seconds", type=int, default=720)
    parser.add_argument("--status-output", type=Path, required=True)
    args = parser.parse_args()
    if args.status_output.exists():
        parser.error("status output already exists")
    chain = load_chain(args.events_file, args.episode_id)
    if [row["boundary"] for row in chain] != ["T0", "T1"]:
        parser.error("watcher requires a qualified T0/T1-only chain")
    t1 = parse_time(chain[-1]["occurred_at_utc"])
    client = Kubectl(args.context, args.namespace)
    deadline = time.monotonic() + args.max_seconds
    target_pod: dict[str, Any] | None = None
    t2_time: datetime | None = None
    t7_time: datetime | None = None
    status: dict[str, Any] = {
        "schema": "NET470-RBAAC-ONLINE-T2T8-WATCHER-R01",
        "qualification": "DIRECT_NATIVE_SOURCES_WITH_ONLINE_AVAILABILITY",
        "episode_id": args.episode_id,
        "started_at_utc": utc_now(),
        "complete": False,
        "right_censored": False,
        "selected_processing_pod": None,
        "observed_boundaries": ["T0", "T1"],
        "missing_boundaries": list(BOUNDARIES[2:]),
        "errors": [],
        "kubernetes_mutations_by_watcher": 0,
    }
    write_status(args.status_output, status)
    try:
        while time.monotonic() < deadline:
            chain = load_chain(args.events_file, args.episode_id)
            expected = BOUNDARIES[len(chain)] if len(chain) < 9 else None
            if expected is None:
                status["complete"] = True
                break
            if expected == "T2":
                events = client.get("events")
                candidates = hpa_rescale_candidates(events, t1)
                if candidates:
                    event = candidates[0]
                    timestamp = event_timestamp(event)
                    metadata = event.get("metadata") or {}
                    identity = (
                        f"uid={metadata.get('uid')}|resourceVersion={metadata.get('resourceVersion')}"
                        f"|message-sha256={line_digest(event.get('message', ''))}"
                    )
                    append_event(
                        args.events_file, args.episode_id, "T2", timestamp,
                        identity, f"k8s-event:{metadata.get('uid')}:{timestamp}",
                        "Native processing-hpa SuccessfulRescale event observed online; UID, resourceVersion, message digest, native time, and availability retained.",
                    )
                    t2_time = parse_time(timestamp)
            elif expected in {"T3", "T4", "T5", "T6"}:
                if t2_time is None:
                    t2_time = parse_time(chain[2]["occurred_at_utc"])
                pods = client.get("pods")
                if target_pod is None:
                    candidates = processing_pod_candidates(pods, t2_time)
                    if candidates:
                        target_pod = candidates[0]
                        metadata = target_pod.get("metadata") or {}
                        status["selected_processing_pod"] = {
                            "uid": metadata.get("uid"), "name": metadata.get("name")
                        }
                elif target_pod:
                    uid = target_pod.get("metadata", {}).get("uid")
                    refreshed = next(
                        (pod for pod in pods.get("items") or []
                         if pod.get("metadata", {}).get("uid") == uid),
                        None,
                    )
                    if refreshed:
                        target_pod = refreshed
                if target_pod:
                    metadata = target_pod.get("metadata") or {}
                    uid = metadata.get("uid")
                    name = metadata.get("name")
                    timestamp = None
                    field = None
                    attestation = None
                    if expected == "T3":
                        timestamp = metadata.get("creationTimestamp")
                        field = "metadata.creationTimestamp"
                        attestation = "New processing Pod creationTimestamp is at or after the qualified HPA rescale and was observed online."
                    elif expected == "T4":
                        timestamp = condition_time(target_pod, "PodScheduled")
                        field = "status.conditions[PodScheduled].lastTransitionTime"
                        attestation = "Selected processing Pod PodScheduled=True native transition observed online."
                    elif expected == "T5":
                        timestamp = container_started_time(target_pod)
                        field = "status.containerStatuses.state.running.startedAt"
                        attestation = "Selected processing Pod container running startedAt timestamp observed online."
                    elif expected == "T6":
                        timestamp = condition_time(target_pod, "Ready")
                        field = "status.conditions[Ready].lastTransitionTime"
                        attestation = "Selected processing Pod Ready=True native transition observed online."
                    if timestamp and parse_time(timestamp) >= parse_time(chain[-1]["occurred_at_utc"]):
                        identity = (
                            f"pod-uid={uid}|pod-name={name}|resourceVersion={metadata.get('resourceVersion')}"
                            f"|field={field}"
                        )
                        append_event(
                            args.events_file, args.episode_id, expected, timestamp,
                            identity, f"pod:{uid}:{field}:{timestamp}", attestation,
                        )
            elif expected == "T7":
                if not target_pod:
                    status["errors"].append("TARGET_POD_LOST_BEFORE_T7")
                    break
                metadata = target_pod.get("metadata") or {}
                found = first_activation(
                    args.episode_root, str(metadata.get("uid")),
                    str(metadata.get("name")),
                    parse_time(chain[-1]["occurred_at_utc"]),
                )
                if found:
                    path, raw, activation = found
                    timestamp = activation["occurred_at_utc"]
                    relative = path.relative_to(args.episode_root)
                    identity = (
                        f"pod-uid={metadata.get('uid')}|pod-name={metadata.get('name')}"
                        f"|request-id={activation['request_id']}|raw-sha256={line_digest(raw)}"
                        f"|source={relative.as_posix()}"
                    )
                    append_event(
                        args.events_file, args.episode_id, "T7", timestamp,
                        identity,
                        f"request:{activation['request_id']}:processing-pod:{metadata.get('uid')}",
                        "First traced request executed by the same selected processing Pod after Ready; request identity, Pod UID, raw digest, native processing time, and source retained.",
                    )
                    t7_time = parse_time(timestamp)
            elif expected == "T8":
                if t7_time is None:
                    t7_time = parse_time(chain[7]["occurred_at_utc"])
                found = first_t8_in_episode(args.episode_root, t7_time)
                if found:
                    slo_path, raw, row = found
                    phase = slo_path.parts[-3]
                    timestamp = row["window_end_utc"]
                    identity = (
                        f"schema={row.get('schema')}|phase={phase}"
                        f"|window={row.get('window_index_in_phase')}"
                        f"|raw-sha256={line_digest(raw)}"
                    )
                    append_event(
                        args.events_file, args.episode_id, "T8", timestamp,
                        identity,
                        f"slo-window:{phase}:{row.get('window_index_in_phase')}:{timestamp}",
                        "First complete SLO-compliant episode window whose start is at or after T7; phase, raw record digest, and online availability retained. Stable recovery still requires eight compliant windows.",
                    )
            chain = load_chain(args.events_file, args.episode_id)
            status["observed_boundaries"] = [row["boundary"] for row in chain]
            status["missing_boundaries"] = list(BOUNDARIES[len(chain):])
            write_status(args.status_output, status)
            if len(chain) == 9:
                status["complete"] = True
                break
            time.sleep(max(0.1, args.poll_seconds))
    except Exception as exc:  # preserved as episode evidence
        status["errors"].append(f"{type(exc).__name__}: {exc}")
    chain = load_chain(args.events_file, args.episode_id)
    status["observed_boundaries"] = [row["boundary"] for row in chain]
    status["missing_boundaries"] = list(BOUNDARIES[len(chain):])
    status["complete"] = len(chain) == 9
    status["right_censored"] = not status["complete"]
    status["ended_at_utc"] = utc_now()
    write_status(args.status_output, status)
    print("ONLINE_T0_T8_COMPLETE=" + str(status["complete"]).upper())
    print("OBSERVED_BOUNDARIES=" + ",".join(status["observed_boundaries"]))
    print("MISSING_BOUNDARIES=" + ",".join(status["missing_boundaries"]))
    print("KUBERNETES_MUTATIONS_BY_WATCHER=0")
    print("STATUS_OUTPUT=" + str(args.status_output))
    return 0 if status["complete"] else 3


if __name__ == "__main__":
    raise SystemExit(main())
