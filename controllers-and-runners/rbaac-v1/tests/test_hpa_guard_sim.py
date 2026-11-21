import unittest
from rbaac_v1.hpa_guard_sim import simulate,validate_snapshot,GuardError

def snapshot():
 return {'metadata':{'name':'processing-hpa','namespace':'net470-v3','uid':'uid-real-shape','resourceVersion':'1158515'},
         'spec':{'minReplicas':1,'maxReplicas':5,'scaleTargetRef':{'kind':'Deployment','name':'processing'},
                 'metrics':[{'type':'Resource','resource':{'name':'cpu','target':{'averageUtilization':55}}}]},
         'status':{'currentReplicas':1,'desiredReplicas':1}}
def a0():return {'schema':'RBAAC-V1-SHADOW-DECISION-R01','mode':'SHADOW_ONLY','authorized_live':False,'kubernetes_mutations':0,'recommendation':'A0','blocking_or_context_reasons':['NO_QUALIFIED_STAGE']}
def a1():return a0()|{'recommendation':'A1','qualified_breach':True,'stage':'T1_T2','stage_quality':'OBSERVED_CONTIGUOUS_BOUNDARIES','target_min_replicas':2}
class GuardTests(unittest.TestCase):
 def test_a0_no_change(self):
  r=simulate(snapshot(),a0());self.assertEqual(r['outcome'],'A0_NO_ACTION');self.assertEqual(r['actual_cluster_changes'],0)
 def test_a1_simulated_restore(self):
  r=simulate(snapshot(),a1(),now_utc='2026-11-17T12:00:00Z');self.assertEqual(r['outcome'],'SIMULATED_A1_AND_RESTORE');self.assertIn('SIMULATED_BASELINE_RESTORED',[e['step'] for e in r['events']]);self.assertFalse(r['live_action_authorized'])
 def test_stage_missing(self):
  with self.assertRaises(GuardError):simulate(snapshot(),a1()|{'stage':None},now_utc='2026-11-17T12:00:00Z')
 def test_stale_version(self):
  with self.assertRaises(GuardError):simulate(snapshot(),a0(),observed_resource_version='1158514')
 def test_invalid_cpu_target(self):
  s=snapshot();s['spec']['metrics'][0]['resource']['target']['averageUtilization']=60
  with self.assertRaises(GuardError):validate_snapshot(s)
 def test_wrong_uid_namespace(self):
  s=snapshot();s['metadata']['namespace']='default'
  with self.assertRaises(GuardError):simulate(s,a0())
 def test_no_more_than_one_increment(self):
  with self.assertRaises(GuardError):simulate(snapshot(),a1()|{'target_min_replicas':4},now_utc='2026-11-17T12:00:00Z')
 def test_cooldown(self):
  with self.assertRaises(GuardError):simulate(snapshot(),a1(),now_utc='2026-11-17T12:00:00Z',last_action_at_utc='2026-11-17T11:59:30Z')
 def test_failure_restores(self):
  r=simulate(snapshot(),a1(),now_utc='2026-11-17T12:00:00Z',inject_failure='after_apply');self.assertEqual(r['outcome'],'SIMULATED_ACTION_FAILURE_RESTORE_ATTEMPT');self.assertEqual(r['events'][-1]['step'],'SIMULATED_BASELINE_RESTORED')
 def test_restore_failure_not_silenced(self):
  r=simulate(snapshot(),a1(),now_utc='2026-11-17T12:00:00Z',inject_failure='during_restore');self.assertEqual(r['outcome'],'SIMULATED_RESTORE_FAILURE')
 def test_reject_claimed_live_authorization(self):
  with self.assertRaises(GuardError):simulate(snapshot(),a0()|{'authorized_live':True})
 def test_reject_current_outside_bounds(self):
  s=snapshot();s['status']['currentReplicas']=6
  with self.assertRaises(GuardError):simulate(s,a0())
if __name__=='__main__':unittest.main()
