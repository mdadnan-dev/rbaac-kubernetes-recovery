import unittest
from datetime import datetime,timezone,timedelta
from rbaac_v1.online_slo import OnlineSLO,stamp
BASE=datetime(2026,11,17,10,0,tzinfo=timezone.utc)
def ts(n):return stamp(BASE+timedelta(seconds=n))
def record(i,phase='high-challenge',outcome='completed',lat=100):
    return {'phase_id':phase,'request_id':f'r{i}','scheduled_time_utc':ts(i),
            'client_completed_at_utc':ts(i+0.2),'outcome':outcome,'client_elapsed_ms':lat}
class OnlineTests(unittest.TestCase):
    def test_good_window_and_receipt(self):
        s=OnlineSLO(phase='high-challenge',phase_start_utc=ts(0),rate_rps=1,duration_seconds=15)
        for i in range(15):self.assertTrue(s.ingest(record(i),ts(i+1)))
        self.assertFalse(s.emit_due(ts(15)))
        w=s.emit_due(ts(17))[0]
        self.assertTrue(w['slo_good_asof']);self.assertFalse(w['authorized_live'])
        self.assertEqual(w['completed_seen'],15)
    def test_missing_window_is_bad(self):
        s=OnlineSLO(phase='high-challenge',phase_start_utc=ts(0),rate_rps=1,duration_seconds=30)
        self.assertFalse(s.emit_due(ts(16)))
        a=s.emit_due(ts(18))[0];b=s.emit_due(ts(33))[0]
        self.assertFalse(a['slo_good_asof']);self.assertTrue(b['breach_confirmed_in_phase'])
    def test_late_arrival_does_not_revise_emitted(self):
        s=OnlineSLO(phase='high-challenge',phase_start_utc=ts(0),rate_rps=1,duration_seconds=15)
        first=s.emit_due(ts(20))[0]
        self.assertFalse(first['slo_good_asof'])
        s.ingest(record(0),ts(21))
        self.assertEqual(s.audit[0],first)
        self.assertEqual(s.emit_due(ts(24)),[])
    def test_reject_future_completion(self):
        s=OnlineSLO(phase='high-challenge',phase_start_utc=ts(0),rate_rps=1,duration_seconds=15)
        with self.assertRaises(ValueError):s.ingest(record(0),ts(0.1))
    def test_deduplicate(self):
        s=OnlineSLO(phase='high-challenge',phase_start_utc=ts(0),rate_rps=1,duration_seconds=15)
        self.assertTrue(s.ingest(record(0),ts(1)))
        self.assertFalse(s.ingest(record(0),ts(2)))
    def test_recovery_eight(self):
        s=OnlineSLO(phase='low-recovery',phase_start_utc=ts(0),rate_rps=1,duration_seconds=120)
        for i in range(120):s.ingest(record(i,phase='low-recovery'),ts(i+1))
        r=s.emit_due(ts(122))
        self.assertEqual(len(r),8);self.assertTrue(r[-1]['recovery_confirmed_in_phase'])
    def test_invalid_phase(self):
        with self.assertRaises(ValueError):OnlineSLO(phase='low-precondition',phase_start_utc=ts(0),rate_rps=1,duration_seconds=15)
