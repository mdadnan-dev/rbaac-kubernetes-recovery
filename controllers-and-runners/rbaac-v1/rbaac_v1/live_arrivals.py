"""RBAAC-V1 read-only acquisition-time evidence capture.

This captures Kubernetes object snapshots and candidate event timestamps, NOT
qualified T0--T8 boundaries. No Kubernetes mutations, stage inference, or live
controller action authorization. Collector receipt timestamp is captured after
kubectl returns; network/processing delays make it a conservative bound.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
from typing import Any, Callable


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z')


def parse_time(value: str) -> datetime:
    if not isinstance(value, str) or not value:
        raise ValueError('missing occurrence timestamp')
    return datetime.fromisoformat(value.replace('Z', '+00:00')).astimezone(timezone.utc)


def candidate(source: str, name: str, occurred: str | None, arrived: str,
              identity: str, *, quality: str = 'UNQUALIFIED') -> dict[str, Any] | None:
    if not occurred:
        return None
    try:
        oc = parse_time(occurred)
        ar = parse_time(arrived)
    except (TypeError, ValueError):
        return None
    return {
        'candidate': name, 'source': source, 'source_identity': identity,
        'occurred_at_utc': occurred, 'observed_at_utc': arrived,
        'time_order_valid': oc <= ar,
        'availability_proven': oc <= ar,
        'canonical_stage_qualified': False,
        'quality': quality,
        'authorized_live': False,
    }


def capture(context: str, namespace: str, hpa_name: str, label_selector: str,
            *, runner: Callable[[list[str]], str] | None = None,
            clock: Callable[[], str] = utc_now) -> dict[str, Any]:
    """Capture read-only Kubernetes JSON, recording receipt after each command."""
    def default_runner(argv: list[str]) -> str:
        result = subprocess.run(argv, capture_output=True, text=True, check=True,
                                timeout=30)
        return result.stdout
    run = runner or default_runner
    base = ['kubectl', '--context', context, '-n', namespace, 'get']
    commands = [
        ('hpa', base + ['hpa', hpa_name, '-o', 'json']),
        ('pods', base + ['pods', '-l', label_selector, '-o', 'json']),
        ('endpointslices', base + ['endpointslices', '-l',
                                 'kubernetes.io/service-name=processing', '-o', 'json']),
    ]
    snapshots: dict[str, Any] = {}
    candidates: list[dict[str, Any]] = []
    for kind, command in commands:
        # No use of kubectl apply, patch, scale, edit, exec, or logs.
        data = json.loads(run(command))
        receipt = clock()
        snapshots[kind] = {'observed_at_utc': receipt, 'resource_version':
                           (data.get('metadata') or {}).get('resourceVersion'),
                           'data': data}
        if kind == 'hpa':
            row = candidate('hpa.status.lastScaleTime', 'HPA_LAST_SCALE_TIME',
                (data.get('status') or {}).get('lastScaleTime'), receipt,
                (data.get('metadata') or {}).get('uid', hpa_name),
                quality='HPA_STATUS_POLL_NOT_T1_T2_NATIVE_BOUNDARY')
            if row: candidates.append(row)
        elif kind == 'pods':
            for pod in data.get('items', []):
                meta = pod.get('metadata') or {}
                status = pod.get('status') or {}
                uid = meta.get('uid', '')
                entries = [('POD_CREATED', meta.get('creationTimestamp'))]
                for c in status.get('containerStatuses', []):
                    entries.append(('CONTAINER_STARTED',
                                    ((c.get('state') or {}).get('running') or {}).get('startedAt')))
                for condition in status.get('conditions', []):
                    if condition.get('type') == 'Ready' and condition.get('status') == 'True':
                        entries.append(('POD_READY_CONDITION', condition.get('lastTransitionTime')))
                for typ, occurred in entries:
                    row = candidate('pod.status', typ, occurred, receipt, uid,
                                    quality='K8S_POD_SNAPSHOT_NOT_CANONICAL_T_STAGE')
                    if row: candidates.append(row)
    return {'schema': 'RBAAC-V1-LIVE-ARRIVAL-SNAPSHOT-R01',
            'context': context, 'namespace': namespace,
            'hpa_name': hpa_name, 'label_selector': label_selector,
            'snapshots': snapshots, 'candidates': candidates,
            'limitations': [
                'Snapshot receipt times are conservative upper bounds, not exact event delivery times',
                'Candidate timestamps are not automatically canonical T0-T8 evidence',
                'T0 and T8 require separate timestamped SLO-window instrumentation',
                'T7 requires request-to-pod activation evidence; EndpointSlice readiness alone is insufficient',
                'No live RBAAC action or stage diagnosis authorized',
            ],
            'live_action_authorized': False, 'kubernetes_mutations': 0}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--context', default='net470-v3')
    ap.add_argument('--namespace', default='net470-v3')
    ap.add_argument('--hpa', default='processing-hpa')
    ap.add_argument('--selector', default='app.kubernetes.io/name=processing')
    ap.add_argument('--output', required=True)
    args = ap.parse_args()
    dest = Path(args.output).resolve()
    dest.parent.mkdir(parents=True, exist_ok=True)
    # Exclusive creation: repeat captures must choose unique filenames.
    if dest.exists():
        raise SystemExit('OUTPUT_ALREADY_EXISTS: choose a new timestamped output')
    data = capture(args.context, args.namespace, args.hpa, args.selector)
    with dest.open('x', encoding='utf-8') as f:
        json.dump(data, f, indent=2, sort_keys=True)
        f.write('\n')
    print('RBAAC_LIVE_ARRIVALS_READ_ONLY=PASS')
    print(f'OUTPUT={dest}')
    print(f'CANDIDATES={len(data["candidates"])}')
    print('QUALIFIED_T0_T8_STAGE_EVENTS=0')
    print('KUBERNETES_MUTATIONS=NONE')


if __name__ == '__main__':
    main()
