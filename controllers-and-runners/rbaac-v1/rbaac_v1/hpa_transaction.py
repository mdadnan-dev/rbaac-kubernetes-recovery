"""Supervised HPA floor transaction with optimistic concurrency and rollback.

A shadow recommendation NEVER authorizes action. Real application requires a
fresh revalidated evidence bundle, a separately stored shadow decision, a
read-back of the live HPA, and an explicit operator confirmation. This is a
limited A1 implementation, NOT the full RBAAC stage/action framework.
"""
from __future__ import annotations
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import time
from typing import Callable, Any

from .hpa_guard_sim import validate_snapshot, GuardError
from .shadow_controller import shadow
from .online_safe import load_budget
from .online_slo import utc

CTX='net470-v3'; NS='net470-v3'; NAME='processing-hpa'
SCHEMA='RBAAC-V1-HPA-TRANSACTION-R01'

class TransactionError(RuntimeError):
    pass

def now_utc(): return datetime.now(timezone.utc)

def get_hpa(runner=subprocess.run) -> dict:
    cmd=['kubectl','--context',CTX,'-n',NS,'get','hpa',NAME,'-o','json']
    r=runner(cmd, check=True, capture_output=True, text=True, timeout=20)
    doc=json.loads(r.stdout)
    inspect_hpa(doc)
    return doc

def inspect_hpa(obj:dict) -> dict:
    """Checks static HPA invariants; permits transient current<new floor after patch."""
    meta=obj.get("metadata") or {};spec=obj.get("spec") or {};status=obj.get("status") or {}
    if meta.get("name")!=NAME or meta.get("namespace")!=NS:raise TransactionError("HPA identity mismatch")
    if not isinstance(meta.get("uid"),str) or not meta["uid"]:raise TransactionError("HPA UID unavailable")
    if not isinstance(meta.get("resourceVersion"),str) or not meta["resourceVersion"].isdigit():raise TransactionError("HPA RV unavailable")
    lo,hi=spec.get("minReplicas"),spec.get("maxReplicas")
    if type(lo) is not int or type(hi) is not int or not 1<=lo<=hi<=5:raise TransactionError("invalid HPA limits")
    target=spec.get("scaleTargetRef") or {}
    if target.get("kind")!="Deployment" or target.get("name")!="processing":raise TransactionError("HPA target differs")
    cpu=[x for x in spec.get("metrics",[]) if x.get("type")=="Resource" and (x.get("resource") or {}).get("name")=="cpu"]
    if len(cpu)!=1 or (cpu[0]["resource"].get("target") or {}).get("averageUtilization")!=55:raise TransactionError("CPU target differs")
    return {"uid":meta["uid"],"resource_version":meta["resourceVersion"],"min_replicas":lo,"max_replicas":hi,"current_replicas":status.get("currentReplicas"),"desired_replicas":status.get("desiredReplicas")}

def patch_min(*, baseline:dict, new_min:int, runner=subprocess.run):
    """Atomic JSON-Patch guarded against UID/resourceVersion/spec races."""
    meta=baseline['metadata']; spec=baseline['spec']
    patch=[{'op':'test','path':'/metadata/uid','value':meta['uid']},
           {'op':'test','path':'/metadata/resourceVersion','value':meta['resourceVersion']},
           {'op':'test','path':'/spec/minReplicas','value':spec['minReplicas']},
           {'op':'test','path':'/spec/maxReplicas','value':spec['maxReplicas']},
           {'op':'replace','path':'/spec/minReplicas','value':new_min}]
    cmd=['kubectl','--context',CTX,'-n',NS,'patch','hpa',NAME,'--type=json','-p',json.dumps(patch,separators=(',',':'))]
    runner(cmd,check=True,capture_output=True,text=True,timeout=20)

def strict_permit(bundle:dict,decision:dict,calibration:dict,*,now:datetime,
                  max_age_seconds:int=20) -> dict:
    """Recompute recommendation and require freshly complete evidence.

    This checks evidence consistency, not external attestation of provenance.
    The operator must independently verify source provenance before live use.
    """
    if decision.get('schema')!='RBAAC-V1-SHADOW-DECISION-R01':raise TransactionError('decision schema invalid')
    if decision.get('authorized_live') is not False:raise TransactionError('shadow must not claim live authority')
    if decision.get('recommendation')!='A1':raise TransactionError('NO_LIVE_WRITE_FOR_A0')
    if decision.get('kubernetes_mutations')!=0:raise TransactionError('decision claims mutations')
    try:
        computed=shadow(bundle,calibration)
    except (ValueError,KeyError,TypeError) as exc:
        raise TransactionError("invalid or unqualified evidence bundle") from exc
    for key in ('asof_utc','stage','stage_quality','recommendation','target_min_replicas','qualified_breach'):
        if computed.get(key)!=decision.get(key):
            raise TransactionError('shadow recomputation mismatch: '+key)
    if computed['recommendation']!='A1' or computed['qualified_breach'] is not True:
        raise TransactionError('A1 not requalified')
    if computed['stage']!='T1_T2' or computed['stage_quality']!='OBSERVED_CONTIGUOUS_BOUNDARIES':
        raise TransactionError('stage not independently qualified')
    asof=utc(bundle['asof_utc'])
    age=(now.astimezone(timezone.utc)-asof).total_seconds()
    if not (0<=age<=max_age_seconds):raise TransactionError('observation time stale/future')
    if not bundle.get('source_audit',{}).get('canonical_provenance_verified_by_operator') is True:
        raise TransactionError('canonical provenance approval absent')
    # Strictly reject missing resource and pilot inputs, even if shadow engine happens to recommend A1.
    hpa=bundle.get('hpa',{})
    if hpa.get('cpu_utilization') is None or hpa.get('memory_utilization') is None:
        raise TransactionError('CPU/memory utilization must be measured')
    pilot=bundle.get('matched_pilot_estimate')
    if not isinstance(pilot,dict) or pilot.get('verified') is not True:
        raise TransactionError('verified matched pilot evidence required')
    if not isinstance(hpa.get('observed_at_utc'),str) or not 0<=(now-utc(hpa['observed_at_utc'])).total_seconds()<=max_age_seconds:
        raise TransactionError('stale HPA observation')
    return {'target':computed['target_min_replicas'],'recomputed':computed}

def transaction(*, bundle:dict, decision:dict, calibration:dict, runner=subprocess.run,
                clock:Callable=now_utc, sleep:Callable=time.sleep,
                live:bool=False, hold_seconds:int=5, operator_confirm:str='',
                on_event:Callable[[dict],None]|None=None)->dict:
    """Attempt HPA transaction; always attempt bounded safe restoration.

    live=False performs no kubectl mutations. All unexpected conflicts fail
    closed. In a crash/forced termination, manual restoration may be needed.
    """
    if type(hold_seconds) is not int or not 0<=hold_seconds<=30:
        raise TransactionError('hold must be integer 0..30 seconds')
    events=[]
    def record(step,**kw):
        entry={'step':step,'at_utc':clock().isoformat(),**kw}
        events.append(entry)
        if on_event:on_event(entry)
    baseline=get_hpa(runner)
    bs=validate_snapshot(baseline)
    record('HPA_READ_ONLY_PREFLIGHT',uid=bs['uid'],rv=bs['resource_version'],min=bs['min_replicas'])
    if decision.get('recommendation')!='A1':
        record('A0_NO_ACTION')
        return {'schema':SCHEMA,'status':'A0_NO_ACTION','kubernetes_mutations':0,'events':events}
    permit=strict_permit(bundle,decision,calibration,now=clock())
    target=permit['target']
    if bs['min_replicas']!=1 or bs['max_replicas']!=5 or target!=2:
        raise TransactionError('only 1->2 floor A1 supported')
    if bs['current_replicas']!=1 or bs['desired_replicas']!=1:
        raise TransactionError('baseline not at one desired/current replica')
    if bundle['hpa'].get('uid')!=bs['uid'] or str(bundle['hpa'].get('resource_version'))!=bs['resource_version']:
        raise TransactionError('stale or different HPA snapshot')
    if not live:
        record('DRY_RUN_A1_NOT_APPLIED',target=target)
        return {'schema':SCHEMA,'status':'A1_DRY_RUN','kubernetes_mutations':0,'events':events}
    expected=f'APPLY A1 {NS}/{NAME} {bs["uid"]} 1->2'
    if operator_confirm!=expected:raise TransactionError('explicit approval phrase mismatch')
    # Immediate re-read to prevent a stale preflight from authorizing a write.
    fresh=get_hpa(runner);fs=validate_snapshot(fresh)
    if fs['resource_version']!=bs['resource_version'] or fs['uid']!=bs['uid'] or fs['min_replicas']!=1:
        raise TransactionError('HPA changed before write; abort')
    mutations=0;failure=None;restored=False
    try:
        patch_min(baseline=fresh,new_min=target,runner=runner);mutations+=1
        record('A1_APPLIED',from_min=1,to_min=target)
        observed=get_hpa(runner);os=inspect_hpa(observed)
        if os['uid']!=bs['uid'] or os['min_replicas']!=target:
            raise TransactionError('A1 apply readback mismatch')
        record('A1_READBACK_VERIFIED',resource_version=os['resource_version'])
        if hold_seconds:sleep(hold_seconds)
    except BaseException as exc:
        failure=f'{type(exc).__name__}:{exc}'
        record('ACTION_ERROR',error=failure)
    finally:
        # Bounded fail-safe restoration even if readback or evaluation fails.
        # Never clobber an HPA no longer owned by our transaction.
        for attempt in range(3):
            try:
                obj=get_hpa(runner); state=inspect_hpa(obj)
                if state['uid']!=bs['uid']:
                    raise TransactionError('HPA UID changed: manual restore required')
                if state['min_replicas']==1:
                    restored=True;record('BASELINE_VERIFIED',attempt=attempt);break
                if state['min_replicas']!=target:
                    raise TransactionError('foreign HPA floor change: manual restore required')
                patch_min(baseline=obj,new_min=1,runner=runner);mutations+=1
                record('RESTORE_PATCH_SENT',attempt=attempt)
                check=inspect_hpa(get_hpa(runner))
                if check['uid']==bs['uid'] and check['min_replicas']==1:
                    restored=True;record('BASELINE_RESTORED_VERIFIED');break
            except Exception as exc:
                record('RESTORE_ATTEMPT_FAILED',attempt=attempt,error=str(exc))
                if attempt<2:sleep(1)
    status='RESTORED' if restored and failure is None else ('RESTORED_AFTER_ERROR' if restored else 'RESTORE_UNVERIFIED_MANUAL_INTERVENTION_REQUIRED')
    return {'schema':SCHEMA,'status':status,'kubernetes_mutations':mutations,
            'baseline_min_replicas':1,'target_min_replicas':target,'restored':restored,
            'action_error':failure,'events':events}

def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--bundle',type=Path,required=True)
    p.add_argument('--decision',type=Path,required=True)
    p.add_argument('--budgets',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True)
    p.add_argument('--apply',action='store_true',help='requires independently verified fresh A1 evidence and exact operator approval')
    p.add_argument('--operator-confirm',default='')
    p.add_argument('--hold-seconds',type=int,default=5)
    a=p.parse_args(argv)
    if a.output.exists():p.error('output already exists')
    for path in (a.bundle,a.decision,a.budgets):
        if not path.is_file():p.error('missing source: '+str(path))
        if path.resolve()==a.output.resolve():p.error('source/output collision')
    bundle=json.loads(a.bundle.read_text(encoding='utf-8-sig'))
    decision=json.loads(a.decision.read_text(encoding='utf-8-sig'))
    calib=load_budget(a.budgets)
    a.output.parent.mkdir(parents=True,exist_ok=True)
    # Streaming audit events to disk before and after every mutation; a kill
    # leaves this audit for operator diagnosis and manual HPA restoration.
    audit=a.output.with_suffix('.events.jsonl')
    if audit.exists():p.error('audit already exists')
    with audit.open('x',encoding='utf-8',buffering=1) as f:
        def callback(row):
            f.write(json.dumps(row,sort_keys=True)+'\n');f.flush()
        try:
            result=transaction(bundle=bundle,decision=decision,calibration=calib,
                live=a.apply,hold_seconds=a.hold_seconds,operator_confirm=a.operator_confirm,
                on_event=callback)
        except BaseException as exc:
            callback({'step':'EXECUTOR_ABORTED','error':f'{type(exc).__name__}:{exc}'})
            raise
    with a.output.open('x',encoding='utf-8') as f:json.dump(result,f,indent=2,sort_keys=True)
    print('RBAAC_HPA_TRANSACTION='+result['status'])
    print('CLUSTER_MUTATIONS='+str(result['kubernetes_mutations']))
    print('OUTPUT='+str(a.output))
    return 0 if result['status'] in ('A0_NO_ACTION','A1_DRY_RUN','RESTORED') else 2

if __name__=='__main__':raise SystemExit(main())
