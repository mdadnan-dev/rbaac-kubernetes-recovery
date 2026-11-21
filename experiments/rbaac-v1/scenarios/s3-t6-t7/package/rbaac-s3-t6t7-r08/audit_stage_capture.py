"""Read-only T0–T8 coverage audit for RBAAC episode event files.

No Kubernetes or workload access. Missing events remain missing. This audit
does not qualify a live action or replace an independent provenance review.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

BOUNDARIES = tuple(f'T{i}' for i in range(9))
SOURCES = {
    'T0': 'WORKLOAD_RUNNER_PHASE_TRANSITION',
    'T1': 'SLO_MONITOR_METRIC_OBSERVATION',
    'T2': 'KUBERNETES_HPA_SUCCESSFUL_RESCALE_EVENT',
    'T3': 'KUBERNETES_POD_CREATION_TIMESTAMP',
    'T4': 'KUBERNETES_POD_SCHEDULED_TRANSITION',
    'T5': 'KUBERNETES_CONTAINER_STARTED_AT',
    'T6': 'KUBERNETES_POD_READY_TRANSITION',
    'T7': 'APPLICATION_REQUEST_TRACE_NEW_POD_ACTIVATION',
    'T8': 'SLO_MONITOR_FIRST_COMPLETE_COMPLIANT_WINDOW',
}


def parse(value: str) -> datetime:
    t = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if t.tzinfo is None: raise ValueError('timezone missing')
    return t.astimezone(timezone.utc)


def audit_file(path: Path) -> dict:
    rows = [json.loads(line) for line in path.read_text(encoding='utf-8-sig').splitlines() if line.strip()]
    if not rows: raise ValueError('empty stage-event file')
    eid = rows[0].get('episode_id')
    if not eid: raise ValueError('episode_id missing')
    previous_hash = None; previous_time = None
    result = {'episode_id': eid, 'source_file': str(path), 'boundaries': {},
              'missing': [], 'qualified_stage_durations_seconds': {},
              'live_action_authorized': False}
    for index, row in enumerate(rows):
        if index >= len(BOUNDARIES) or row.get('boundary') != BOUNDARIES[index]:
            raise ValueError(f'nonsequential T0–T8 record at index {index}')
        boundary = row['boundary']
        if row.get('episode_id') != eid or row.get('source_type') != SOURCES[boundary]:
            raise ValueError(f'wrong episode or native source for {boundary}')
        if row.get('previous_record_sha256') != previous_hash:
            raise ValueError(f'broken hash chain at {boundary}')
        stored = row.get('record_sha256'); body = dict(row); body.pop('record_sha256', None)
        digest = hashlib.sha256(json.dumps(body, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()).hexdigest()
        if digest != stored: raise ValueError(f'invalid hash for {boundary}')
        occurred, observed = parse(row['occurred_at_utc']), parse(row['observed_at_utc'])
        if observed < occurred or (previous_time is not None and occurred < previous_time):
            raise ValueError(f'backward/native-availability time at {boundary}')
        qualified = row.get('qualified') is True and row.get('provenance_attested') is True
        result['boundaries'][boundary] = {
            'status': 'OBSERVED', 'occurred_at_utc': row['occurred_at_utc'],
            'observed_at_utc': row['observed_at_utc'],
            'availability_lag_seconds': (observed - occurred).total_seconds(),
            'qualified_and_attested': qualified, 'source_type': row['source_type'],
            'native_event_id': row.get('native_event_id'),
        }
        if index:
            left = BOUNDARIES[index-1]
            prior = result['boundaries'][left]
            if qualified and prior['qualified_and_attested']:
                result['qualified_stage_durations_seconds'][f'{left}_{boundary}'] = (occurred - previous_time).total_seconds()
        previous_hash = stored; previous_time = occurred
    for boundary in BOUNDARIES[len(rows):]:
        result['boundaries'][boundary] = {'status': 'MISSING', 'reason': 'NO_RECORDED_NATIVE_EVENT'}
        result['missing'].append(boundary)
    result['all_t0_t8_qualified'] = len(rows) == 9 and all(
        x['qualified_and_attested'] for x in result['boundaries'].values())
    return result


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--events-root', required=True, type=Path)
    p.add_argument('--output', required=True, type=Path)
    a = p.parse_args()
    if not a.events_root.is_dir(): p.error('events root does not exist')
    if a.output.exists(): p.error('output exists; refusing overwrite')
    paths = sorted(a.events_root.rglob('canonical-stage-events.jsonl'))
    if not paths: p.error('no canonical-stage-events.jsonl files found')
    records = [audit_file(path) for path in paths]
    ids = [r['episode_id'] for r in records]
    if len(ids) != len(set(ids)): p.error('duplicate episode IDs in event files')
    summary = {'schema':'NET470-C5R3-STAGE-COVERAGE-AUDIT-R01',
               'qualification':'READ_ONLY_COVERAGE_NOT_LIVE_AUTHORITY',
               'episode_count':len(records), 'complete_qualified_t0_t8_count':sum(r['all_t0_t8_qualified'] for r in records),
               'boundary_definitions':SOURCES, 'episodes':records}
    a.output.parent.mkdir(parents=True, exist_ok=True)
    a.output.write_text(json.dumps(summary, indent=2)+'\n',encoding='utf-8')
    print(f"T0_T8_COVERAGE={summary['complete_qualified_t0_t8_count']}/{len(records)}")
    print('LIVE_ACTION_AUTHORIZED=FALSE')
    print('OUTPUT='+str(a.output))


if __name__ == '__main__': main()
