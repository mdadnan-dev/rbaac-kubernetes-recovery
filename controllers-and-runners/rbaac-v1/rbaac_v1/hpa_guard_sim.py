"""Fail-closed HPA floor state-machine simulation. NEVER contacts Kubernetes.

A shadow recommendation is NEVER live authorization. This simulation uses only
caller-supplied JSON snapshots to exercise safety decisions and restoration logic.
"""
from __future__ import annotations
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any

SCHEMA = 'RBAAC-V1-HPA-GUARD-SIM-R01'
CONTEXT = 'net470-v3'
NAMESPACE = 'net470-v3'
NAME = 'processing-hpa'

class GuardError(ValueError):
    pass

def _int(value: Any, field: str) -> int:
    if type(value) is not int:
        raise GuardError(f'{field}: integer required')
    return value

def _time(s: str) -> datetime:
    try:
        d = datetime.fromisoformat(s.replace('Z','+00:00'))
    except (ValueError, AttributeError) as e:
        raise GuardError('invalid timestamp') from e
    if d.tzinfo is None:
        raise GuardError('timestamp must be timezone aware')
    return d.astimezone(timezone.utc)

def _get(obj: dict, *keys):
    v=obj
    for k in keys:
        if not isinstance(v,dict) or k not in v:
            raise GuardError('missing field: '+'.'.join(keys))
        v=v[k]
    return v

def validate_snapshot(snapshot: dict, *, context: str=CONTEXT, namespace: str=NAMESPACE) -> dict:
    if context != CONTEXT or namespace != NAMESPACE:
        raise GuardError('context/namespace refused')
    meta=_get(snapshot,'metadata')
    spec=_get(snapshot,'spec')
    status=_get(snapshot,'status')
    if meta.get('name') != NAME or meta.get('namespace') != NAMESPACE:
        raise GuardError('HPA identity mismatch')
    uid=meta.get('uid');rv=meta.get('resourceVersion')
    if not isinstance(uid,str) or not uid or not isinstance(rv,str) or not rv.isdigit():
        raise GuardError('HPA uid/resourceVersion missing or invalid')
    lo=_int(_get(spec,'minReplicas'),'minReplicas')
    hi=_int(_get(spec,'maxReplicas'),'maxReplicas')
    current=_int(_get(status,'currentReplicas'),'currentReplicas')
    desired=_int(_get(status,'desiredReplicas'),'desiredReplicas')
    if not (1<=lo<=current<=hi<=5 and 1<=desired<=hi):
        raise GuardError('HPA replica constraints not satisfied')
    refs=_get(spec,'scaleTargetRef')
    if refs.get('kind')!='Deployment' or refs.get('name')!='processing':
        raise GuardError('HPA target mismatch')
    metrics=_get(spec,'metrics')
    cpu=[m for m in metrics if m.get('type')=='Resource' and m.get('resource',{}).get('name')=='cpu']
    if len(cpu)!=1 or cpu[0]['resource'].get('target',{}).get('averageUtilization')!=55:
        raise GuardError('CPU target differs from verified 55% baseline')
    return {'uid':uid,'resource_version':rv,'min_replicas':lo,'max_replicas':hi,
            'current_replicas':current,'desired_replicas':desired,
            'name':NAME,'namespace':NAMESPACE,'context':CONTEXT}

def simulate(snapshot:dict,decision:dict,*,observed_resource_version:str|None=None,
             last_action_at_utc:str|None=None,now_utc:str|None=None,
             cooldown_seconds:int=120,inject_failure:str|None=None) -> dict:
    """Pure function: no subprocess, kube API, or file changes. Simulated changes are local variables."""
    baseline=validate_snapshot(snapshot)
    if decision.get('schema')!='RBAAC-V1-SHADOW-DECISION-R01' or decision.get('mode')!='SHADOW_ONLY':
        raise GuardError('invalid decision schema/mode')
    if decision.get('authorized_live') is not False or decision.get('kubernetes_mutations') != 0:
        raise GuardError('untrusted decision: claimed live authorization or mutations')
    if decision.get('recommendation') not in ('A0','A1'):
        raise GuardError('unsupported recommendation')
    if observed_resource_version is not None and str(observed_resource_version)!=baseline['resource_version']:
        raise GuardError('stale HPA resourceVersion: abort and re-read')
    if type(cooldown_seconds) is not int or cooldown_seconds<0:
        raise GuardError('invalid cooldown')
    if inject_failure not in (None,'after_apply','during_restore'):
        raise GuardError('invalid failure injection')
    log=[]
    def record(step, **details): log.append({'step':step,**details})
    record('PREFLIGHT_ACCEPTED',hpa_uid=baseline['uid'],resource_version=baseline['resource_version'])
    action=decision['recommendation']; current_min=baseline['min_replicas'];target=None
    outcome='A0_NO_ACTION'
    if action=='A0':
        record('A0_DECISION_NO_MUTATION',reasons=decision.get('blocking_or_context_reasons',[]))
    else:
        if decision.get('stage')!='T1_T2' or decision.get('stage_quality')!='OBSERVED_CONTIGUOUS_BOUNDARIES' or decision.get('qualified_breach') is not True:
            raise GuardError('A1 requires qualified stage and complete-window breach')
        target=_int(decision.get('target_min_replicas'),'target_min_replicas')
        if not (current_min<target<=baseline['max_replicas'] and target<=current_min+1):
            raise GuardError('A1 target must be bounded one-replica increase')
        if not isinstance(now_utc,str):
            raise GuardError('A1 simulation needs explicit now_utc')
        now=_time(now_utc)
        if last_action_at_utc is not None:
            since=(now-_time(last_action_at_utc)).total_seconds()
            if since<cooldown_seconds: raise GuardError('cooldown not satisfied')
        record('ACTION_PROPOSED_SIMULATION_ONLY',from_min=current_min,to_min=target)
        # Never call kubectl, patch APIs, or filesystem from this function.
        simulated_min=target
        record('SIMULATED_APPLY',min_replicas=simulated_min)
        try:
            if inject_failure=='after_apply': raise RuntimeError('injected verification failure')
            if simulated_min !=target: raise RuntimeError('simulated readback mismatch')
            record('SIMULATED_READBACK_VERIFIED',min_replicas=simulated_min)
            outcome='SIMULATED_A1_AND_RESTORE'
        except RuntimeError as exc:
            outcome='SIMULATED_ACTION_FAILURE_RESTORE_ATTEMPT'
            record('SIMULATED_APPLY_VERIFICATION_FAILED',reason=str(exc))
        finally:
            simulated_min=current_min
            record('SIMULATED_RESTORE_ATTEMPT',baseline_min=current_min)
            if inject_failure=='during_restore':
                record('SIMULATED_RESTORE_FAILED_NEEDS_OPERATOR')
                outcome='SIMULATED_RESTORE_FAILURE'
            else:
                record('SIMULATED_BASELINE_RESTORED',min_replicas=simulated_min)
    return {'schema':SCHEMA,'mode':'SIMULATION_ONLY','outcome':outcome,
            'input_recommendation':action,'target_min_replicas_simulated':target,
            'baseline':baseline,'events':log,
            'actual_cluster_changes':0,'live_action_authorized':False,
            'live_executor_implemented':False,
            'limitations':['State-machine simulation only; does not prove Kubernetes RBAC, API conflicts, restoration or efficacy',
                           'A shadow A1 recommendation is not permission to modify Kubernetes']}

def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--snapshot',required=True,type=Path)
    p.add_argument('--decision',required=True,type=Path)
    p.add_argument('--output',required=True,type=Path)
    p.add_argument('--expected-rv')
    p.add_argument('--now-utc',help='required to simulate A1')
    p.add_argument('--last-action-at-utc')
    p.add_argument('--simulate',action='store_true',required=True)
    a=p.parse_args(argv)
    if a.output.exists():p.error('output exists; refusing overwrite')
    if a.output.resolve() in (a.snapshot.resolve(),a.decision.resolve()):p.error('output collides with source')
    with a.snapshot.open(encoding='utf-8-sig') as f:snapshot=json.load(f)
    with a.decision.open(encoding='utf-8-sig') as f:decision=json.load(f)
    result=simulate(snapshot,decision,observed_resource_version=a.expected_rv,
                    now_utc=a.now_utc,last_action_at_utc=a.last_action_at_utc)
    a.output.parent.mkdir(parents=True,exist_ok=True)
    with a.output.open('x',encoding='utf-8') as f: json.dump(result,f,indent=2,sort_keys=True)
    print('RBAAC_HPA_GUARD_SIM=PASS')
    print('OUTCOME='+result['outcome'])
    print('ACTUAL_CLUSTER_CHANGES=0')
    print('LIVE_EXECUTOR_IMPLEMENTED=False')
    print('OUTPUT='+str(a.output))
    return 0

if __name__=='__main__':raise SystemExit(main())
