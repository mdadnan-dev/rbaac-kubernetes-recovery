import unittest
from datetime import datetime,timezone,timedelta
from rbaac_v1.shadow_controller import shadow

def iso(i):return (datetime(2026,11,17,10,0,tzinfo=timezone.utc)+timedelta(seconds=i)).isoformat().replace('+00:00','Z')
B={'schema':'RBAAC-V1-SHADOW-INPUT-R01','asof_utc':iso(60),'phase':'high-challenge',
   'stage_events':[], 'hpa':{},'slo_windows':[]}
CAL={'budgets':{'T1_T2':{'budget_seconds':1.0}}}
def win(i,complete=True,p95=200):return dict(phase='high-challenge',window_start_utc=iso(i*15),window_end_utc=iso((i+1)*15),observed_at_utc=iso((i+1)*15+2),expected=375,completed_seen=375 if complete else 100,complete_asof=complete,p95_ms=p95)
class Tests(unittest.TestCase):
 def test_absent_stage_fail_closed(self):
  b=B|{'slo_windows':[win(0),win(1)]}
  r=shadow(b,CAL);self.assertEqual(r['recommendation'],'A0');self.assertTrue(r['qualified_breach']);self.assertFalse(r['authorized_live'])
 def test_incomplete_windows_do_not_qualify_breach(self):
  b=B|{'slo_windows':[win(0,False),win(1,False)]}
  self.assertFalse(shadow(b,CAL)['qualified_breach'])
 def test_future_window_not_counted(self):
  b=B|{'asof_utc':iso(20),'slo_windows':[win(0),win(1)]}
  self.assertEqual(shadow(b,CAL)['slo_windows_available'],1)
 def test_noncontiguous_windows_reset_streak(self):
  b=B|{'slo_windows':[win(0),win(2)]}
  self.assertFalse(shadow(b,CAL)['qualified_breach'])
 def test_future_event_rejected(self):
  b=B|{'stage_events':[{'event':'T0','occurred_at_utc':iso(5),'observed_at_utc':iso(9),'evidence_source':'k8s-watcher','availability_proven':True}], 'slo_windows':[win(0),win(1)]}
  self.assertEqual(shadow(b,CAL)['stage'],'T0_T1')
 def test_no_timestamp_backfill(self):
  b=B|{'stage_events':[{'event':'T0','occurred_at_utc':iso(5),'observed_at_utc':iso(80),'evidence_source':'k8s-watcher','availability_proven':True}]}
  self.assertIsNone(shadow(b,CAL)['stage'])
 def test_hpa_no_memory_fail_closed(self):
  b=B|{'slo_windows':[win(0),win(1)],'hpa':{'current_replicas':1,'desired_replicas':1,'ready_endpoints':1,'observed_at_utc':iso(55)}}
  self.assertEqual(shadow(b,CAL)['recommendation'],'A0')
 def test_qualified_shadow_a1_never_live(self):
  b=B|{'slo_windows':[win(0),win(1)],'stage_events':[
      {'event':'T0','occurred_at_utc':iso(0),'observed_at_utc':iso(0),'evidence_source':'independent-source','availability_proven':True},
      {'event':'T1','occurred_at_utc':iso(8),'observed_at_utc':iso(9),'evidence_source':'independent-source','availability_proven':True}],
      'hpa':{'current_replicas':1,'desired_replicas':1,'ready_endpoints':1,'observed_at_utc':iso(50),
             'cpu_utilization':0.1,'memory_utilization':0.1},
      'matched_pilot_estimate':{'verified':True,'source':'TEST_FIXTURE_ONLY','benefit':0.8,'incremental_cpu':0.1,'incremental_memory':0.1},
      'supporting_checks':{'hpa_can_act':True,'pod_ready':True}}
  r=shadow(b,CAL)
  self.assertEqual(r['recommendation'],'A1')
  self.assertEqual(r['target_min_replicas'],2)
  self.assertFalse(r['authorized_live'])
  self.assertEqual(r['kubernetes_mutations'],0)
 def test_no_overwrite_no_action_guarantee(self):
  r=shadow(B,CAL);self.assertEqual(r['kubernetes_mutations'],0);self.assertFalse(r['authorized_live'])
if __name__=='__main__':unittest.main()
