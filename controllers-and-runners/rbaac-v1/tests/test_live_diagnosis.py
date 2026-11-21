import unittest
import json
import tempfile
from datetime import datetime,timezone,timedelta
from pathlib import Path
from types import SimpleNamespace
from rbaac_v1.live_diagnosis import build_bundle, run

def iso(s):
    return (datetime(2026,11,17,12,0,tzinfo=timezone.utc)+timedelta(seconds=s)).isoformat().replace('+00:00','Z')

def hpa():
    return {'metadata':{'name':'processing-hpa','namespace':'net470-v3','uid':'abc','resourceVersion':'123'},
      'spec':{'minReplicas':1,'maxReplicas':5,'scaleTargetRef':{'kind':'Deployment','name':'processing'}},
      'status':{'currentReplicas':1,'desiredReplicas':1,'currentMetrics':[{'type':'Resource','resource':{'name':'cpu','current':{'averageUtilization':1}}}]}}

def eps():
    return {'items':[{'metadata':{'labels':{'kubernetes.io/service-name':'processing'}},
        'endpoints':[{'conditions':{'ready':True},'targetRef':{'uid':'p1'},'addresses':['10.0.0.1']},
                     {'conditions':{'ready':True},'targetRef':{'uid':'p1'},'addresses':['10.0.0.1']}]}]}

def window(i=0,complete=False):
    return {'phase_id':'high-challenge','window_start_utc':iso(i*15),'window_end_utc':iso((i+1)*15),
      'observed_at_utc':iso((i+1)*15+2),'expected':375,'completed_seen':375 if complete else 200,
      'complete_asof':complete,'p95_ms':4000.0}

class Tests(unittest.TestCase):
    def b(self,**kw):
        args=dict(slo_rows=[window()], phase='high-challenge',hpa_obj=hpa(),endpoints_obj=eps(),
            asof_utc=iso(40),hpa_observed_at_utc=iso(38),endpoints_observed_at_utc=iso(39))
        args.update(kw)
        return build_bundle(**args)
    def test_no_fabricated_stage_or_memory(self):
        b=self.b();self.assertEqual(b['stage_events'],[])
        self.assertEqual(b['hpa']['ready_endpoints'],1)
        self.assertEqual(b['hpa']['cpu_utilization'],.01)
        self.assertIsNone(b['hpa']['memory_utilization'])
    def test_future_slo_excluded(self):
        self.assertEqual(self.b(slo_rows=[window(),window(1)],asof_utc=iso(20),hpa_observed_at_utc=iso(18),endpoints_observed_at_utc=iso(19))['slo_windows'].__len__(),1)
    def test_future_hpa_rejected(self):
        with self.assertRaises(ValueError): self.b(asof_utc=iso(30),hpa_observed_at_utc=iso(38))
    def test_candidate_as_canonical_rejected(self):
        with self.assertRaises(ValueError): self.b(canonical_arrivals=[{'candidate':'HPA_LAST_SCALE_TIME','event':'T1'}])
    def test_true_canonical_events_if_supplied_retained(self):
        event={'event':'T0','occurred_at_utc':iso(5),'observed_at_utc':iso(6),
             'evidence_source':'EXTERNAL_AUDITED_STREAM','availability_proven':True}
        b=self.b(canonical_arrivals=[event]);self.assertEqual(len(b['stage_events']),1)
        self.assertEqual(b['stage_events'][0]['event'],'T0')
    def test_future_canonical_not_used(self):
        event={'event':'T0','occurred_at_utc':iso(5),'observed_at_utc':iso(41),
             'evidence_source':'EXTERNAL_AUDITED_STREAM','availability_proven':True}
        self.assertEqual(self.b(canonical_arrivals=[event])['stage_events'],[])
    def test_mismatched_hpa_refused(self):
        bad=hpa();bad['metadata']['name']='fake'
        with self.assertRaises(ValueError):self.b(hpa_obj=bad)
    def test_bad_endpoint_label_refused(self):
        bad=eps();bad['items'][0]['metadata']['labels']={}
        with self.assertRaises(ValueError):self.b(endpoints_obj=bad)
    def test_no_kubernetes_writes_and_output_immutable(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);slo=root/'slo.jsonl';slo.write_text(json.dumps(window())+'\n')
            budget=root/'budget.json';budget.write_text('{}')
            cmds=[]
            def fake_runner(args, **kw):
                cmds.append(args)
                obj=hpa() if 'hpa' in args else eps()
                return SimpleNamespace(stdout=json.dumps(obj))
            # Shadow budget intentionally invalid: must refuse before writing anything.
            with self.assertRaises(ValueError):
                run(slo_path=slo,budget_path=budget,output_dir=root/'out',phase='high-challenge',
                    runner=fake_runner,clock=lambda:datetime(2026,11,17,12,1,tzinfo=timezone.utc))
            self.assertFalse((root/'out').exists())
            self.assertEqual(len(cmds),2)
            self.assertTrue(all(a[5]=='get' for a in cmds))
if __name__=='__main__':unittest.main()
