import unittest
from datetime import datetime, timezone, timedelta
from rbaac_v1.historical_replay import asof_stage,replay,POLICY

BASE=datetime(2026,11,8,13,17,14,tzinfo=timezone.utc)

def ts(n): return (BASE+timedelta(seconds=n)).isoformat().replace('+00:00','Z')

def fixture_events():
    return {f'T{i}':ts(n) for i,n in enumerate([0,52,52,52,52,53,59,60,220])}|{'TB':ts(75),'TR':ts(325), 'T1_classification':'INTERVAL_CENSORED_UPPER_BOUND_BY_NATIVE_HPA_ACTION'}

def budget():
    return {'schema':'NET470-PART2-STAGE-BUDGETS-V1','source_treatment':'C2', 'budgets':{f'T{i}_T{i+1}':{'budget_seconds': 1.0 if i!=7 else 110.0,'n':9} for i in range(8)}}

def window(index,phase,p95):
    start=15*index;end=start+15
    return {'phase_id':phase,'window_index_in_phase':str(index),'window_start_utc':ts(start),'window_end_utc':ts(end), 'scheduled':'375','expected':'375','completed':'375','errors':'0','p95_ms':str(p95),'complete':'True','slo_good':'True' if p95<=POLICY['slo_p95_ms'] else 'False'}

class HistoricalReplayTest(unittest.TestCase):
    def test_future_T8_not_visible_early(self):
        o=asof_stage(fixture_events(),BASE+timedelta(seconds=170))
        self.assertEqual(o['stage'],'T7_T8')
        self.assertEqual(o['stage_elapsed_seconds'],110)
    def test_before_T0(self):
        self.assertIsNone(asof_stage(fixture_events(),BASE-timedelta(seconds=1))['stage'])
    def test_after_T8_no_stage(self):
        self.assertIsNone(asof_stage(fixture_events(),BASE+timedelta(seconds=230))['stage'])
    def test_first_bad_no_breach_second_bad_breach(self):
        rows=[window(0,'high-challenge',90),window(1,'high-challenge',400),window(2,'high-challenge',450)]
        out,summary=replay(rows,fixture_events(),budget())
        self.assertFalse(out[1]['breach_confirmed_asof'])
        self.assertTrue(out[2]['breach_confirmed_asof'])
        self.assertEqual(summary['windows'],3)
    def test_no_live_actions_and_no_future_leak(self):
        rows=[window(i,'high-challenge',500) for i in range(14)]
        out,_=replay(rows,fixture_events(),budget())
        self.assertTrue(all(not x['authorized_live'] and x['controller_action']=='A0' for x in out))
        self.assertEqual(out[6]['active_stage_asof_event_time'],'T7_T8')
    def test_incomplete_conflict_rejected(self):
        row=window(0,'high-challenge',80)
        row['complete']='False'
        with self.assertRaisesRegex(ValueError,'conflicts'):
            replay([row],fixture_events(),budget())
    def test_window_duration_rejected(self):
        row=window(0,'high-challenge',80)
        row['window_end_utc']=ts(16)
        with self.assertRaisesRegex(ValueError,'duration'):
            replay([row],fixture_events(),budget())
    def test_t1_uncertainty_remains_explicit(self):
        e=fixture_events()
        x=asof_stage(e,BASE+timedelta(seconds=51))
        self.assertIn('T1_BOUNDARY_INTERVAL_CENSORED',x['measurement_notes'])
    def test_recovery_requires_eight_low_recovery_windows(self):
        rows=[window(0,'high-challenge',500),window(1,'high-challenge',500)]
        rows += [window(2+i,'low-recovery',80) for i in range(8)]
        out,summary=replay(rows,fixture_events(),budget())
        self.assertTrue(summary['recovery_confirmed_replay'])
        self.assertFalse(out[-2]['recovery_confirmed_asof'])
        self.assertTrue(out[-1]['recovery_confirmed_asof'])
if __name__=='__main__':unittest.main()
