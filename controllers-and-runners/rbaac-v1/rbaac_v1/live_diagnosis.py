"""RBAAC read-only live diagnosis bridge. No Kubernetes mutations.

Combines *as-of* online SLO-window records with fresh HPA/EndpointSlice data and
an optional independently audited canonical event-arrival log. A raw Kubernetes
HPA timestamp or pod readiness condition is NEVER promoted to T0..T8.

A live recommendation is ALWAYS non-authorizing. An A1 shadow recommendation
is not permission to modify a Kubernetes object.
"""
from __future__ import annotations
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
from typing import Any, Callable

from .online_slo import utc, stamp
from .online_safe import load_budget, validate_arrivals
from .shadow_controller import shadow
from .evidence_adapter import load_jsonl

CONTEXT = 'net470-v3'
NAMESPACE = 'net470-v3'
HPA = 'processing-hpa'
SOURCE_SCHEMA = 'RBAAC-V1-SHADOW-INPUT-R01'


def _get_live(args: list[str], runner: Callable[..., Any]) -> dict[str, Any]:
    """Retrieve exactly one supported read-only JSON resource."""
    if args not in (["get", "hpa", HPA, "-o", "json"],
                    ["get", "endpointslices", "-l", "kubernetes.io/service-name=processing", "-o", "json"]):
        raise ValueError('unsupported read operation')
    cmd = ['kubectl', '--context', CONTEXT, '-n', NAMESPACE] + args
    result = runner(cmd, capture_output=True, text=True, timeout=20, check=True)
    obj = json.loads(result.stdout)
    if not isinstance(obj, dict): raise ValueError('Kubernetes result must be object')
    return obj


def _only_windows(records: list[dict], asof: datetime, phase: str) -> list[dict]:
    selected = []
    for r in records:
        if r.get('phase_id') != phase: continue
        received = utc(r['observed_at_utc'])
        start = utc(r['window_start_utc'])
        end = utc(r['window_end_utc'])
        if (end-start).total_seconds() != 15: raise ValueError('window duration not 15s')
        if received < end: raise ValueError('online window receipt before end')
        if received > asof: continue
        complete = r.get('complete_asof')
        if type(complete) is not bool: raise ValueError('complete_asof must be boolean')
        expected, completed = int(r['expected']), int(r['completed_seen'])
        if expected <= 0 or not 0 <= completed <= expected: raise ValueError('invalid SLO counts')
        selected.append({'phase': phase, 'window_start_utc': stamp(start),
                         'window_end_utc': stamp(end), 'observed_at_utc': stamp(received),
                         'expected': expected, 'completed_seen': completed,
                         'complete_asof': complete, 'p95_ms': r.get('p95_ms')})
    selected.sort(key=lambda r: r['window_end_utc'])
    if len({r['window_end_utc'] for r in selected}) != len(selected):
        raise ValueError('duplicate SLO-window boundaries')
    return selected


def _valid_event_log(events: list[dict], asof: datetime) -> list[dict]:
    """Only externally supplied canonical arrival records, never poll candidates.

    This function validates structure, order and receipt-time semantics. It CANNOT
    authenticate evidence provenance or prove scientific stage mappings.
    """
    for x in events:
        if 'candidate' in x or x.get('canonical_stage_qualified') is False:
            raise ValueError('raw Kubernetes event candidate cannot be canonical boundary')
    checked = validate_arrivals(events)
    return [x for x in events if utc(x['observed_at_utc']) <= asof]


def build_bundle(*, slo_rows: list[dict], phase: str, hpa_obj: dict,
                 endpoints_obj: dict, asof_utc: str,
                 hpa_observed_at_utc: str, endpoints_observed_at_utc: str,
                 canonical_arrivals: list[dict] | None = None) -> dict:
    asof=utc(asof_utc)
    if phase not in ('high-challenge','low-recovery','post-observation'):
        raise ValueError('invalid phase')
    hpa_seen=utc(hpa_observed_at_utc); ep_seen=utc(endpoints_observed_at_utc)
    if hpa_seen > asof or ep_seen > asof: raise ValueError('future snapshot cannot be used')
    meta=hpa_obj.get('metadata') or {}; spec=hpa_obj.get('spec') or {}; status=hpa_obj.get('status') or {}
    if meta.get('name')!=HPA or meta.get('namespace')!=NAMESPACE:
        raise ValueError('HPA identity mismatch')
    ref=spec.get('scaleTargetRef') or {}
    if ref.get('name')!='processing' or ref.get('kind')!='Deployment':
        raise ValueError('HPA target mismatch')
    lo,hi=spec.get('minReplicas'),spec.get('maxReplicas')
    if type(lo) is not int or type(hi) is not int or not 1<=lo<=hi<=5:
        raise ValueError('HPA bounds unsupported')
    hpa={'observed_at_utc':stamp(hpa_seen), 'resource_version':meta.get('resourceVersion'),
         'uid':meta.get('uid'), 'min_replicas':lo,'max_replicas':hi}
    for src,dst in [('currentReplicas','current_replicas'),('desiredReplicas','desired_replicas')]:
        v=status.get(src)
        if type(v) is int and 0 <= v <= hi: hpa[dst]=v
    cpu=[]
    for m in status.get('currentMetrics') or []:
        if m.get('type')=='Resource' and (m.get('resource') or {}).get('name')=='cpu':
            v=((m.get('resource') or {}).get('current') or {}).get('averageUtilization')
            if type(v) is int and 0<=v<=1000:cpu.append(v)
    # fraction, not percentage. No usable metric remains unknown.
    if len(cpu)==1: hpa['cpu_utilization']=cpu[0]/100.0
    # kubectl top gives ABSOLUTE MiB, not memory utilization against a container request.
    # Never convert absolute bytes to a fictitious utilization percentage.
    hpa['memory_utilization']=None
    items=endpoints_obj.get('items') or []
    if not isinstance(items,list):raise ValueError('invalid EndpointSlice items')
    ready=set()
    for item in items:
        labels=(item.get('metadata') or {}).get('labels') or {}
        if labels.get('kubernetes.io/service-name')!='processing':
            raise ValueError('unexpected EndpointSlice service')
        for endpoint in item.get('endpoints') or []:
            if (endpoint.get('conditions') or {}).get('ready') is True:
                uid=((endpoint.get('targetRef') or {}).get('uid'))
                # endpoint identity required for dedup; avoid inflated ready counts
                if uid:ready.add(('uid',uid))
                else:
                    for address in endpoint.get('addresses') or []:
                        ready.add(('address',address))
    hpa['ready_endpoints']=len(ready)
    events=_valid_event_log(canonical_arrivals or [],asof)
    return {'schema':SOURCE_SCHEMA,'asof_utc':stamp(asof),'phase':phase,
            'slo_windows':_only_windows(slo_rows,asof,phase),
            'stage_events':events,'hpa':hpa,'supporting_checks':{},
            'source_audit':{'mode':'READ_ONLY_LIVE_HPA_AND_ENDPOINT_SNAPSHOT',
              'hpa_observed_at_utc':stamp(hpa_seen),'endpoints_observed_at_utc':stamp(ep_seen),
              'canonical_boundary_records_supplied':len(canonical_arrivals or []),
              'canonical_boundary_records_asof':len(events),
              'warning':'Canonical event source must be independently audited; presence of timestamps cannot prove event semantics.',
              'memory_utilization':'UNAVAILABLE_NO_REQUEST_DENOMINATOR',
              'matched_pilot_estimate':'UNAVAILABLE',
              'kubernetes_mutations':0,'live_action_authorized':False}}


def run(*, slo_path:Path, budget_path:Path, output_dir:Path, phase:str,
        canonical_path:Path|None=None, runner:Callable[..., Any]=subprocess.run,
        clock:Callable[[],datetime]=lambda:datetime.now(timezone.utc)) -> dict:
    if output_dir.exists():raise FileExistsError('output directory already exists')
    if canonical_path and not canonical_path.is_file():raise FileNotFoundError(canonical_path)
    if not slo_path.is_file() or not budget_path.is_file():raise FileNotFoundError('SLO/calibration not found')
    # Capture both resource read-completion timestamps independently.
    hpa=_get_live(['get','hpa',HPA,'-o','json'],runner)
    hpa_time=clock()
    endpoints=_get_live(['get','endpointslices','-l','kubernetes.io/service-name=processing','-o','json'],runner)
    ep_time=clock()
    observed=clock()
    if any(x.tzinfo is None for x in (hpa_time,ep_time,observed)):raise ValueError('naive clock')
    slo=load_jsonl(slo_path)
    arrivals=load_jsonl(canonical_path) if canonical_path else []
    bundle=build_bundle(slo_rows=slo,phase=phase,hpa_obj=hpa,endpoints_obj=endpoints,
                        asof_utc=stamp(observed),hpa_observed_at_utc=stamp(hpa_time),
                        endpoints_observed_at_utc=stamp(ep_time),canonical_arrivals=arrivals)
    decision=shadow(bundle,load_budget(budget_path))
    # Do not output any live 'authorization' even on a future shadow A1.
    if decision['authorized_live'] is not False or decision['kubernetes_mutations']!=0:
        raise RuntimeError('shadow-only invariant violated')
    output_dir.mkdir(parents=True,exist_ok=False)
    for name,data in [('live-evidence-input.json',bundle),('live-shadow-decision.json',decision)]:
        with (output_dir/name).open('x',encoding='utf-8') as f:json.dump(data,f,indent=2,sort_keys=True)
    return {'status':'READ_ONLY_SHADOW_DECISION_RECORDED','action':decision['recommendation'],
            'stage':decision['stage'],'stage_quality':decision['stage_quality'],
            'asof_utc':bundle['asof_utc'],'slo_windows_asof':len(bundle['slo_windows']),
            'live_action_authorized':False,'kubernetes_mutations':0,'output_dir':str(output_dir)}


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--slo-jsonl',type=Path,required=True)
    p.add_argument('--budgets',type=Path,required=True)
    p.add_argument('--output-dir',type=Path,required=True)
    p.add_argument('--phase',default='high-challenge',choices=['high-challenge','low-recovery','post-observation'])
    p.add_argument('--canonical-arrivals-jsonl',type=Path,
        help='OPTIONAL independently audited canonical T0..T8 receipt records; never pass HPA/pod candidates')
    a=p.parse_args(argv)
    result=run(slo_path=a.slo_jsonl,budget_path=a.budgets,output_dir=a.output_dir,
               phase=a.phase,canonical_path=a.canonical_arrivals_jsonl)
    print(json.dumps(result,indent=2))
    return 0
if __name__=='__main__':raise SystemExit(main())
