import json,tempfile,unittest
from pathlib import Path
from datetime import datetime,timezone,timedelta
from rbaac_v1.reconcile_episode import reconcile

class ReconcileTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
    def tearDown(self):self.tmp.cleanup()
    def build(self,high=None,low=None,post=None, gap=2, corrupt=None):
        start=datetime(2026,11,17,10,0,tzinfo=timezone.utc)
        arrays=(('high-challenge',high if high is not None else [False]*12,375),
                ('low-recovery',low if low is not None else [True]*20,75),
                ('post-observation',post if post is not None else [True]*2,75))
        for p,goods,expected in arrays:
            dest=self.root/'phases'/p/'observation';dest.mkdir(parents=True)
            rows=[{'window_index':i,'expected':expected,'recorded':expected,'completed':expected,
                   'fully_recorded':True,'p95_ms':80 if g else 2000,'final_slo_good':g} for i,g in enumerate(goods)]
            if corrupt==p:rows[0]['completed']-=1
            summary={'status':'COMPLETE_FINAL_COVERAGE','actual_phase_start_utc':start.isoformat(),
                     'expected_windows':len(goods),'request_records_first_seen':expected*len(goods),
                     'expected_records':expected*len(goods),'collector_errors':[]}
            (dest/'summary.json').write_text(json.dumps(summary))
            (dest/'final-reconciliation.json').write_text(json.dumps(rows))
            start+=timedelta(seconds=15*len(goods)+gap)
    def test_full_recovery(self):
        self.build();r=reconcile(self.root)
        self.assertTrue(r['breach_confirmed_final']);self.assertTrue(r['recovery_confirmed_final'])
        self.assertEqual(len(r['final_windows']),34)
        self.assertFalse(r['live_actions_authorized'])
    def test_no_breach_no_recovery(self):
        self.build(high=[True]*12);r=reconcile(self.root)
        self.assertFalse(r['breach_confirmed_final']);self.assertFalse(r['recovery_confirmed_final'])
    def test_reject_incomplete(self):
        self.build(corrupt='low-recovery')
        with self.assertRaisesRegex(ValueError,'incomplete window'):reconcile(self.root)
    def test_gap_breaks_consecutive_eight(self):
        self.build(low=[False]*13+[True]*7,post=[True,False])
        self.assertFalse(reconcile(self.root)['recovery_confirmed_final'])
    def test_recovery_in_low_only(self):
        self.build(low=[False]*12+[True]*8,post=[False,False])
        self.assertTrue(reconcile(self.root)['recovery_confirmed_final'])

if __name__=='__main__':unittest.main()
