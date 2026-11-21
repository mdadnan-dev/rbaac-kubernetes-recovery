import unittest
from rbaac_v1 import *

class TestRBAAC(unittest.TestCase):
    def setUp(self):
        self.good=dict(stage='T1_T2',stage_elapsed_seconds=16,p95_ms=200,window_complete=True,
                       completed_requests=100,client_errors=0,current_replicas=2,desired_replicas=2,
                       ready_endpoints=2,cpu_utilization=.35,memory_utilization=.30,
                       supporting_checks={'hpa_delayed':True,'high_cpu':True})
        self.estimate={'A1':ActionEstimate(benefit=.8,incremental_cpu=.1,
                                              incremental_memory=.05,source='VERIFIED_SYNTHETIC_TEST_FIXTURE')}
    def obs(self,**kw):return Telemetry(**(self.good|kw))
    def test_budget_robust(self):self.assertEqual(calibrated_budget([5,6,7,100],Policy(min_budget_seconds=.5,mad_margin=2)),8.5)
    def test_credit(self):self.assertAlmostEqual(recovery_credit(.4,.2),.5)
    def test_negative_credit(self):self.assertAlmostEqual(recovery_credit(.4,.6),-.5)
    def test_pair_benefit(self):self.assertAlmostEqual(paired_benefit([1,2],[.5,1]),.5)
    def test_eligible_offline_not_live(self):
        d=decide(self.obs(),6,self.estimate)
        self.assertEqual(d.action,'A1');self.assertEqual(d.target_min_replicas,3)
        self.assertFalse(d.authorized_live)
    def test_no_evidence(self):self.assertEqual(decide(self.obs(supporting_checks=None),6,self.estimate).action,'A0')
    def test_missing_budget(self):self.assertEqual(decide(self.obs(),None,self.estimate).reason,'stage_budget_missing')
    def test_incomplete(self):self.assertEqual(decide(self.obs(window_complete=False),6,self.estimate).action,'A0')
    def test_no_violating_slo(self):self.assertEqual(decide(self.obs(p95_ms=80),6,self.estimate).action,'A0')
    def test_no_action_when_at_capacity(self):self.assertEqual(decide(self.obs(current_replicas=5,desired_replicas=5,ready_endpoints=5),6,self.estimate).action,'A0')
    def test_no_action_when_hpa_already_requested_more(self):self.assertEqual(decide(self.obs(current_replicas=2,desired_replicas=4,ready_endpoints=2),6,self.estimate).action,'A0')
    def test_unqualified_stage(self):
        d=decide(self.obs(stage='T7_T8',queue_depth=300),6,{'A5':self.estimate['A1']})
        self.assertEqual(d.action,'A0')
    def test_no_pilot(self):self.assertEqual(decide(self.obs(),6,{}).reason,'matched_pilot_benefit_missing')
    def test_unvalidated_pilot(self):
        x={'A1':ActionEstimate(.8,.1,.1)}
        self.assertEqual(decide(self.obs(),6,x).reason,'pilot_estimate_unvalidated')
    def test_no_memory(self):self.assertEqual(decide(self.obs(memory_utilization=None),6,self.estimate).action,'A0')
    def test_resource_guard(self):self.assertEqual(decide(self.obs(cpu_utilization=.8),6,self.estimate).reason,'resource_ceiling_guard')
    def test_cooldown(self):self.assertEqual(decide(self.obs(last_action_elapsed_seconds=10),6,self.estimate).reason,'stabilization_cooldown_active')
    def test_tight_utility(self):
        est={'A1':ActionEstimate(0,.2,.2,source='VERIFIED_TEST_FIXTURE')}
        self.assertEqual(decide(self.obs(),6,est).reason,'action_utility_below_threshold')
    def test_censoring_utility_not_implemented(self):self.assertFalse(decide(self.obs(),6,self.estimate).authorized_live)
    def test_invalid_calibration(self):
        with self.assertRaises(ValueError):calibrated_budget([],Policy())
    def test_invalid_pair(self):
        with self.assertRaises(ValueError):paired_benefit([1],[.5,.4])

if __name__=='__main__':unittest.main()
