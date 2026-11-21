import unittest
from rbaac_v1.stage_diagnosis import score_stage

CAL={'budgets': {'T1_T2': {'budget_seconds': 1.0}, 'T7_T8': {'budget_seconds': 5.0}}}
STATE={'stage':'T1_T2','quality':'OBSERVED_CONTIGUOUS_BOUNDARIES','elapsed_seconds':3.0}
HPA={'current_replicas':1,'desired_replicas':1,'ready_endpoints':1,'min_replicas':1,'max_replicas':5}

class Algorithm1StageTests(unittest.TestCase):
    def run_score(self, state=STATE, checks=None, hpa=HPA):
        return score_stage(stage_state=state,calibration=CAL,supporting_checks=checks,hpa=hpa)
    def test_qualifying_score_still_never_live_authorized(self):
        x=self.run_score(checks={'metric_age':True,'hpa_response_delayed':True})
        self.assertAlmostEqual(x['normalized_excess'],2)
        self.assertEqual(x['evidence_fraction'],1)
        self.assertEqual(x['temporal_actionability'],1)
        self.assertEqual(x['diagnosis_score'],2)
        self.assertTrue(x['provisional_threshold_met'])
        self.assertFalse(x['qualified_live_diagnosis'])
        self.assertFalse(x['authorized_live'])
    def test_missing_stage(self):
        x=self.run_score(state={'stage':None,'quality':'T0_ARRIVAL_NOT_PROVEN'})
        self.assertIsNone(x['stage']);self.assertFalse(x['provisional_threshold_met'])
    def test_uncertain_boundary_rejected(self):
        x=self.run_score(state={**STATE,'quality':'UNQUALIFIED_BOUNDARY_UNCERTAINTY'},checks={'x':True})
        self.assertEqual(x['diagnosis_score'],0)
    def test_missing_checks_is_a0(self):
        self.assertEqual(self.run_score()['reason'],'INDEPENDENT_STAGE_CHECKS_MISSING')
    def test_partial_support_fraction(self):
        x=self.run_score(checks={'a':True,'b':False,'c':None})
        self.assertAlmostEqual(x['evidence_fraction'],1/3)
    def test_no_excess(self):
        x=self.run_score(state={**STATE,'elapsed_seconds':.5},checks={'a':True})
        self.assertEqual(x['normalized_excess'],0)
        self.assertFalse(x['provisional_threshold_met'])
    def test_hpa_already_wants_more(self):
        x=self.run_score(checks={'a':True},hpa={**HPA,'desired_replicas':2})
        self.assertEqual(x['temporal_actionability'],0)
    def test_unimplemented_a5_stage_no_action(self):
        x=self.run_score(state={'stage':'T7_T8','quality':'OBSERVED_CONTIGUOUS_BOUNDARIES','elapsed_seconds':100},checks={'a':True})
        self.assertEqual(x['diagnosis_score'],0)
        self.assertEqual(x['reason'],'STAGE_ACTION_UNIMPLEMENTED')
    def test_unknown_hpa_is_not_actionable(self):
        x=self.run_score(checks={'a':True},hpa={})
        self.assertEqual(x['temporal_actionability'],0)
    def test_invalid_boolean_data_rejected(self):
        with self.assertRaises(ValueError):self.run_score(checks={'check':'true'})
    def test_invalid_eta_rejected(self):
        with self.assertRaises(ValueError):score_stage(stage_state=STATE,calibration=CAL,supporting_checks={'a':True},hpa=HPA,eta=float('nan'))
if __name__=='__main__':unittest.main()
