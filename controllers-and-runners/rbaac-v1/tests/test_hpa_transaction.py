import copy, json, unittest
from datetime import datetime,timezone,timedelta
from rbaac_v1.hpa_transaction import transaction,patch_min,TransactionError
from unittest.mock import patch

class FakeKubectl:
 def __init__(self):
  self.obj={'metadata':{'name':'processing-hpa','namespace':'net470-v3','uid':'u123','resourceVersion':'101'},'spec':{'minReplicas':1,'maxReplicas':5,'scaleTargetRef':{'name':'processing','kind':'Deployment'},'metrics':[{'type':'Resource','resource':{'name':'cpu','target':{'averageUtilization':55}}}]},'status':{'currentReplicas':1,'desiredReplicas':1}}
  self.commands=[]
 def __call__(self,cmd,**kw):
  self.commands.append(cmd)
  if 'get' in cmd:
   return type('R',(),{'stdout':json.dumps(self.obj)})()
  if 'patch' in cmd:
   ops=json.loads(cmd[cmd.index('-p')+1]); checks=[x for x in ops if x['op']=='test']
   for x in checks:
    keys=x['path'].strip('/').split('/'); v=self.obj
    for k in keys:v=v[k]
    if v!=x['value']:raise RuntimeError('conflict')
   self.obj['spec']['minReplicas']=ops[-1]['value']
   self.obj['metadata']['resourceVersion']=str(int(self.obj['metadata']['resourceVersion'])+1)
   return type('R',(),{'stdout':'{}'})()
  raise AssertionError('unsupported kubectl')

A0={'schema':'RBAAC-V1-SHADOW-DECISION-R01','mode':'SHADOW_ONLY','recommendation':'A0','authorized_live':False,'kubernetes_mutations':0}

class HpaTransactionTests(unittest.TestCase):
 def test_a0_produces_no_mutations(self):
  f=FakeKubectl();r=transaction(bundle={},decision=A0,calibration={},runner=f)
  self.assertEqual(r['status'],'A0_NO_ACTION');self.assertFalse(any('patch' in c for c in f.commands))
 def test_a0_even_if_apply_true(self):
  f=FakeKubectl();r=transaction(bundle={},decision=A0,calibration={},runner=f,live=True)
  self.assertEqual(r['status'],'A0_NO_ACTION');self.assertEqual(f.obj['spec']['minReplicas'],1)
 def test_a1_rejects_missing_stage(self):
  f=FakeKubectl();a=A0|{'recommendation':'A1','stage':'T1_T2','target_min_replicas':2}
  with self.assertRaises(TransactionError):transaction(bundle={},decision=a,calibration={},runner=f)
  self.assertFalse(any('patch' in c for c in f.commands))
 def test_a1_rejects_claimed_authorization(self):
  f=FakeKubectl();a=A0|{'recommendation':'A1','authorized_live':True}
  with self.assertRaises(TransactionError):transaction(bundle={},decision=a,calibration={},runner=f)
 def test_invalid_hold(self):
  with self.assertRaises(TransactionError):transaction(bundle={},decision=A0,calibration={},hold_seconds=31)
 def test_atomic_patch_tests_uid_rv_and_floor(self):
  f=FakeKubectl();patch_min(baseline=copy.deepcopy(f.obj),new_min=2,runner=f)
  self.assertEqual(f.obj['spec']['minReplicas'],2)
  patches=json.loads(f.commands[-1][-1]); paths=[x['path'] for x in patches if x['op']=='test']
  self.assertIn('/metadata/uid',paths);self.assertIn('/metadata/resourceVersion',paths);self.assertIn('/spec/minReplicas',paths)
 def test_atomic_patch_fails_on_stale_rv(self):
  f=FakeKubectl();old=copy.deepcopy(f.obj);f.obj['metadata']['resourceVersion']='102'
  with self.assertRaises(RuntimeError):patch_min(baseline=old,new_min=2,runner=f)
  self.assertEqual(f.obj['spec']['minReplicas'],1)
 def test_mock_live_a1_restores_minimum(self):
  # Transaction mechanics ONLY: mocked permit is not real action authorization.
  f=FakeKubectl();a=A0|{'recommendation':'A1','target_min_replicas':2}
  b={'hpa':{'uid':'u123','resource_version':'101'}}
  phrase='APPLY A1 net470-v3/processing-hpa u123 1->2'
  with patch('rbaac_v1.hpa_transaction.strict_permit',return_value={'target':2}):
   r=transaction(bundle=b,decision=a,calibration={},runner=f,live=True,
                 operator_confirm=phrase,hold_seconds=0)
  self.assertEqual(r['status'],'RESTORED')
  self.assertTrue(r['restored'])
  self.assertEqual(f.obj['spec']['minReplicas'],1)
  self.assertEqual(sum('patch' in c for c in f.commands),2)
 def test_mock_a1_rejects_operator_phrase(self):
  f=FakeKubectl();a=A0|{'recommendation':'A1','target_min_replicas':2}
  b={'hpa':{'uid':'u123','resource_version':'101'}}
  with patch('rbaac_v1.hpa_transaction.strict_permit',return_value={'target':2}):
   with self.assertRaises(TransactionError):
    transaction(bundle=b,decision=a,calibration={},runner=f,live=True,operator_confirm='invalid')
  self.assertFalse(any('patch' in c for c in f.commands))
 def test_recompute_rejects_fake_a1(self):
  f=FakeKubectl();a=A0|{'recommendation':'A1','target_min_replicas':2}
  with self.assertRaises((TransactionError,KeyError,ValueError)):
   transaction(bundle={'schema':'RBAAC-V1-SHADOW-INPUT-R01','asof_utc':'2026-11-17T12:00:00Z','phase':'high-challenge','slo_windows':[],'stage_events':[],'hpa':{},'supporting_checks':{}},decision=a,calibration={},runner=f)
  self.assertEqual(f.obj['spec']['minReplicas'],1)

if __name__=='__main__':unittest.main()
