#!/usr/bin/env python3
"""Read-only salvage of final phase metrics from completed RBAAC workload CSVs.
Does not repair or relabel online monitoring, and does not infer controller effectiveness.
"""
import argparse,csv,hashlib,json,math
from pathlib import Path
from datetime import datetime,timezone,timedelta

PHASES=[('high-challenge',25,180,2),('low-recovery',5,300,3),('post-observation',5,30,4)]
THETA=123.472

def t(s):
    d=datetime.fromisoformat(s.replace('Z','+00:00'))
    if d.tzinfo is None: raise ValueError(f'naive timestamp: {s}')
    return d.astimezone(timezone.utc)
def ts(d):return d.isoformat().replace('+00:00','Z')
def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def read_jsonl(p):
    with p.open(encoding='utf-8-sig') as fh:
        return [json.loads(x) for x in fh if x.strip()]
def p95(v):
    x=sorted(v)
    return x[math.ceil(.95*len(x))-1] if x else None

def recover(root):
    root=root.resolve()
    phase_reports=[]; windows=[]; prior_end=None;good_streak=0;bad_streak=0
    breach_time=None;recovery_time=None; warnings=[]
    for name,rate,duration,seq in PHASES:
        base=root/'phases'/name
        csvpath=base/'workload'/f'{name}.csv'
        if not csvpath.is_file(): raise ValueError(f'Missing original workload CSV: {csvpath}')
        phase_files=list((base/'telemetry'/'canonical').glob('*/workload_phase.jsonl'))
        if len(phase_files)!=1: raise ValueError(f'{name}: expected exactly one phase metadata file; got {len(phase_files)}')
        phases=read_jsonl(phase_files[0])
        actual=[x for x in phases if x.get('phase_id')==name]
        if len(actual)!=1:raise ValueError(f'{name}: invalid phase metadata count')
        meta=actual[0]
        run_id=meta['run_id'];start=t(meta['actual_start_utc']);end=start+timedelta(seconds=duration)
        if int(meta['target_requests'])!=rate*duration:raise ValueError(f'{name}: wrong target request count')
        if prior_end is not None:
            gap=(start-prior_end).total_seconds()
            if gap<0:raise ValueError('Phases overlap; cannot join')
            if gap>0.001:good_streak=0;bad_streak=0
        else:gap=None
        prior_end=end
        with csvpath.open(newline='',encoding='utf-8-sig') as fh:
            rows=list(csv.DictReader(fh))
        expected=rate*duration
        if len(rows)!=expected:raise ValueError(f'{name}: CSV has {len(rows)}, expected {expected}')
        if len({r.get('request_id') for r in rows})!=len(rows):raise ValueError(f'{name}: duplicate request_id')
        buckets=[[] for _ in range(duration//15)]
        for r in rows:
            if r.get('run_id')!=run_id:raise ValueError(f'{name}: foreign run ID')
            if r.get('outcome')!='completed':raise ValueError(f'{name}: non-completed request')
            if not r.get('scheduled_time_utc') or not r.get('client_elapsed_ms'):raise ValueError(f'{name}: incomplete request')
            when=t(r['scheduled_time_utc'])
            delta=(when-start).total_seconds()
            if not (0<=delta<duration):raise ValueError(f'{name}: request outside phase bounds: {delta}')
            j=min(int(delta//15),len(buckets)-1)
            buckets[j].append(float(r['client_elapsed_ms']))
        for i,bucket in enumerate(buckets):
            if len(bucket)!=rate*15:raise ValueError(f'{name}: window {i} recorded {len(bucket)}, expected {rate*15}')
            q=p95(bucket);compliant=q<=THETA
            if compliant:good_streak+=1;bad_streak=0
            else:bad_streak+=1;good_streak=0
            wend=start+timedelta(seconds=(i+1)*15)
            if name=='high-challenge' and breach_time is None and bad_streak>=2: breach_time=ts(wend)
            if name!='high-challenge' and breach_time is not None and recovery_time is None and good_streak>=8:recovery_time=ts(wend)
            windows.append({'phase':name,'index':i,'window_end_utc':ts(wend),'scheduled':rate*15,'recorded':len(bucket), 'p95_ms':round(q,6),'slo_good_final':compliant})
        obs=base/'observation'/'summary.json'
        obsdata=json.loads(obs.read_text(encoding='utf-8')) if obs.exists() else {}
        phase_reports.append({'phase':name,'run_id':run_id,'actual_start_utc':ts(start),'target_rate_rps':rate,
          'duration_seconds':duration,'gap_since_previous_seconds':gap,'final_csv_records':len(rows),
          'workload_csv_sha256':digest(csvpath),'phase_metadata_sha256':digest(phase_files[0]),
          'original_online_monitor_status':obsdata.get('status','MISSING'),
          'original_online_first_seen':obsdata.get('request_records_first_seen'),
          'original_online_expected':obsdata.get('expected_records')})
        if obsdata.get('status')!='COMPLETE_FINAL_COVERAGE':warnings.append(f'{name}: original monitor did not achieve full online stream coverage')
    return {'schema':'RBAAC-V1-RECOVERED-FINAL-CSV-EVIDENCE-R01',
       'qualification':'RETROSPECTIVE_FINAL_ONLY; ONLINE_MONITOR_FAILURE_PRESERVED',
       'source_root':str(root),'slo_threshold_p95_ms':THETA,'phases':phase_reports,'final_windows':windows,
       'final_breach_confirmed':breach_time is not None,'final_breach_at_utc':breach_time,
       'final_recovery_confirmed':recovery_time is not None,'final_recovery_at_utc':recovery_time,
       'source_warnings':warnings,
       'limitations':['Do not claim this is successful online monitor validation',
          'Rebuilt from final client CSVs; cannot reconstruct first monitor-receipt times',
          'Completed requests and high SLO latency do not establish stage attribution',
          'No RBAAC T0-T8 online diagnosis, corrective action, or performance superiority demonstrated',
          'Any positive gap between phases resets consecutive-window streaks']}

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--root',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True)
    a=p.parse_args();result=recover(a.root)
    a.output.parent.mkdir(parents=True,exist_ok=True)
    with a.output.open('x',encoding='utf-8') as f:json.dump(result,f,indent=2)
    print(json.dumps({'output':str(a.output),'phases':[{k:v for k,v in x.items() if k in ('phase','final_csv_records','original_online_monitor_status','original_online_first_seen','gap_since_previous_seconds')} for x in result['phases']], 'final_breach_confirmed':result['final_breach_confirmed'],'final_recovery_confirmed':result['final_recovery_confirmed'],'source_warnings':result['source_warnings']},indent=2))
if __name__=='__main__':main()
