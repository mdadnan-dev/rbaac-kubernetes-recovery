"""Retrospective phase reconciliation, not a live RBAAC controller.

Requires complete final windows from all phases; does not infer T0-T8 or causal recovery.
Only finalized source records may contribute. No Kubernetes write operations.
"""
from __future__ import annotations
import argparse, json, math
from pathlib import Path
from datetime import datetime, timezone

PHASES=('high-challenge','low-recovery','post-observation')
THETA=123.472

def parse_time(value):
    if not isinstance(value,str):raise ValueError('missing time')
    dt=datetime.fromisoformat(value.replace('Z','+00:00'))
    if dt.tzinfo is None:raise ValueError('naive time')
    return dt.astimezone(timezone.utc)

def reconcile(root:Path):
    root=Path(root).resolve()
    records=[];phase_stats=[];bad=0;good=0;breach_at=None;recovery_at=None;prior_end=None
    for phase in PHASES:
        p=root/'phases'/phase/'observation'
        summary=json.loads((p/'summary.json').read_text(encoding='utf-8'))
        windows=json.loads((p/'final-reconciliation.json').read_text(encoding='utf-8'))
        if summary.get('status')!='COMPLETE_FINAL_COVERAGE':
            raise ValueError(f'{phase}: incomplete final coverage')
        if summary.get('collector_errors'):
            raise ValueError(f'{phase}: collector errors')
        if len(windows)!=summary.get('expected_windows'):
            raise ValueError(f'{phase}: wrong window count')
        start=parse_time(summary['actual_phase_start_utc'])
        if prior_end is not None and start<prior_end:raise ValueError('overlapping phase timestamps')
        if prior_end is not None and (start-prior_end).total_seconds()>0.001:
            good=0;bad=0
        phase_stats.append({'phase':phase,'start_utc':summary['actual_phase_start_utc'],'request_records':summary['request_records_first_seen'],
                            'expected_records':summary['expected_records'],'windows':len(windows),'gap_since_previous_seconds':
                            None if prior_end is None else round((start-prior_end).total_seconds(),6)})
        for i,w in enumerate(windows):
            if int(w['window_index'])!=i:raise ValueError(f'{phase}: bad window index')
            if int(w['expected'])!=int(w['recorded']) or int(w['completed'])!=int(w['expected']) or w['fully_recorded'] is not True:
                raise ValueError(f'{phase}: incomplete window {i}')
            end=start.timestamp()+(i+1)*15
            good_window=(w.get('final_slo_good') is True)
            if good_window:
                good+=1;bad=0
            else:
                bad+=1;good=0
            # Only a high-challenge violation can establish the qualifying breach.
            # Recovery can be confirmed in low recovery/post observation after a breach.
            if phase=='high-challenge' and breach_at is None and bad>=2:
                breach_at=datetime.fromtimestamp(end,timezone.utc).isoformat().replace('+00:00','Z')
            if phase!='high-challenge' and breach_at is not None and recovery_at is None and good>=8:
                recovery_at=datetime.fromtimestamp(end,timezone.utc).isoformat().replace('+00:00','Z')
            records.append({'phase':phase,'window':i,'p95_ms':w.get('p95_ms'), 'final_slo_good':good_window,
                            'breach_confirmed_final':breach_at is not None,'recovery_confirmed_final':recovery_at is not None})
        prior_end=datetime.fromtimestamp(start.timestamp()+len(windows)*15,timezone.utc)
        # Do not let apparent compliance during an unobserved gap earn a recovery window.
        if phase=='high-challenge':good=0
        if phase=='low-recovery':
            # Valid only for continuous 15-s compliant windows; if a gap to post-observation, reset.
            pass
    return {'schema':'RBAAC-V1-RETROSPECTIVE-EPISODE-RECONCILIATION-R01',
            'qualification':'RETROSPECTIVE_FINAL_ONLY_NOT_ONLINE_DIAGNOSIS',
            'phases':phase_stats,'final_windows':records,'breach_confirmed_final':breach_at is not None,
            'breach_at_utc':breach_at,'recovery_confirmed_final':recovery_at is not None,'recovery_at_utc':recovery_at,
            'live_actions_authorized':False,'kubernetes_mutations_by_rbaac':0,
            'limitations':['Final-window timestamps are not collector availability timestamps',
                           'T0-T8 online diagnosis, measured stage attribution, and action efficacy not established',
                           'Unmonitored transition gaps are excluded; recovery timing is not a controlled T0-T8 outcome']}

def main():
    ap=argparse.ArgumentParser();ap.add_argument('--root',type=Path,required=True);ap.add_argument('--output',type=Path,required=True)
    args=ap.parse_args()
    if args.output.exists():raise SystemExit('OUTPUT_ALREADY_EXISTS')
    result=reconcile(args.root)
    args.output.parent.mkdir(parents=True,exist_ok=True)
    with args.output.open('x',encoding='utf-8') as handle:json.dump(result,handle,indent=2)
    print(json.dumps({k:v for k,v in result.items() if k not in ('final_windows','phases','limitations')},indent=2))
if __name__=='__main__':main()
