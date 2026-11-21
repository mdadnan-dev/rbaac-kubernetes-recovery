"""RBAAC V1 shadow decision from explicit as-of evidence; NEVER mutates Kubernetes.

Unlike retrospective event-time replay, inputs are required to contain collector
receipt times. This module cannot independently authenticate provenance: treat
source timestamps supplied by a caller as evidence requiring external audit.
"""
from __future__ import annotations
import argparse
import json
from dataclasses import asdict
from pathlib import Path
from datetime import timedelta
from typing import Any
from .core import Policy, Telemetry, ActionEstimate, decide
from .online_safe import asof_observed_stage, validate_arrivals, load_budget
from .online_slo import utc, stamp


def _strict_bool(value: Any, key: str) -> bool:
    if type(value) is not bool:
        raise ValueError(f'{key} must be boolean')
    return value


def shadow(bundle: dict[str, Any], calibration: dict[str, Any]) -> dict[str, Any]:
    """Decide at one explicit wall-clock cutoff from as-of available evidence."""
    if bundle.get('schema') != 'RBAAC-V1-SHADOW-INPUT-R01':
        raise ValueError('unknown shadow input schema')
    asof = utc(bundle['asof_utc'])
    phase = bundle.get('phase')
    windows = bundle.get('slo_windows', [])
    if not isinstance(windows, list): raise ValueError('windows must be a list')
    accepted=[]
    for item in windows:
        if item.get('phase') != phase: continue
        a = utc(item['observed_at_utc'])
        start, end = utc(item['window_start_utc']), utc(item['window_end_utc'])
        if (end-start).total_seconds() != 15: raise ValueError('SLO window not 15s')
        if a < end: raise ValueError('window observed before its end')
        if a <= asof and end <= asof:
            accepted.append((end,a,item))
    accepted.sort(key=lambda x:x[0])
    if len({x[0] for x in accepted}) != len(accepted): raise ValueError('duplicate SLO window')
    bad=0
    prior=None
    for end,_,w in accepted:
        complete=_strict_bool(w['complete_asof'],'complete_asof')
        expected=int(w['expected']); seen=int(w['completed_seen'])
        p95=w.get('p95_ms')
        if expected <= 0 or not 0<=seen<=expected: raise ValueError('invalid counts')
        if complete and seen!=expected: raise ValueError('complete window has missing requests')
        if p95 is not None and (not isinstance(p95,(int,float)) or not 0<=p95<1e12):
            raise ValueError('invalid p95')
        if prior is not None and (end-prior).total_seconds()!=15: bad=0
        # Incomplete window alone is not a qualified latency breach.
        violating=complete and p95 is not None and p95>Policy().slo_p95_ms
        bad=bad+1 if violating else 0
        prior=end
    latest=accepted[-1][2] if accepted else None
    confirmed=bad>=2
    # The event source must provide evidence of arrival, independently of event occurrence.
    events=validate_arrivals(bundle.get('stage_events',[]))
    stage=asof_observed_stage(events,asof)
    hpa=bundle.get('hpa',{})
    reasons=[]
    if not latest: reasons.append('NO_ASOF_SLO_WINDOW')
    if not confirmed: reasons.append('NO_TWO_COMPLETE_VIOLATING_WINDOWS')
    if stage['quality']!='OBSERVED_CONTIGUOUS_BOUNDARIES': reasons.append(stage['quality'])
    if stage['stage']!='T1_T2': reasons.append('NOT_ACTIONABLE_A1_STAGE')
    for key in ('current_replicas','desired_replicas','ready_endpoints'):
        if not isinstance(hpa.get(key),int):reasons.append(f'MISSING_{key.upper()}')
    if hpa.get('observed_at_utc'):
        if utc(hpa['observed_at_utc'])>asof: reasons.append('HPA_SNAPSHOT_NOT_YET_AVAILABLE')
    else: reasons.append('HPA_OBSERVATION_TIME_MISSING')
    # Missing memory/CPU and calibrated matched pilot studies must never be invented.
    estimates={}
    pilot=bundle.get('matched_pilot_estimate')
    if pilot is not None:
        if pilot.get('verified') is not True or not str(pilot.get('source','')).strip():
            reasons.append('UNVERIFIED_PILOT_ESTIMATE')
        else:
            estimates['A1']=ActionEstimate(float(pilot['benefit']),float(pilot['incremental_cpu']),
                                           float(pilot['incremental_memory']),str(pilot['source']))
    else:reasons.append('MATCHED_PILOT_ESTIMATE_MISSING')
    if hpa.get('memory_utilization') is None:reasons.append('MEMORY_UTILIZATION_MISSING')
    if hpa.get('cpu_utilization') is None:reasons.append('CPU_UTILIZATION_MISSING')
    # Never let an unproven breach, stage, or HPA observation yield an A1 recommendation.
    can_decide=not any(x in reasons for x in (
        'NO_TWO_COMPLETE_VIOLATING_WINDOWS','NO_ASOF_SLO_WINDOW',
        'NOT_ACTIONABLE_A1_STAGE','HPA_SNAPSHOT_NOT_YET_AVAILABLE',
        'HPA_OBSERVATION_TIME_MISSING','MISSING_CURRENT_REPLICAS',
        'MISSING_DESIRED_REPLICAS','MISSING_READY_ENDPOINTS'))
    diagnosis=None
    if can_decide:
        budget=float(calibration['budgets'][stage['stage']]['budget_seconds'])
        checks=bundle.get('supporting_checks')
        if not isinstance(checks,dict) or not checks or not all(type(v) is bool or v is None for v in checks.values()):
            checks={}
        telem=Telemetry(
            stage=stage['stage'],stage_elapsed_seconds=stage['elapsed_seconds'],
            p95_ms=latest.get('p95_ms'),window_complete=bool(latest['complete_asof']),
            completed_requests=int(latest['completed_seen']),client_errors=int(latest.get('client_errors',0)),
            current_replicas=hpa['current_replicas'],desired_replicas=hpa['desired_replicas'],
            ready_endpoints=hpa['ready_endpoints'],cpu_utilization=hpa.get('cpu_utilization'),
            memory_utilization=hpa.get('memory_utilization'),supporting_checks=checks,
            last_action_elapsed_seconds=bundle.get('last_action_elapsed_seconds'),phase=phase)
        diagnosis=decide(telem,budget,estimates,Policy()).as_dict()
        if diagnosis['reason']!='eligible_hpa_floor_recommendation_not_live_authorized':
            reasons.append('DECISION_ENGINE:'+diagnosis['reason'])
    action='A1' if diagnosis and diagnosis['action']=='A1' else 'A0'
    return {'schema':'RBAAC-V1-SHADOW-DECISION-R01','asof_utc':stamp(asof),
            'mode':'SHADOW_ONLY','stage':stage['stage'],'stage_quality':stage['quality'],
            'qualifying_complete_violation_streak':bad,'qualified_breach':confirmed,
            'slo_windows_available':len(accepted),
            'latest_window_end_utc':stamp(accepted[-1][0]) if accepted else None,
            'recommendation':action,'authorized_live':False,
            'target_min_replicas':diagnosis.get('target_min_replicas') if diagnosis else None,
            'decision_engine':diagnosis,'blocking_or_context_reasons':reasons,
            'kubernetes_mutations':0,
            'limitations':['Input provenance must be independently audited',
                           'No Kubernetes writes, action application or rollback',
                           'A1 recommendation is not evidence of effectiveness']}


def main(argv=None):
    p=argparse.ArgumentParser(description='RBAAC safe shadow decision from explicit evidence JSON')
    p.add_argument('--input',required=True,type=Path)
    p.add_argument('--budgets',required=True,type=Path)
    p.add_argument('--output',required=True,type=Path)
    a=p.parse_args(argv)
    if a.output.exists():p.error('output exists; never overwrite evidence')
    if a.output.resolve() in (a.input.resolve(),a.budgets.resolve()):p.error('output collides with source')
    with a.input.open(encoding='utf-8-sig') as f: bundle=json.load(f)
    result=shadow(bundle,load_budget(a.budgets))
    a.output.parent.mkdir(parents=True,exist_ok=True)
    with a.output.open('x',encoding='utf-8') as f:json.dump(result,f,indent=2,sort_keys=True)
    print('RBAAC_SHADOW_EVALUATION=PASS')
    print('ACTION='+result['recommendation'])
    print('AUTHORIZED_LIVE=False')
    print('OUTPUT='+str(a.output))
    return 0

if __name__=='__main__':raise SystemExit(main())
