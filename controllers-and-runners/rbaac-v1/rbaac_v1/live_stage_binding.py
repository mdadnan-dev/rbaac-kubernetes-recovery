"""R5-A: as-of audit of contemporaneous Kubernetes candidate evidence.

This does not mint canonical T0..T8 boundaries, assert independent SLO evidence,
or grant Kubernetes write permission. Designed for use in each episode-loop tick.
"""
from __future__ import annotations
from collections import Counter
from typing import Any

from .online_slo import utc, stamp

EXPECTED_SCHEMA = 'RBAAC-V1-LIVE-ARRIVAL-SNAPSHOT-R01'
KIND_MAP = {'hpa': 'HorizontalPodAutoscaler', 'pods': ('PodList', 'List'),
            'endpointslices': ('EndpointSliceList', 'List')}


def bind_live_candidates(capture: dict[str, Any], *, asof_utc: str,
                         context: str = 'net470-v3', namespace: str = 'net470-v3') -> dict[str, Any]:
    """Fail closed on malformed/future/stale evidence; candidates remain unqualified."""
    asof = utc(asof_utc)
    if capture.get('schema') != EXPECTED_SCHEMA or capture.get('context') != context or capture.get('namespace') != namespace:
        raise ValueError('capture schema/context/namespace mismatch')
    if capture.get('live_action_authorized') is not False or capture.get('kubernetes_mutations') != 0:
        raise ValueError('capture must be read-only')
    snapshots = capture.get('snapshots')
    if not isinstance(snapshots, dict) or set(snapshots) != set(KIND_MAP):
        raise ValueError('incomplete Kubernetes snapshots')
    receipt = {}
    for typ, expected_kind in KIND_MAP.items():
        item = snapshots[typ]
        data = item.get('data')
        if not isinstance(data, dict):
            raise ValueError('snapshot object missing')
        allowed = expected_kind if isinstance(expected_kind, tuple) else (expected_kind,)
        if data.get('kind') not in allowed:
            raise ValueError(f'wrong snapshot kind: {typ}')
        at = utc(item['observed_at_utc'])
        if at > asof:
            raise ValueError('snapshot not available by decision time')
        receipt[typ] = at
        if typ == 'hpa':
            meta = data.get('metadata') or {}
            if meta.get('name') != 'processing-hpa' or meta.get('namespace') != namespace:
                raise ValueError('HPA identity mismatch')
        else:
            items = data.get('items')
            if not isinstance(items, list):
                raise ValueError(f'invalid {typ} list')
            for element in items:
                if not isinstance(element, dict):
                    raise ValueError(f'invalid {typ} item')
                if typ == 'pods' and element.get('kind') not in (None, 'Pod'):
                    raise ValueError('non-pod in pod list')
                if typ == 'endpointslices' and element.get('kind') not in (None, 'EndpointSlice'):
                    raise ValueError('non-endpointSlice in endpoint list')
    candidates = capture.get('candidates')
    if not isinstance(candidates, list):
        raise ValueError('candidate list missing')
    counts = Counter()
    for row in candidates:
        if not isinstance(row, dict):
            raise ValueError('invalid candidate')
        if row.get('canonical_stage_qualified') is not False or row.get('authorized_live') is not False:
            raise ValueError('candidate incorrectly promoted to qualified/live')
        if row.get('time_order_valid') is not True or row.get('availability_proven') is not True:
            raise ValueError('invalid candidate time order')
        occurred, observed = utc(row['occurred_at_utc']), utc(row['observed_at_utc'])
        if not occurred <= observed <= asof:
            raise ValueError('candidate unavailable by decision cutoff')
        source = row.get('source')
        source_kind = 'hpa' if source == 'hpa.status.lastScaleTime' else ('pods' if source == 'pod.status' else None)
        if source_kind is None or observed != receipt[source_kind]:
            raise ValueError('candidate source/receipt does not match snapshot')
        if not row.get('source_identity') or not row.get('quality') or not row.get('candidate'):
            raise ValueError('candidate provenance incomplete')
        counts[row['candidate']] += 1
    return {'schema': 'RBAAC-V1-R5A-LIVE-STAGE-BINDING-R01',
            'asof_utc': stamp(asof),
            'capture_receipts_utc': {k: stamp(v) for k,v in receipt.items()},
            'candidate_count': len(candidates), 'candidate_types': dict(sorted(counts.items())),
            'candidate_records_available_asof': True,
            'canonical_t0_t8_event_count': 0,
            'qualified_online_stage': False,
            'eligible_for_live_action': False,
            'kubernetes_mutations': 0,
            'blockers': ['CANDIDATE_SNAPSHOT_NOT_CANONICAL_T0_T8',
                         'T0_T1_T2_AND_T7_T8_INDEPENDENT_INSTRUMENTATION_REQUIRED',
                         'INDEPENDENT_STAGE_CHECKS_NOT_ATTESTED'],
            'limitations': ['Snapshot receipt is an availability upper bound, not native event stream',
                            'Pod and HPA candidates cannot prove all eight sequential stage boundaries',
                            'No stage diagnosis or HPA mutation authorized']}
