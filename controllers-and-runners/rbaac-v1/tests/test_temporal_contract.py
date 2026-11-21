import unittest
from rbaac_v1.episode_loop import algorithm2_readiness

class TemporalActionabilityCorrectionTests(unittest.TestCase):
    def setUp(self):
        self.bundle={'asof_utc':'2026-11-17T12:00:00Z',
                     'hpa':{'current_replicas':1,'desired_replicas':1,
                            'ready_endpoints':1,'min_replicas':1,'max_replicas':5,
                            'cpu_utilization':0.25,'memory_utilization':0.30},
                     'supporting_checks':{'metric':True},
                     'matched_pilot_estimate':{'verified':True,'source':'pilot'}}
        self.decision={'qualified_breach':True,'qualifying_complete_violation_streak':2,
                       'recommendation':'A1','target_min_replicas':2}
        self.tick={'asof_utc':'2026-11-17T12:00:00Z',
                   'slo_evidence_fresh':True,'stage_quality':'OBSERVED_CONTIGUOUS_BOUNDARIES',
                   'online_stage':'T1_T2',
                   'algorithm1_diagnosis':{'provisional_threshold_met':True,
                       'temporal_actionability':1,'qualified_live_diagnosis':True}}
    def test_completed_t2_never_actionable(self):
        self.bundle['stage_events']=[{'event':'T2','availability_proven':True,
                                      'observed_at_utc':'2026-11-17T11:59:59Z'}]
        x=algorithm2_readiness(self.bundle,self.decision,self.tick)
        self.assertIn('T1_T2_COMPLETED_A1_CANNOT_REDUCE_PAST_DELAY',x['blockers'])
        self.assertFalse(x['diagnostic_prerequisites_met'])
        self.assertFalse(x['eligible_for_live_action'])
    def test_missing_t2_is_not_evidence_of_actionable_stage(self):
        x=algorithm2_readiness(self.bundle,self.decision,self.tick)
        self.assertIn('T2_NOT_INDEPENDENTLY_EXCLUDED_AT_DECISION_TIME',x['blockers'])
    def test_future_t2_not_seen_as_of(self):
        self.bundle['stage_events']=[{'event':'T2','availability_proven':True,
                                    'observed_at_utc':'2026-11-17T12:00:01Z'}]
        x=algorithm2_readiness(self.bundle,self.decision,self.tick)
        self.assertNotIn('T1_T2_COMPLETED_A1_CANNOT_REDUCE_PAST_DELAY',x['blockers'])
        self.assertIn('T2_NOT_INDEPENDENTLY_EXCLUDED_AT_DECISION_TIME',x['blockers'])
    def test_hpa_already_scaling_incompatible_with_executor(self):
        self.bundle['hpa']['desired_replicas']=2
        x=algorithm2_readiness(self.bundle,self.decision,self.tick)
        self.assertIn('A1_EXECUTOR_1_TO_2_BASELINE_NOT_MET',x['blockers'])
    def test_no_k8s_writes(self):
        x=algorithm2_readiness(self.bundle,self.decision,self.tick)
        self.assertFalse(x['eligible_for_live_action'])
        self.assertEqual(x['kubernetes_mutations'],0)
if __name__=='__main__': unittest.main()
