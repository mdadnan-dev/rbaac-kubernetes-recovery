import unittest
from rbaac_v1.evidence_adapter import make_bundle

S='2026-11-17T11:02:32Z'
def window(index,observed='2026-11-17T11:03:20Z',complete=False):
    from datetime import datetime,timezone,timedelta
    start=datetime.fromisoformat(S.replace('Z','+00:00'))+timedelta(seconds=15*index)
    fmt=lambda v:v.isoformat().replace('+00:00','Z')
    return dict(phase_id='high-challenge',window_start_utc=fmt(start),
                window_end_utc=fmt(start+timedelta(seconds=15)),
                observed_at_utc=observed,complete_asof=complete,
                completed_seen=200 if not complete else 375, expected=375,p95_ms=4000)
class Tests(unittest.TestCase):
    def test_preserves_incomplete_status(self):
        b=make_bundle(slo_rows=[window(0)],k8s_rows=[],asof_utc='2026-11-17T11:03:22Z')
        self.assertFalse(b['slo_windows'][0]['complete_asof'])
        self.assertEqual(b['slo_windows'][0]['completed_seen'],200)
    def test_future_window_not_visible(self):
        b=make_bundle(slo_rows=[window(0)],k8s_rows=[],asof_utc='2026-11-17T11:03:00Z')
        self.assertEqual(len(b['slo_windows']),0)
    def test_no_candidate_promotion(self):
        b=make_bundle(slo_rows=[],k8s_rows=[{'observed_at_utc':'2026-11-17T11:03:00Z',
            'candidates':[{'candidate':'HPA_LAST_SCALE_TIME','observed_at_utc':'2026-11-17T11:03:00Z',
                'occurred_at_utc':'2026-11-17T11:02:00Z','canonical_stage_qualified':False}]}],
            asof_utc='2026-11-17T11:03:01Z')
        self.assertEqual(b['stage_events'],[])
        self.assertEqual(b['hpa'],{})
    def test_cannot_promote_claimed_canonical_candidate(self):
        with self.assertRaises(ValueError):make_bundle(slo_rows=[],k8s_rows=[{'observed_at_utc':'2026-11-17T11:03:00Z',
            'candidates':[{'candidate':'POD_READY','canonical_stage_qualified':True}]}],asof_utc='2026-11-17T11:03:01Z')
    def test_duplicate_windows_rejected(self):
        with self.assertRaises(ValueError):make_bundle(slo_rows=[window(0),window(0)],k8s_rows=[],asof_utc='2026-11-17T11:03:22Z')
if __name__=='__main__':unittest.main()
