"""Read-only RBAAC observation V2. Exact workload-start alignment and post-window drain.

Does not execute workload or authorize any Kubernetes intervention. New-output only.
Two disjoint products: immutable real-time watermarks and retrospective final reconciliation.
"""
from __future__ import annotations
import argparse
import json
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Callable
from .online_slo import OnlineSLO, utc, stamp
from .live_episode import consume_new
from .live_arrivals import capture


def clock_utc():
    return stamp(datetime.now(timezone.utc))


def load_start(phase_file: Path, *, phase: str, run_id: str):
    """Read genuine phase start only from an explicitly matching source record."""
    if not phase_file.is_file():
        return None
    with phase_file.open('r', encoding='utf-8-sig') as handle:
        for line in handle:
            if not line.endswith('\n'):
                break
            if not line.strip():
                continue
            record = json.loads(line)
            if record.get('run_id') != run_id or record.get('phase_id') != phase:
                continue
            value = record.get('actual_start_utc')
            if not value:
                raise ValueError('phase record missing actual_start_utc')
            utc(value)
            return value
    return None


def final_windows(slo: OnlineSLO):
    """Retrospective final availability; not an online controller decision."""
    results=[]
    for idx in range(slo.duration//15):
        start=slo.start+timedelta(seconds=15*idx)
        end=start+timedelta(seconds=15)
        relevant=[r for r,_ in slo.rows.values() if start<=utc(r['scheduled_time_utc'])<end]
        finished=[r for r in relevant if r.get('outcome')=='completed' and r.get('client_elapsed_ms') not in (None,'')]
        ordered=sorted(float(r['client_elapsed_ms']) for r in finished)
        import math
        p95=ordered[math.ceil(len(ordered)*0.95)-1] if ordered else None
        expected=slo.rate*15
        results.append(dict(window_index=idx,expected=expected,recorded=len(relevant),completed=len(finished),
                            p95_ms=p95,fully_recorded=(len(relevant)==expected),
                            final_slo_good=(len(relevant)==expected and len(finished)==expected and p95 is not None and p95<=123.472)))
    return results


def run(*, stream:Path, phase_file:Path, run_id:str, phase:str, rate_rps:int,
        duration_seconds:int, output:Path, context='net470-v3',namespace='net470-v3',
        hpa='processing-hpa',selector='app.kubernetes.io/name=processing',
        poll_seconds=1.0,capture_every_seconds=5.0,drain_seconds=60.0,
        sampler=capture,clock:Callable=clock_utc,sleep=time.sleep,dry_run=False):
    if context!='net470-v3' or namespace!='net470-v3':raise ValueError('wrong context')
    if not run_id.startswith('V3-K-RBAAC-OBS-'):raise ValueError('run_id not RBAAC development run')
    if not (0.2<=poll_seconds<=10 and capture_every_seconds>=1 and 0<=drain_seconds<=180):raise ValueError('invalid intervals')
    if output.exists():raise FileExistsError(f'output exists: {output}')
    if dry_run:
        return {'dry_run':True,'workload_launched':False,'live_action_authorized':False,'kubernetes_mutations':0}
    output.mkdir(parents=True,exist_ok=False)
    sla=None;offset=0;pending=b'';first_seen=0;snapshots=0;errors=[];next_capture=0
    real_time=output/'online-slo.jsonl';k8s=output/'k8s-arrivals.jsonl'
    # If workload never starts, refuse to manufacture SLO records.
    start_wait=time.monotonic()
    with real_time.open('x',encoding='utf-8',buffering=1) as audit, k8s.open('x',encoding='utf-8',buffering=1) as events:
        while time.monotonic()-start_wait<45:
            start=load_start(phase_file,phase=phase,run_id=run_id)
            if start:
                sla=OnlineSLO(phase=phase,phase_start_utc=start,rate_rps=rate_rps,duration_seconds=duration_seconds)
                break
            sleep(poll_seconds)
        if sla is not None:
            deadline=utc(start).timestamp()+duration_seconds+drain_seconds
            expected=rate_rps*duration_seconds
            while time.time()<deadline:
                records,offset,pending=consume_new(stream,offset,pending)
                receipt=clock()
                for row in records:
                    if row.get('run_id')!=run_id:
                        errors.append('FOREIGN_RUN_ID_RECORD')
                        continue
                    if sla.ingest(row,receipt):first_seen+=1
                for decision in sla.emit_due(clock()):
                    decision['qualification']='PROVISIONAL_NOT_AN_ESTABLISHED_SERVICE_BREACH'
                    audit.write(json.dumps(decision,sort_keys=True)+'\n')
                if time.monotonic()>=next_capture:
                    try:
                        snap=sampler(context,namespace,hpa,selector)
                        events.write(json.dumps({'observed_at_utc':clock(), 'candidates':snap['candidates'],
                                                'canonical_stage_qualified':False,'authorized_live':False})+'\n')
                        snapshots+=1
                    except Exception as exc:
                        errors.append(f'SAMPLER:{type(exc).__name__}:{exc}')
                    next_capture=time.monotonic()+capture_every_seconds
                if first_seen>=expected and sla.next_index==duration_seconds//15:
                    break
                sleep(poll_seconds)
    if sla is None:
        status='NO_VERIFIED_PHASE_START'
        final=[]
    else:
        final=final_windows(sla)
        status=('COMPLETE_FINAL_COVERAGE' if first_seen==rate_rps*duration_seconds and
                sla.next_index==duration_seconds//15 and all(x['fully_recorded'] for x in final)
                else 'INCOMPLETE_FINAL_COVERAGE')
    with (output/'final-reconciliation.json').open('x',encoding='utf-8') as f:json.dump(final,f,indent=2)
    summary={'schema':'RBAAC-V1-LIVE-OBSERVATION-V2','status':status,
             'actual_phase_start_utc':start if sla is not None else None,
             'request_records_first_seen':first_seen,
             'expected_records':rate_rps*duration_seconds,
             'slo_windows_emitted':sla.next_index if sla is not None else 0,
             'expected_windows':duration_seconds//15,'k8s_snapshots':snapshots,
             'collector_errors':errors,'provisional_windows_not_authoritative':True,
             'live_action_authorized':False,'kubernetes_mutations':0,
             'notes':['Window-as-of outputs remain append-only and may be incomplete at 2s grace.',
                      'Final reconciliation is retrospective; never substitute final values for online decisions.',
                      'No T0-T8 online stage qualification or controller performance inference.']}
    with (output/'summary.json').open('x',encoding='utf-8') as f:json.dump(summary,f,indent=2)
    return summary


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for flag in ('stream','phase-file','output'):p.add_argument('--'+flag,type=Path,required=True)
    p.add_argument('--run-id',required=True)
    p.add_argument('--phase',required=True,choices=('high-challenge','low-recovery','post-observation'))
    p.add_argument('--rate-rps',type=int,required=True)
    p.add_argument('--duration-seconds',type=int,required=True)
    p.add_argument('--context',default='net470-v3')
    p.add_argument('--namespace',default='net470-v3')
    p.add_argument('--drain-seconds',type=float,default=60)
    p.add_argument('--dry-run',action='store_true')
    a=p.parse_args()
    result=run(stream=a.stream,phase_file=a.phase_file,run_id=a.run_id,phase=a.phase,
        rate_rps=a.rate_rps,duration_seconds=a.duration_seconds,output=a.output,
        context=a.context,namespace=a.namespace,drain_seconds=a.drain_seconds,dry_run=a.dry_run)
    print(json.dumps(result,indent=2))
    return 0 if result.get('dry_run') or result.get('status')=='COMPLETE_FINAL_COVERAGE' else 2
if __name__=='__main__':raise SystemExit(main())
