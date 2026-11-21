"""R3-B: audit recorded Kubernetes stage evidence without inventing T0-T8.

Reads immutable sample-* HPA/pod/endpoint snapshots and collector timestamp JSONL.
Emits auditable candidate transitions, observation bounds, conflicts, and missing
canonical boundaries. No Kubernetes calls or live mutation capability.
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCHEMA = 'RBAAC-V1-STAGE-PROVENANCE-R01'


def dt(value: str) -> datetime:
    if not isinstance(value, str) or not value:
        raise ValueError('missing UTC timestamp')
    result = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if result.tzinfo is None:
        raise ValueError('timezone required')
    return result.astimezone(timezone.utc)


def load_json(path: Path) -> dict:
    data = json.loads(path.read_text(encoding='utf-8-sig'))
    if not isinstance(data, dict):
        raise ValueError('snapshot must be object: ' + str(path))
    return data


def read_observations(directory: Path) -> list[dict[str, Any]]:
    time_file = directory / 'sample-times.jsonl'
    if not time_file.is_file():
        raise FileNotFoundError(time_file)
    lines = [json.loads(raw) for raw in time_file.read_text(encoding="utf-8-sig").splitlines() if raw.strip()]
    indices = [int(item["Sample"]) for item in lines]
    if len(indices) != len(set(indices)):
        raise ValueError("duplicate sample")
    observations = []
    seen = set()
    prev = None
    for stamp in lines:
        sample = int(stamp['Sample'])
        if sample in seen:
            raise ValueError('duplicate sample')
        seen.add(sample)
        started = dt(stamp['ObservedAtUTC'])
        ended = dt(stamp['CompletedAtUTC'])
        if ended < started or (prev is not None and started < prev):
            raise ValueError('non-monotonic capture time')
        prev = started
        codes = [stamp.get(x) for x in ('HPAExitCode', 'PodsExitCode', 'EndpointsExitCode')]
        if any(x is not None and int(x) != 0 for x in codes):
            raise ValueError(f'failed Kubernetes acquisition sample {sample}')
        base = f'sample-{sample:04d}'
        # Older Step 9F collector used three-digit filenames.
        if not (directory / f'{base}-hpa.json').is_file():
            base = f'sample-{sample:03d}'
        files = [directory / f'{base}-{kind}.json' for kind in ('hpa', 'pods', 'endpoints')]
        if not all(x.is_file() for x in files):
            raise FileNotFoundError(f'missing snapshot files for sample {sample}')
        hpa, pods, endpoints = map(load_json, files)
        if hpa.get('kind') != 'HorizontalPodAutoscaler':
            raise ValueError(f'invalid HPA kind at sample {sample}: {hpa.get("kind")!r}')
        # kubectl get COLLECTION -o json can return Kubernetes List rather than
        # its typed PodList/EndpointSliceList form. Preserve the raw kind in the
        # original snapshot; accept both without rewriting captured evidence.
        for collection, typed_kind, item_kind, label in (
            (pods, 'PodList', 'Pod', 'pods'),
            (endpoints, 'EndpointSliceList', 'EndpointSlice', 'endpoints'),
        ):
            if collection.get('kind') not in (typed_kind, 'List'):
                raise ValueError(f'invalid {label} kind at sample {sample}: {collection.get("kind")!r}')
            items = collection.get('items')
            if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
                raise ValueError(f'invalid {label} items at sample {sample}')
            # Verify available per-object kinds on generic lists; empty lists
            # cannot independently establish any object-specific event.
            for item in items:
                if item.get('kind') is not None and item['kind'] != item_kind:
                    raise ValueError(f'invalid {label} item kind at sample {sample}: {item["kind"]!r}')
        observations.append({'sample': sample, 'capture_started': started, 'capture_ended': ended,
                             'hpa': hpa, 'pods': pods, 'endpoints': endpoints})
    if not observations:
        raise ValueError('no observations')
    return observations


def iso(value: datetime) -> str:
    return value.isoformat().replace('+00:00', 'Z')


def report(observations: list[dict[str, Any]]) -> dict[str, Any]:
    """Do not equate first-seen status, pod timestamps, and canonical stages."""
    summary = []
    discovered = {}
    prev = None
    pod_transitions = []
    for snap in observations:
        hpa = snap['hpa']
        desired = hpa.get('status', {}).get('desiredReplicas')
        current = hpa.get('status', {}).get('currentReplicas')
        if type(desired) is not int or type(current) is not int:
            raise ValueError('HPA replica status missing')
        ready_endpoints = sum(1 for item in snap['endpoints'].get('items', [])
                              for ep in item.get('endpoints', [])
                              if ep.get('conditions', {}).get('ready') is True)
        record = {'sample': snap['sample'], 'observed_at_utc': iso(snap['capture_ended']),
                  'current_replicas': current, 'desired_replicas': desired,
                  'ready_endpoints': ready_endpoints}
        summary.append(record)
        if prev is not None:
            for name in ('desired_replicas', 'current_replicas', 'ready_endpoints'):
                if prev[name] != record[name]:
                    discovered.setdefault(name, []).append({
                        'from': prev[name], 'to': record[name],
                        'last_prior_sample': prev['sample'], 'first_new_sample': record['sample'],
                        'last_prior_observed_at_utc': prev['observed_at_utc'],
                        'first_new_observed_at_utc': record['observed_at_utc'],
                        'status': 'POLL_INTERVAL_BOUND_NOT_EXACT_EVENT_TIME',
                        'canonical_stage_qualified': False})
        prev = record
        for pod in snap['pods'].get('items', []):
            meta = pod.get('metadata', {})
            if not meta.get('name', '').startswith('processing-'):
                continue
            uid = meta.get('uid')
            if not uid:
                raise ValueError('processing pod without UID')
            for event_type, occurred in [('POD_CREATED', meta.get('creationTimestamp'))] + [
                ('POD_READY', c.get('lastTransitionTime'))
                for c in pod.get('status', {}).get('conditions', [])
                if c.get('type') == 'Ready' and c.get('status') == 'True']:
                if not occurred:
                    continue
                occurred_at = dt(occurred)
                if occurred_at > snap['capture_ended']:
                    raise ValueError('pod timestamp later than collector capture')
                key = (uid, event_type)
                if key in discovered:
                    continue
                discovered[key] = True
                pod_transitions.append({'kind': event_type, 'pod_name': meta['name'], 'pod_uid': uid,
                              'occurred_at_utc': iso(occurred_at),
                              'first_observed_at_utc': iso(snap['capture_ended']),
                              'source': 'KUBERNETES_POD_OBJECT',
                              'canonical_stage_qualified': False})
    new_pods = {}
    for item in pod_transitions:
        new_pods.setdefault(item['pod_uid'], {})[item['kind']] = item
    observed_activation = []
    for events in new_pods.values():
        if 'POD_CREATED' in events and 'POD_READY' in events:
            elapsed = (dt(events['POD_READY']['occurred_at_utc']) - dt(events['POD_CREATED']['occurred_at_utc'])).total_seconds()
            if elapsed < 0:
                raise ValueError('pod ready before creation')
            observed_activation.append({'pod_uid': events['POD_CREATED']['pod_uid'],
                                        'pod_name': events['POD_CREATED']['pod_name'],
                                        'created_to_ready_seconds': elapsed,
                                        'measurement': 'K8S_POD_OBJECT_SUBINTERVAL_NOT_FULL_CANONICAL_STAGE'})
    return {'schema': SCHEMA, 'sample_count': len(summary), 'samples': summary,
            'observed_status_transitions': {key: value for key, value in discovered.items() if isinstance(key, str)},
            'pod_events_first_seen': pod_transitions, 'pod_creation_to_ready': observed_activation,
            'canonical_t0_t8_events': [], 'qualified_contiguous_boundaries': 0,
            'algorithm1_qualified': False, 'authorized_live': False, 'kubernetes_mutations': 0,
            'missing_evidence': ['T0_WORKLOAD_CHANGE_RECEIPT_AND_SLO_QUALIFICATION',
                                  'T1_METRIC_OBSERVATION_BOUNDARY', 'T2_HPA_DECISION_BOUNDARY',
                                  'T3_TO_T6_COMPLETE_CANONICAL_MAPPING',
                                  'T7_TRAFFIC_ACTIVATION_REQUEST_EVIDENCE',
                                  'T8_FIRST_COMPLIANT_SLO_WINDOW_AS_OF',
                                  'INDEPENDENT_STAGE_SUPPORT_CHECKS'],
            'limitations': ['HPA status changes are polling bounds',
                            'Pod condition timestamps do not independently prove all T0-T8 boundaries',
                            'Status observation and original event occurrence are different timestamps',
                            'This is an offline diagnostic audit, not live action authorization']}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--observations-dir', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args(argv)
    if args.output.exists():
        parser.error('output exists; refusing overwrite')
    if args.output.resolve().is_relative_to(args.observations_dir.resolve()):
        parser.error('output must be outside raw observation directory')
    result = report(read_observations(args.observations_dir))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + '\n', encoding='utf-8')
    print('R3B_STAGE_PROVENANCE_AUDIT=PASS')
    print('SAMPLES=' + str(result['sample_count']))
    print('POD_ACTIVATIONS=' + str(len(result['pod_creation_to_ready'])))
    print('QUALIFIED_T0_T8_EVENTS=0')
    print('KUBERNETES_MUTATIONS=0')
    print('OUTPUT=' + str(args.output))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
