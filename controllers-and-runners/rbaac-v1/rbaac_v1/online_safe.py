"""RBAAC-V1 Step 4: availability-aware, fail-closed observation builder.

This is NOT a Kubernetes client or an executor. It accepts externally recorded
SLO windows and event-arrival records, retaining the distinction between
native event time and collector receipt time. No action is ever authorized.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .historical_replay import POLICY, STAGES, dt, utcstr


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    with path.open(encoding='utf-8-sig') as fh:
        rows=[json.loads(s) for s in fh if s.strip()]
    if not rows:
        raise ValueError(f'empty input: {path}')
    if not all(isinstance(x,dict) for x in rows):
        raise ValueError('JSONL rows must be objects')
    return rows


def load_budget(path: Path) -> dict[str, Any]:
    with path.open(encoding='utf-8-sig') as fh:
        calibration=json.load(fh)
    if calibration.get('schema')!='NET470-PART2-STAGE-BUDGETS-V1' or calibration.get('source_treatment')!='C2':
        raise ValueError('unexpected calibration source')
    for s in STAGES:
        e=calibration.get('budgets',{}).get(s)
        if not isinstance(e,dict) or not math.isfinite(float(e.get('budget_seconds',0))) or float(e['budget_seconds'])<=0:
            raise ValueError(f'missing stage budget {s}')
    return calibration


def validate_arrivals(records: list[dict[str,Any]]) -> list[dict[str,Any]]:
    """Accept only directly evidenced event availability. Event-time alone is rejected."""
    out=[]
    seen={}
    for r in records:
        stage=r.get('event')
        if stage not in {f'T{i}' for i in range(9)}:
            raise ValueError('unsupported event identity')
        if stage in seen:
            raise ValueError(f'duplicate event: {stage}')
        at=dt(r['occurred_at_utc']);received=dt(r['observed_at_utc'])
        if received<at:
            raise ValueError(f'event arrives before occurrence: {stage}')
        if r.get('evidence_source') in (None,'','UNKNOWN','RECONSTRUCTED','INFERRED'):
            raise ValueError(f'unqualified evidence source: {stage}')
        if r.get('availability_proven') is not True:
            raise ValueError(f'availability not proven: {stage}')
        seen[stage]=True
        out.append({'event':stage,'occurred':at,'observed':received,'evidence_source':r['evidence_source'],
                    'measurement_quality':r.get('measurement_quality','NOT_REPORTED')})
    return out


def asof_observed_stage(events: list[dict[str,Any]],now: datetime) -> dict[str,Any]:
    """Only contiguous T0..Ti whose collector arrival <= now qualify.

    Receipt may be out of order; T7 cannot be used if T6 is not yet known.
    An interval-censored boundary taints every subsequent online stage.
    """
    known={x['event']:x for x in events if x['observed']<=now}
    contiguous=[]
    for i in range(9):
        x=known.get(f'T{i}')
        if x is None:break
        if contiguous and x['occurred']<contiguous[-1]['occurred']:
            raise ValueError('non-monotonic event occurrence')
        contiguous.append(x)
    if not contiguous:
        return {'stage':None,'elapsed_seconds':None,'quality':'T0_ARRIVAL_NOT_PROVEN','known_boundaries':0}
    latest=contiguous[-1]
    if latest['event']=='T8':
        return {'stage':None,'elapsed_seconds':None,'quality':'RECOVERY_PATH_COMPLETE','known_boundaries':len(contiguous)}
    if any(x['measurement_quality'] in ('INTERVAL_CENSORED','UNCERTAIN','UPPER_BOUND') for x in contiguous):
        return {'stage':None,'elapsed_seconds':None,'quality':'UNQUALIFIED_BOUNDARY_UNCERTAINTY','known_boundaries':len(contiguous)}
    idx=int(latest['event'][1:])
    return {'stage':f'T{idx}_T{idx+1}',
            'elapsed_seconds':(now-latest['occurred']).total_seconds(),
            'quality':'OBSERVED_CONTIGUOUS_BOUNDARIES', 'known_boundaries':len(contiguous),
            'stage_start_occurrence_utc':utcstr(latest['occurred']),
            'stage_start_available_utc':utcstr(latest['observed'])}


def bool_field(value:Any,key:str)->bool:
    if value is True or str(value).lower()=='true':return True
    if value is False or str(value).lower()=='false':return False
    raise ValueError(f'invalid {key}')


def build(windows:list[dict[str,Any]], arrivals:list[dict[str,Any]], calibration:dict[str,Any]) -> tuple[list[dict[str,Any]],dict[str,Any]]:
    events=validate_arrivals(arrivals)
    ordered=sorted(windows,key=lambda x:dt(x['window_end_utc']))
    bad=good=0;breach=False;recovered=False
    previous_end=None;log=[]
    for w in ordered:
        end=dt(w['window_end_utc']);start=dt(w['window_start_utc'])
        if previous_end is not None and end<=previous_end:raise ValueError('duplicate window end')
        previous_end=end
        if abs((end-start).total_seconds()-POLICY['window_seconds'])>0.01:
            raise ValueError('SLO window duration mismatch')
        complete=bool_field(w['complete'],'complete')
        p95=float(w['p95_ms']);completed=int(w['completed']);errors=int(w['errors'])
        if not math.isfinite(p95) or p95<0 or completed<0 or errors<0:raise ValueError('invalid SLO metrics')
        slo_good=complete and completed>0 and errors==0 and p95<=POLICY['slo_p95_ms']
        if 'slo_good' in w and bool_field(w['slo_good'],'slo_good')!=slo_good:
            raise ValueError('SLO flag inconsistent with frozen policy')
        phase=w['phase_id']
        if not breach and phase=='high-challenge':
            bad=0 if slo_good else bad+1
            if bad>=POLICY['breach_windows']:breach=True
        if breach and not recovered:
            if phase in ('low-recovery','post-observation'):
                good=good+1 if slo_good else 0
                if good>=POLICY['recovery_windows']:recovered=True
            elif phase=='high-challenge':good=0
        state=asof_observed_stage(events,end)
        stage=state['stage'];budget=float(calibration['budgets'][stage]['budget_seconds']) if stage else None
        elapsed=state['elapsed_seconds']
        excess=max(0.0,(elapsed-budget)/budget) if budget is not None else None
        reasons=['LIVE_MUTATIONS_DISABLED']
        if not breach:reasons.append('QUALIFYING_BREACH_NOT_YET_CONFIRMED')
        if state['quality']!='OBSERVED_CONTIGUOUS_BOUNDARIES':reasons.append(state['quality'])
        if stage and stage!='T1_T2':reasons.append('NO_QUALIFIED_STAGE_ACTION')
        # No as-of matched action pilots or CPU/memory increment estimates were supplied.
        reasons.append('MATCHED_ACTION_BENEFIT_AND_RESOURCE_GUARDS_UNVERIFIED')
        log.append({'window_end_utc':utcstr(end),'phase':phase,'p95_ms':p95,'slo_good':slo_good,
                    'breach_confirmed':breach,'recovery_confirmed':recovered,'bad_streak':bad,'good_streak':good,
                    'active_stage':stage,'stage_budget_seconds':budget,
                    'elapsed_stage_seconds':round(elapsed,6) if elapsed is not None else None,
                    'normalized_elapsed_excess':round(excess,6) if excess is not None else None,
                    'event_availability_quality':state['quality'],'known_boundaries':state['known_boundaries'],
                    'action':'A0','authorized_live':False,'reasons':reasons,'mode':'ONLINE_SAFE_OFFLINE_REPLAY'})
    summary={'schema':'RBAAC-V1-ONLINE-SAFE-R01','windows':len(log), 'events_with_explicit_receipt':len(events),
             'qualified_stage_windows':sum(x['active_stage'] is not None for x in log),
             'breach_confirmed':breach,'recovery_confirmed':recovered,
             'actions_authorized':0,'live_kubernetes_mutations':False,
             'calibration':calibration['schema'], 'policy':POLICY,
             'limitations':['Requires independently recorded collector receipt times for all sequential stage boundaries.',
                            'Cannot reconstruct live availability from completed T0-T8-events.json alone.',
                            'No action pilots, full resource guards or Kubernetes mutation authority.',
                            'Historical replay is not a controlled bottleneck intervention or efficacy result.']}
    return log,summary


def is_within(path:Path, root:Path)->bool:
    try:path.resolve().relative_to(root.resolve());return True
    except ValueError:return False


def main(argv:list[str]|None=None)->int:
    parser=argparse.ArgumentParser(description='Fail-closed stage-arrival replay; does not access Kubernetes')
    parser.add_argument('--slo-windows',type=Path,required=True)
    parser.add_argument('--event-arrivals',type=Path,required=True,help='JSONL with event, occurred_at_utc, observed_at_utc, evidence_source, availability_proven')
    parser.add_argument('--budgets',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--summary',type=Path,required=True)
    args=parser.parse_args(argv)
    sources=[args.slo_windows,args.event_arrivals,args.budgets]
    for path in sources:
        if not path.is_file():parser.error(f'input missing: {path}')
    for path in (args.output,args.summary):
        if path.exists():parser.error(f'output already exists (refusing overwrite): {path}')
        if any(is_within(path,src.parent) for src in (args.slo_windows,args.event_arrivals)):
            # Caller should store outputs under data/rbaac-v1, separate from frozen evidence.
            parser.error('output is inside a source directory')
    if args.output.resolve()==args.summary.resolve():parser.error('outputs must differ')
    with args.slo_windows.open(encoding='utf-8-sig',newline='') as fh:windows=list(csv.DictReader(fh))
    if not windows:parser.error('no windows')
    log,summary=build(windows,load_jsonl(args.event_arrivals),load_budget(args.budgets))
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.summary.parent.mkdir(parents=True,exist_ok=True)
    with args.output.open('x',encoding='utf-8') as fh:
        for x in log:fh.write(json.dumps(x,sort_keys=True)+'\n')
    with args.summary.open('x',encoding='utf-8') as fh:json.dump(summary,fh,indent=2,sort_keys=True)
    print('RBAAC_ONLINE_SAFE_REPLAY=PASS')
    print('WINDOWS='+str(summary['windows']))
    print('QUALIFIED_STAGE_WINDOWS='+str(summary['qualified_stage_windows']))
    print('LIVE_ACTIONS=DISABLED')
    return 0

if __name__=='__main__':raise SystemExit(main())
