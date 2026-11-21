"""Read-only conversion of recorded RBAAC online evidence to shadow input.

The only fact established by a live-arrivals *candidate* is that the collector
saw a Kubernetes record at its observed_at_utc. No candidate is promoted to a
canonical T0..T8 stage event or to live authorization.
"""
from __future__ import annotations
import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from .online_slo import utc, stamp

SCHEMA = 'RBAAC-V1-SHADOW-INPUT-R01'

def load_jsonl(path: Path) -> list[dict[str,Any]]:
    if not path.is_file(): raise FileNotFoundError(f'missing evidence: {path}')
    result=[]
    for i,line in enumerate(path.read_text(encoding='utf-8-sig').splitlines(),1):
        if not line.strip():continue
        item=json.loads(line)
        if not isinstance(item,dict):raise ValueError(f'{path}: line {i} not object')
        result.append(item)
    return result

def make_bundle(*, slo_rows:list[dict[str,Any]], k8s_rows:list[dict[str,Any]],
                asof_utc:str, phase:str='high-challenge') -> dict[str,Any]:
    asof=utc(asof_utc)
    if phase not in ('high-challenge','low-recovery','post-observation'):
        raise ValueError('unknown phase')
    windows=[]
    for row in slo_rows:
        if row.get('phase_id')!=phase:continue
        observed=utc(row['observed_at_utc'])
        end=utc(row['window_end_utc'])
        start=utc(row['window_start_utc'])
        if end-start != __import__('datetime').timedelta(seconds=15):
            raise ValueError('invalid window duration')
        if observed < end:raise ValueError('window observed before window end')
        if observed>asof:continue
        complete=row['complete_asof']
        if type(complete) is not bool:raise ValueError('complete_asof not boolean')
        p95=row.get('p95_ms')
        if p95 is not None and (not isinstance(p95,(int,float)) or p95<0):
            raise ValueError('p95 invalid')
        # Keep historical first-seen results exactly; never replace with retrospective reconstruction.
        windows.append({'phase':phase,'window_start_utc':stamp(start),
                        'window_end_utc':stamp(end),'observed_at_utc':stamp(observed),
                        'expected':int(row['expected']),'completed_seen':int(row['completed_seen']),
                        'complete_asof':complete,'p95_ms':p95})
    windows.sort(key=lambda x:x['window_end_utc'])
    if len({w['window_end_utc'] for w in windows})!=len(windows):
        raise ValueError('duplicate online SLO window')
    candidates=[]; k8s_snapshots=0
    for rec in k8s_rows:
        observed=utc(rec['observed_at_utc'])
        if observed>asof:continue
        k8s_snapshots+=1
        for c in rec.get('candidates',[]):
            if c.get('canonical_stage_qualified') is True:
                # The candidate stream is not an authoritative event source, even if a flag is erroneously set.
                raise ValueError('candidate incorrectly claims canonical-stage qualification')
            availability=c.get('observed_at_utc')
            if availability and utc(availability)<=asof:
                candidates.append({'candidate':c.get('candidate'), 'source':c.get('source'),
                    'source_identity':c.get('source_identity'),
                    'occurred_at_utc':c.get('occurred_at_utc'),
                    'observed_at_utc':availability,'canonical_stage_qualified':False})
    # Deliberately leave these fields unfilled; the existing snapshot has no validated
    # numeric HPA state / replica / readiness or independent CPU+memory telemetry.
    return {'schema':SCHEMA,'asof_utc':stamp(asof),'phase':phase,
            'slo_windows':windows,'stage_events':[],'hpa':{},'supporting_checks':{},
            'source_audit':{'type':'RECORDED_ONLINE_EVIDENCE_ADAPTER',
               'slo_windows_asof':len(windows),'kubernetes_snapshots_asof':k8s_snapshots,
               'k8s_candidates_asof':len(candidates),
               'candidate_sample':candidates[:5],
               'constraints':['Do not promote Kubernetes event candidates to T0-T8',
                              'Missing HPA replicas, CPU, memory, and matched pilot remain unknown',
                              'Recorded as-of replay, not authenticated live streaming input',
                              'No action authorized; never use this adapter to execute Kubernetes writes']}}

def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--online-slo',required=True,type=Path)
    p.add_argument('--k8s-arrivals',required=True,type=Path)
    p.add_argument('--asof-utc',required=True)
    p.add_argument('--phase',default='high-challenge',choices=['high-challenge','low-recovery','post-observation'])
    p.add_argument('--output',required=True,type=Path)
    a=p.parse_args(argv)
    if a.output.exists():p.error('output exists: refusing overwrite')
    if a.output.resolve() in (a.online_slo.resolve(),a.k8s_arrivals.resolve()):
        p.error('output equals source')
    result=make_bundle(slo_rows=load_jsonl(a.online_slo),
        k8s_rows=load_jsonl(a.k8s_arrivals),asof_utc=a.asof_utc,phase=a.phase)
    a.output.parent.mkdir(parents=True,exist_ok=True)
    with a.output.open('x',encoding='utf-8') as f:json.dump(result,f,indent=2,sort_keys=True)
    print('RBAAC_REAL_EVIDENCE_ADAPTER=PASS')
    print('SLO_WINDOWS_ASOF='+str(len(result['slo_windows'])))
    print('T0_T8_QUALIFIED_EVENTS=0')
    print('KUBERNETES_MUTATIONS=0')
    print('OUTPUT='+str(a.output))
    return 0

if __name__=='__main__':raise SystemExit(main())
