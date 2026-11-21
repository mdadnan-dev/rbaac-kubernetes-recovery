import copy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from rbaac_v1.live_stage_binding import bind_live_candidates
from rbaac_v1.episode_loop import run_loop

T = '2026-11-17T13:30:42Z'

def fixture():
    return {'schema': 'RBAAC-V1-LIVE-ARRIVAL-SNAPSHOT-R01',
      'context': 'net470-v3', 'namespace': 'net470-v3',
      'live_action_authorized': False, 'kubernetes_mutations': 0,
      'snapshots': {
       'hpa': {'observed_at_utc': T, 'data': {'kind':'HorizontalPodAutoscaler','metadata': {'name':'processing-hpa','namespace':'net470-v3'}}},
       'pods': {'observed_at_utc': T, 'data': {'kind':'List','items':[{'kind':'Pod'}]}},
       'endpointslices': {'observed_at_utc': T, 'data': {'kind':'List','items':[{'kind':'EndpointSlice'}]}}},
      'candidates':[{'candidate':'POD_CREATED','source':'pod.status','source_identity':'uid1',
                     'occurred_at_utc':'2026-11-17T13:30:37Z', 'observed_at_utc': T,
                     'time_order_valid': True, 'availability_proven':True,
                     'canonical_stage_qualified':False,'authorized_live':False,
                     'quality':'K8S_POD_SNAPSHOT_NOT_CANONICAL_T_STAGE'}]}

class LiveCandidateTests(unittest.TestCase):
    def test_valid_candidates_never_authorize(self):
        a = bind_live_candidates(fixture(),asof_utc='2026-11-17T13:30:43Z')
        self.assertEqual(a['candidate_count'],1)
        self.assertFalse(a['qualified_online_stage'])
        self.assertFalse(a['eligible_for_live_action'])
    def test_reject_future_receipt(self):
        with self.assertRaises(ValueError): bind_live_candidates(fixture(),asof_utc='2026-11-17T13:30:41Z')
    def test_reject_forged_stage(self):
        x=fixture();x['candidates'][0]['canonical_stage_qualified']=True
        with self.assertRaises(ValueError): bind_live_candidates(x,asof_utc='2026-11-17T13:30:43Z')
    def test_reject_inconsistent_source_receipt(self):
        x=fixture();x['candidates'][0]['observed_at_utc']='2026-11-17T13:30:41Z'
        with self.assertRaises(ValueError): bind_live_candidates(x,asof_utc='2026-11-17T13:30:43Z')
    def test_reject_wrong_context(self):
        x=fixture();x['context']='wrong'
        with self.assertRaises(ValueError):bind_live_candidates(x,asof_utc='2026-11-17T13:30:43Z')
    def test_reject_mutation_claim(self):
        x=fixture();x['kubernetes_mutations']=1
        with self.assertRaises(ValueError):bind_live_candidates(x,asof_utc='2026-11-17T13:30:43Z')
    def test_reject_false_availability(self):
        x=fixture();x['candidates'][0]['availability_proven']=False
        with self.assertRaises(ValueError):bind_live_candidates(x,asof_utc='2026-11-17T13:30:43Z')
    def test_reject_bad_object_kind(self):
        x=fixture();x['snapshots']['pods']['data']['items'][0]['kind']='Secret'
        with self.assertRaises(ValueError):bind_live_candidates(x,asof_utc='2026-11-17T13:30:43Z')
    def test_reject_missing_snapshots(self):
        x=fixture();del x['snapshots']['pods']
        with self.assertRaises(ValueError):bind_live_candidates(x,asof_utc='2026-11-17T13:30:43Z')
    def test_empty_candidates_is_not_forged(self):
        x=fixture();x['candidates']=[]
        self.assertEqual(bind_live_candidates(x,asof_utc='2026-11-17T13:30:43Z')['candidate_count'],0)
    def test_loop_writes_live_candidates_without_authorization(self):
        with TemporaryDirectory() as tmp:
            path=Path(tmp)
            slo=path/'input.jsonl'; slo.write_text('{}\n')
            source = (Path(__file__).parent/'test_episode_loop.py').read_text()
            from rbaac_v1.stage_provenance import SCHEMA as P_SCHEMA
            cal={'schema':'NET470-PART2-STAGE-BUDGETS-V1','source_treatment':'C2',
                 'budgets':{f'T{i}_T{i+1}':{'budget_seconds':10} for i in range(8)}}
            budget=path/'budget.json';budget.write_text(json.dumps(cal))
            def diagnose(**kw):
                dest=kw['output_dir'];dest.mkdir()
                (dest/'live-evidence-input.json').write_text(json.dumps({
                  'schema':'RBAAC-V1-SHADOW-INPUT-R01', 'asof_utc':'2026-11-17T13:30:43Z',
                  'phase':'high-challenge','stage_events':[], 'slo_windows':[]}))
                (dest/'live-shadow-decision.json').write_text(json.dumps({
                  'schema':'RBAAC-V1-SHADOW-DECISION-R01', 'asof_utc':'2026-11-17T13:30:43Z',
                  'authorized_live':False, 'kubernetes_mutations':0,'recommendation':'A0',
                  'blocking_or_context_reasons':[]}))
            result=run_loop(slo_path=slo,budget_path=budget,output_dir=path/'output',phase='high-challenge',
                max_ticks=1, interval_seconds=0,max_window_age_seconds=45,
                diagnosis_fn=diagnose,capture_fn=lambda *args:fixture())
            tick=path/'output'/'tick-0001'
            record=json.loads((tick/'episode-diagnosis.json').read_text())
            self.assertEqual(record['live_stage_candidate_context']['candidate_count'],1)
            self.assertFalse(record['live_stage_candidate_context']['eligible_for_live_action'])
            self.assertEqual(result['kubernetes_mutations'],0)
            self.assertTrue((tick/'live-stage-candidates.json').is_file())

if __name__=='__main__':unittest.main()
