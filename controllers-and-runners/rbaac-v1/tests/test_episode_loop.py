import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

from rbaac_v1.episode_loop import interpret_tick, run_loop

CAL = {'schema':'NET470-PART2-STAGE-BUDGETS-V1','source_treatment':'C2',
       'budgets':{f'T{i}_T{i+1}':{'budget_seconds':10} for i in range(8)}}


def window(end='2026-11-17T12:00:00Z'):
    return {'phase':'high-challenge','window_start_utc':'2026-11-17T11:59:45Z',
            'window_end_utc':end,'observed_at_utc':'2026-11-17T12:00:01Z',
            'expected':5,'completed_seen':5,'complete_asof':True,'p95_ms':200}


def bundle(asof='2026-11-17T12:00:10Z', events=None, windows=None):
    return {'schema':'RBAAC-V1-SHADOW-INPUT-R01','asof_utc':asof,
            'phase':'high-challenge','stage_events':events or [],
            'slo_windows':[window()] if windows is None else windows}


def decision(asof='2026-11-17T12:00:10Z', recommendation='A0'):
    return {'schema':'RBAAC-V1-SHADOW-DECISION-R01','asof_utc':asof,
            'authorized_live':False,'kubernetes_mutations':0,'recommendation':recommendation,
            'blocking_or_context_reasons':[]}


class EpisodeInterpretTests(unittest.TestCase):
    def test_fresh_window(self):
        r=interpret_tick(bundle(),decision(),max_window_age_seconds=45,calibration=CAL)
        self.assertTrue(r['slo_evidence_fresh'])
        self.assertEqual(r['effective_action'],'A0')
    def test_stale_by_window_end_even_if_recent_receipt(self):
        x=bundle(asof='2026-11-17T12:10:00Z')
        x['slo_windows'][0]['observed_at_utc']='2026-11-17T12:09:59Z'
        r=interpret_tick(x,decision('2026-11-17T12:10:00Z'),max_window_age_seconds=45,calibration=CAL)
        self.assertFalse(r['slo_evidence_fresh'])
        self.assertIn('NO_FRESH_SLO_WINDOW',r['blockers'])
    def test_no_windows_fails_closed(self):
        r=interpret_tick(bundle(windows=[]),decision(),max_window_age_seconds=45,calibration=CAL)
        self.assertIsNone(r['latest_window_age_seconds'])
        self.assertEqual(r['effective_action'],'A0')
    def test_shadow_a1_never_authorizes_mutation(self):
        r=interpret_tick(bundle(),decision(recommendation='A1'),max_window_age_seconds=45,calibration=CAL)
        self.assertEqual(r['effective_action'],'A0')
        self.assertFalse(r['live_action_authorized'])
        self.assertEqual(r['kubernetes_mutations'],0)
    def test_future_event_not_active(self):
        e={'event':'T0','occurred_at_utc':'2026-11-17T12:00:05Z',
           'observed_at_utc':'2026-11-17T12:00:11Z',
           'evidence_source':'instrumented_slo_collector','availability_proven':True}
        r=interpret_tick(bundle(events=[e]),decision(),max_window_age_seconds=45,calibration=CAL)
        self.assertIsNone(r['online_stage'])
    def test_t0_stage_budget_excess_asof(self):
        e={'event':'T0','occurred_at_utc':'2026-11-17T11:59:45Z',
           'observed_at_utc':'2026-11-17T11:59:46Z',
           'evidence_source':'instrumented_slo_collector','availability_proven':True}
        r=interpret_tick(bundle(events=[e]),decision(),max_window_age_seconds=45,calibration=CAL)
        self.assertEqual(r['online_stage'],'T0_T1')
        self.assertAlmostEqual(r['stage_elapsed_seconds'],25)
        self.assertAlmostEqual(r['stage_normalized_excess'],1.5)
    def test_reject_unqualified_event(self):
        e={'event':'T0','occurred_at_utc':'2026-11-17T11:59:45Z',
           'observed_at_utc':'2026-11-17T11:59:46Z',
           'evidence_source':'INFERRED','availability_proven':True}
        with self.assertRaises(ValueError):
            interpret_tick(bundle(events=[e]),decision(),max_window_age_seconds=45,calibration=CAL)
    def test_reject_mismatched_cutoff(self):
        with self.assertRaises(ValueError):
            interpret_tick(bundle(),decision('2026-11-17T12:00:15Z'),max_window_age_seconds=45,calibration=CAL)
    def test_reject_authorized_live(self):
        d=decision();d['authorized_live']=True
        with self.assertRaises(ValueError):
            interpret_tick(bundle(),d,max_window_age_seconds=45,calibration=CAL)


class LoopTests(unittest.TestCase):
    def test_two_ticks_unique_immutable_decisions(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            slo=root/'input.jsonl';slo.write_text('{}\n')
            budgets=root/'budget.json';budgets.write_text(json.dumps(CAL))
            calls=[]
            def fake_diagnosis(**kwargs):
                p=kwargs['output_dir'];p.mkdir()
                (p/'live-evidence-input.json').write_text(json.dumps(bundle()))
                (p/'live-shadow-decision.json').write_text(json.dumps(decision()))
                calls.append(p)
            result=run_loop(slo_path=slo,budget_path=budgets,output_dir=root/'output',
                            phase='high-challenge',max_ticks=2,interval_seconds=0,
                            max_window_age_seconds=45,diagnosis_fn=fake_diagnosis,
                            sleep_fn=lambda seconds:None)
            self.assertEqual(result['ticks_completed'],2)
            self.assertEqual(len(calls),2)
            for p in calls:
                self.assertEqual(json.loads((p/'episode-diagnosis.json').read_text())['effective_action'],'A0')
            with self.assertRaises(FileExistsError):
                run_loop(slo_path=slo,budget_path=budgets,output_dir=root/'output',
                         phase='high-challenge',max_ticks=1,interval_seconds=0,
                         max_window_age_seconds=45,diagnosis_fn=fake_diagnosis)
    def test_reject_negative_tick_count(self):
        with self.assertRaises(ValueError):
            run_loop(slo_path=Path('x'),budget_path=Path('y'),output_dir=Path('z'),
                     phase='high-challenge',max_ticks=0,interval_seconds=0,
                     max_window_age_seconds=45)

if __name__=='__main__':unittest.main()
