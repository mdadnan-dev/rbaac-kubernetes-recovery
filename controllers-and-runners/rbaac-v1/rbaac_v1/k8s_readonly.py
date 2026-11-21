"""Parse a separately captured kubectl read-only snapshot. No kubectl execution.

A snapshot cannot prove a live recovery stage or SLO breach. Such fields remain
unobserved unless explicitly supplied with measured provenance. Never infer a
T1_T2 delay from HPA desired/current replica differences alone.
"""
from __future__ import annotations

from typing import Any, Mapping


def _count_ready_endpoints(data: Mapping[str, Any], service_name: str) -> int | None:
    items = data.get('items')
    if not isinstance(items, list):
        return None
    selected = [i for i in items if (i.get('metadata') or {}).get('labels', {}).get('kubernetes.io/service-name') == service_name]
    if not selected:
        return None
    ids = set()
    for slice_ in selected:
        for endp in slice_.get('endpoints', []):
            if (endp.get('conditions') or {}).get('ready') is True:
                uid = (endp.get('targetRef') or {}).get('uid')
                if uid:
                    ids.add(uid)
                else:
                    ids.add(tuple(endp.get('addresses', [])))
    return len(ids)


def parse_snapshot(snapshot: Mapping[str, Any], *, service_name: str) -> dict[str, Any]:
    """Return factual observed HPA/endpoint fields only; no stage classification."""
    hpa = snapshot.get('hpa')
    if not isinstance(hpa, dict):
        raise ValueError('snapshot requires an HPA JSON object')
    status = hpa.get('status') or {}
    current = status.get('currentReplicas')
    desired = status.get('desiredReplicas')
    if not isinstance(current, int) or not isinstance(desired, int):
        raise ValueError('HPA currentReplicas/desiredReplicas not available')
    cpu = None
    for metric in status.get('currentMetrics') or []:
        resource = metric.get('resource') or {}
        if resource.get('name') == 'cpu':
            cpu = (resource.get('current') or {}).get('averageUtilization')
            break
    return {
        'hpa_name': (hpa.get('metadata') or {}).get('name'),
        'namespace': (hpa.get('metadata') or {}).get('namespace'),
        'current_replicas': current,
        'desired_replicas': desired,
        'hpa_cpu_percent': cpu,
        'ready_processing_endpoints': _count_ready_endpoints(snapshot.get('endpointslices') or {}, service_name),
        'active_recovery_stage': None,
        'window_p95_ms': None,
        'stage_budget_seconds': None,
        'qualified_for_live_action': False,
        'mode': 'READ_ONLY_TELEMETRY',
        'limitations': ['No stage boundary inferred from HPA status',
                        'No latency or complete SLO window in kubectl HPA status',
                        'EndpointSlice readiness is not request routing proof',
                        'No cluster memory utilization or action benefit estimate collected'],
    }
