"""Isolated RBAAC-V1 observation runner; never patches/scales Kubernetes.

Attaches to an existing, separately launched workload. It reads an append-only
JSONL request-result stream, records first *monitor* receipt time, and collects
read-only Kubernetes snapshots. It does not launch, reset or mutate workloads.
"""
from __future__ import annotations
import argparse
from datetime import datetime,timezone
import json
from pathlib import Path
import time
from typing import Any
from .online_slo import OnlineSLO, stamp
from .live_arrivals import capture

def now() -> str:return stamp(datetime.now(timezone.utc))

def consume_new(path:Path, offset:int, pending:bytes=b'') -> tuple[list[dict[str,Any]],int,bytes]:
    if not path.exists():return [],offset,pending
    with path.open('rb') as f:
        f.seek(offset)
        chunk=f.read()
        new_offset=f.tell()
    buffer=pending+chunk
    lines=buffer.split(b'\n')
    rest=lines.pop()
    result=[]
    for line in lines:
        if line.strip():
            data=json.loads(line.decode('utf-8-sig'))
            if not isinstance(data,dict):raise ValueError('request row not object')
            result.append(data)
    return result,new_offset,rest

def run(*, stream:Path, phase:str, phase_start_utc:str, rate_rps:int,
        duration_seconds:int, output:Path, context:str='net470-v3',
        namespace:str='net470-v3', hpa:str='processing-hpa',
        selector:str='app.kubernetes.io/name=processing',
        capture_every_seconds:float=5.0, poll_seconds:float=1.0,
        max_seconds:float|None=None, dry_run:bool=False,
        sampler=capture, clock=now, sleep=time.sleep) ->dict[str,Any]:
    if context!='net470-v3' or namespace!='net470-v3':raise ValueError('unexpected cluster context/namespace')
    if not 0.2<=poll_seconds<=15 or capture_every_seconds<1:raise ValueError('invalid polling intervals')
    slo=OnlineSLO(phase=phase,phase_start_utc=phase_start_utc,rate_rps=rate_rps,
                  duration_seconds=duration_seconds)
    root=output.resolve()
    if root.exists():raise FileExistsError(f'output exists: {root}')
    if dry_run:return {'dry_run':True,'output':str(root),'phase':phase,
                       'workload_launched':False,'kubernetes_mutations':0}
    root.mkdir(parents=True,exist_ok=False)
    audit=(root/'online-slo.jsonl').open('x',encoding='utf-8',buffering=1)
    observations=(root/'k8s-arrivals.jsonl').open('x',encoding='utf-8',buffering=1)
    offset=0;pending=b'';count=0;snapshots=0;errors=[]
    from .online_slo import utc
    deadline=utc(phase_start_utc).timestamp()+duration_seconds+35
    if max_seconds is not None:deadline=min(deadline,time.time()+max_seconds)
    next_capture=0.0
    try:
        while time.time()<deadline and slo.next_index<duration_seconds//15:
            records,offset,pending=consume_new(stream,offset,pending)
            received=clock()
            for row in records:
                if slo.ingest(row,received):count+=1
            for decision in slo.emit_due(clock()):
                audit.write(json.dumps(decision,sort_keys=True)+'\n')
            if time.monotonic()>=next_capture:
                try:
                    snap=sampler(context,namespace,hpa,selector)
                    # Store only extracted metadata/candidates rather than entire raw cluster objects.
                    safe={'observed_at_utc':clock(),'candidates':snap['candidates'],
                          'resource_versions':{k:v.get('resource_version') for k,v in snap['snapshots'].items()},
                          'canonical_stage_qualified':False,'live_action_authorized':False}
                    observations.write(json.dumps(safe,sort_keys=True)+'\n');snapshots+=1
                except Exception as exc:
                    errors.append(f'{type(exc).__name__}:{exc}')
                    observations.write(json.dumps({'observed_at_utc':clock(),'collector_error':str(exc),
                                                   'live_action_authorized':False})+'\n')
                next_capture=time.monotonic()+capture_every_seconds
            sleep(poll_seconds)
        # Report incomplete coverage instead of claiming a successful episode.
        status='OBSERVATION_COMPLETE' if slo.next_index==duration_seconds//15 else 'PARTIAL_OBSERVATION'
    finally:
        audit.close();observations.close()
    summary={'schema':'RBAAC-V1-LIVE-EPISODE-OBSERVATION-R01','status':status,
             'phase_id':phase,'phase_start_utc':phase_start_utc,'rate_rps':rate_rps,
             'duration_seconds':duration_seconds,'stream':str(stream),
             'request_records_first_seen':count,'slo_windows_emitted':slo.next_index,
             'expected_windows':duration_seconds//15,'k8s_snapshots':snapshots,
             'collector_errors':errors,'new_events_qualified':0,
             'workload_launched':False,'live_action_authorized':False,'kubernetes_mutations':0,
             'limitations':['Results written after window watermark may be missing: incomplete windows fail closed',
                            'No actual T0-T8 qualified stage boundaries or action efficacy',
                            'Run only with a fresh run-specific request JSONL; no frozen datasets']}
    with (root/'summary.json').open('x',encoding='utf-8') as f:json.dump(summary,f,indent=2)
    return summary

def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--stream',type=Path,required=True,help='new, run-specific live_request_results.jsonl')
    p.add_argument('--phase',required=True,choices=['high-challenge','low-recovery','post-observation'])
    p.add_argument('--phase-start-utc',required=True,help='measured actual workload phase start in UTC')
    p.add_argument('--rate-rps',type=int,required=True)
    p.add_argument('--duration-seconds',type=int,required=True)
    p.add_argument('--output',type=Path,required=True)
    p.add_argument('--context',default='net470-v3');p.add_argument('--namespace',default='net470-v3')
    p.add_argument('--hpa',default='processing-hpa');p.add_argument('--selector',default='app.kubernetes.io/name=processing')
    p.add_argument('--dry-run',action='store_true')
    args=p.parse_args(argv)
    result=run(stream=args.stream,phase=args.phase,phase_start_utc=args.phase_start_utc,
               rate_rps=args.rate_rps,duration_seconds=args.duration_seconds,output=args.output,
               context=args.context,namespace=args.namespace,hpa=args.hpa,
               selector=args.selector,dry_run=args.dry_run)
    print(json.dumps(result,indent=2))
    return 0 if result.get('status')!='PARTIAL_OBSERVATION' else 2

if __name__=='__main__':raise SystemExit(main())
