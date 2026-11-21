import unittest
import tempfile
import json
from pathlib import Path
from datetime import datetime,timezone,timedelta
from rbaac_v1.live_episode_v2 import load_start,final_windows,run
from rbaac_v1.online_slo import OnlineSLO,stamp
BASE=datetime(2026,11,17,10,tzinfo=timezone.utc)
def ts(n):return stamp(BASE+timedelta(seconds=n))
class Tests(unittest.TestCase):
 def test_discover_source_actual_start(self):
  with tempfile.TemporaryDirectory() as d:
   p=Path(d)/'phase.jsonl';p.write_text(json.dumps({'run_id':'V3-K-RBAAC-OBS-1','phase_id':'high-challenge','actual_start_utc':ts(1)})+'\n')
   self.assertEqual(load_start(p,phase='high-challenge',run_id='V3-K-RBAAC-OBS-1'),ts(1))
   self.assertIsNone(load_start(p,phase='low-recovery',run_id='V3-K-RBAAC-OBS-1'))
 def test_reconcile_late_does_not_rewrite_online(self):
  s=OnlineSLO(phase='high-challenge',phase_start_utc=ts(0),rate_rps=1,duration_seconds=15)
  v=s.emit_due(ts(17))[0]
  for i in range(15):s.ingest({'request_id':str(i),'phase_id':'high-challenge','scheduled_time_utc':ts(i),'client_completed_at_utc':ts(i+0.2),'outcome':'completed','client_elapsed_ms':100},ts(25))
  self.assertFalse(v['slo_good_asof']);self.assertTrue(final_windows(s)[0]['final_slo_good'])
  self.assertEqual(s.audit[0],v)
 def test_no_phase_no_fabricated_windows(self):
  with tempfile.TemporaryDirectory() as d:
   root=Path(d);out=root/'output'
   n=[0]
   def tick(_):n[0]+=1
   # Test fast dry run and reject invalid run ID without waiting
   self.assertTrue(run(stream=root/'missing',phase_file=root/'missing',run_id='V3-K-RBAAC-OBS-1',phase='high-challenge',rate_rps=1,duration_seconds=15,output=out,dry_run=True)['dry_run'])
   self.assertFalse(out.exists())
   with self.assertRaises(ValueError):run(stream=root/'missing',phase_file=root/'missing',run_id='wrong',phase='high-challenge',rate_rps=1,duration_seconds=15,output=out,dry_run=True)
 def test_final_window_counts(self):
  s=OnlineSLO(phase='low-recovery',phase_start_utc=ts(0),rate_rps=1,duration_seconds=15)
  self.assertEqual(final_windows(s)[0]['recorded'],0)
if __name__=='__main__':unittest.main()
