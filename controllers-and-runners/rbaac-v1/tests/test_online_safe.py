import unittest
from datetime import datetime,timedelta,timezone
from rbaac_v1.online_safe import asof_observed_stage, validate_arrivals, build
from rbaac_v1.historical_replay import STAGES

T=datetime(2026,11,8,13,0,tzinfo=timezone.utc)
def ts(sec):return (T+timedelta(seconds=sec)).isoformat().replace('+00:00','Z')
def ev(num,occur,receipt,quality='DIRECT'):
    return dict(event=f'T{num}',occurred_at_utc=ts(occur),observed_at_utc=ts(receipt),evidence_source='CANONICAL_COLLECTOR',availability_proven=True,measurement_quality=quality)
def window(i,p95=500,phase='high-challenge'):
    return dict(window_start_utc=ts(i*15),window_end_utc=ts((i+1)*15),complete='True',completed='300',errors='0',p95_ms=str(p95),slo_good=str(p95<=123.472),phase_id=phase)
def cal():return {'schema':'NET470-PART2-STAGE-BUDGETS-V1','source_treatment':'C2','budgets':{s:{'budget_seconds':1.0,'n':10} for s in STAGES}}
class SafeTest(unittest.TestCase):
    def test_occurrence_without_arrival_rejected(self):
        with self.assertRaisesRegex(ValueError,'availability not proven'):
            validate_arrivals([{**ev(0,0,0),'availability_proven':False}])
    def test_arrival_before_occurrence_rejected(self):
        with self.assertRaisesRegex(ValueError,'arrives before occurrence'):validate_arrivals([ev(0,20,10)])
    def test_future_arrival_not_visible(self):
        r=asof_observed_stage(validate_arrivals([ev(0,0,35)]),T+timedelta(seconds=20))
        self.assertIsNone(r['stage'])
    def test_missing_intermediate_stage_prevents_jump(self):
        r=asof_observed_stage(validate_arrivals([ev(0,0,1),ev(2,2,3)]),T+timedelta(seconds=20))
        self.assertEqual(r['stage'],'T0_T1')
    def test_with_contiguous_events_stage_correct(self):
        r=asof_observed_stage(validate_arrivals([ev(0,0,1),ev(1,2,5)]),T+timedelta(seconds=25))
        self.assertEqual(r['stage'],'T1_T2')
        self.assertEqual(r['elapsed_seconds'],23)
    def test_uncertain_t1_blocks_later_stage(self):
        r=asof_observed_stage(validate_arrivals([ev(0,0,1),ev(1,2,5,'INTERVAL_CENSORED')]),T+timedelta(seconds=25))
        self.assertIsNone(r['stage'])
    def test_duplicate_event_rejected(self):
        with self.assertRaisesRegex(ValueError,'duplicate event'):validate_arrivals([ev(0,0,1),ev(0,0,2)])
    def test_breach_two_window_and_no_actions(self):
        log,summary=build([window(0),window(1)],[ev(0,0,1)],cal())
        self.assertFalse(log[0]['breach_confirmed']);self.assertTrue(log[1]['breach_confirmed'])
        self.assertTrue(all(x['action']=='A0' and not x['authorized_live'] for x in log))
        self.assertEqual(summary['actions_authorized'],0)
    def test_recovery_eight_windows(self):
        windows=[window(0),window(1)]+[window(i,80,'low-recovery') for i in range(2,10)]
        log,summary=build(windows,[ev(0,0,1)],cal())
        self.assertTrue(summary['recovery_confirmed']);self.assertFalse(log[-2]['recovery_confirmed'])
    def test_invalid_window_duration_rejected(self):
        w=window(0);w['window_end_utc']=ts(16)
        with self.assertRaisesRegex(ValueError,'duration'):build([w],[ev(0,0,1)],cal())
    def test_unknown_evidence_rejected(self):
        with self.assertRaisesRegex(ValueError,'unqualified evidence source'):
            validate_arrivals([{**ev(0,0,1),'evidence_source':'INFERRED'}])
if __name__=='__main__':unittest.main()
