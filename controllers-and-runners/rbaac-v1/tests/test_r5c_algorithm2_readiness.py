import unittest
from rbaac_v1.episode_loop import algorithm2_readiness

class Algorithm2ReadinessTests(unittest.TestCase):
    def setUp(self):
        self.bundle={'hpa':{'current_replicas':1,'desired_replicas':1,'ready_endpoints':1,
                             'min_replicas':1,'max_replicas':5,'cpu_utilization':25,
                             'memory_utilization':30},
                     'supporting_checks':{'hpa_cpu_seen':True,'replica_desired_stable':True},
                     'matched_pilot_estimate':{'verified':True,'source':'matched-pilot-001'}}
        self.decision={'qualified_breach':True,'qualifying_complete_violation_streak':2,
                       'recommendation':'A1','target_min_replicas':2}
        self.tick={'asof_utc':'2026-11-17T12:00:00Z','slo_evidence_fresh':True,
                   'stage_quality':'OBSERVED_CONTIGUOUS_BOUNDARIES','online_stage':'T1_T2',
                   'algorithm1_diagnosis':{'provisional_threshold_met':True,
                                           'temporal_actionability':1,
                                           'qualified_live_diagnosis':False}}
    def gate(self): return algorithm2_readiness(self.bundle,self.decision,self.tick)
    def test_provisional_score_still_blocks_action(self):
        v=self.gate()
        self.assertIn('ALGORITHM1_INDEPENDENT_PROVENANCE_NOT_ATTESTED',v['blockers'])
        self.assertFalse(v['eligible_for_live_action'])
    def test_stale_slo_rejected(self):
        self.tick['slo_evidence_fresh']=False
        self.assertIn('FRESH_SLO_WINDOW_NOT_PROVEN',self.gate()['blockers'])
    def test_two_window_rule_rejected(self):
        self.decision['qualifying_complete_violation_streak']=1
        self.assertIn('TWO_COMPLETE_VIOLATING_WINDOWS_NOT_PROVEN',self.gate()['blockers'])
    def test_stage_not_qualified(self):
        self.tick['stage_quality']='T0_ARRIVAL_NOT_PROVEN'
        self.assertIn('ACTIVE_T1_T2_BOUNDARIES_NOT_QUALIFIED',self.gate()['blockers'])
    def test_memory_required(self):
        self.bundle['hpa']['memory_utilization']=None
        self.assertIn('CPU_MEMORY_RESOURCE_COST_INCOMPLETE',self.gate()['blockers'])
    def test_matched_benefit_required(self):
        self.bundle['matched_pilot_estimate']=None
        self.assertIn('MATCHED_ACTION_BENEFIT_NOT_VERIFIED',self.gate()['blockers'])
    def test_no_shadow_a1(self):
        self.decision['recommendation']='A0'
        self.assertIn('NO_GUARDED_A1_SHADOW_RECOMMENDATION',self.gate()['blockers'])
    def test_no_live_authorization_even_with_all_checklist_fields(self):
        self.tick['algorithm1_diagnosis']['qualified_live_diagnosis']=True
        v=self.gate()
        self.assertFalse(v['diagnostic_prerequisites_met'])
        self.assertIn('T2_NOT_INDEPENDENTLY_EXCLUDED_AT_DECISION_TIME', v['blockers'])
        self.assertFalse(v['eligible_for_live_action'])
        self.assertEqual(v['kubernetes_mutations'],0)
    def test_reject_wrongly_authorizing_candidate(self):
        self.tick['live_stage_candidate_context']={'eligible_for_live_action':True}
        self.assertIn('CANDIDATE_SOURCE_WRONGLY_MARKED_AUTHORIZING', self.gate()['blockers'])

if __name__=='__main__':unittest.main()

class R5COutputIntegrationTest(unittest.TestCase):
    def test_tick_record_contains_readiness(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from rbaac_v1.episode_loop import run_loop
        import json
        with TemporaryDirectory() as d:
            root=Path(d)
            (root/'slo.jsonl').write_text('{}\n')
            cal={'schema':'NET470-PART2-STAGE-BUDGETS-V1',
                 'source_treatment':'C2',
                 'budgets':{f'T{i}_T{i+1}':{'budget_seconds':10} for i in range(8)}}
            (root/'budgets.json').write_text(json.dumps(cal))
            def fake_diagnosis(**kw):
                out=kw['output_dir'];out.mkdir()
                bundle={'schema':'RBAAC-V1-SHADOW-INPUT-R01','asof_utc':'2026-11-17T12:00:01Z',
                        'phase':'high-challenge','slo_windows':[], 'stage_events':[]}
                decision={'schema':'RBAAC-V1-SHADOW-DECISION-R01','asof_utc':'2026-11-17T12:00:01Z',
                          'authorized_live':False,'kubernetes_mutations':0,
                          'recommendation':'A0','qualified_breach':False,
                          'qualifying_complete_violation_streak':0,
                          'blocking_or_context_reasons':[]}
                (out/'live-evidence-input.json').write_text(json.dumps(bundle))
                (out/'live-shadow-decision.json').write_text(json.dumps(decision))
            run_loop(slo_path=root/'slo.jsonl',budget_path=root/'budgets.json',
                     output_dir=root/'out',phase='high-challenge',max_ticks=1,
                     interval_seconds=0,max_window_age_seconds=45,diagnosis_fn=fake_diagnosis)
            record=json.loads((root/'out'/'tick-0001'/'episode-diagnosis.json').read_text())
            self.assertEqual(record['algorithm2_readiness']['schema'],'RBAAC-V1-R5C-ALGORITHM2-READINESS-R01')
            self.assertFalse(record['algorithm2_readiness']['eligible_for_live_action'])
