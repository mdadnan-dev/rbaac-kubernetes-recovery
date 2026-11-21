import unittest
from rbaac_v1.episode_loop import summarize_provenance
from rbaac_v1.stage_provenance import SCHEMA

BASE={'schema':SCHEMA,'sample_count':30,'algorithm1_qualified':False,
      'authorized_live':False,'kubernetes_mutations':0,'canonical_t0_t8_events':[],
      'missing_evidence':['T1_METRIC_OBSERVATION_BOUNDARY'],
      'pod_creation_to_ready':[{'measurement':'K8S_POD_OBJECT_SUBINTERVAL_NOT_FULL_CANONICAL_STAGE'}],
      'observed_status_transitions':{'desired_replicas':[
          {'canonical_stage_qualified':False,'status':'POLL_INTERVAL_BOUND_NOT_EXACT_EVENT_TIME',
           'last_prior_observed_at_utc':'2026-11-17T13:30:36Z',
           'first_new_observed_at_utc':'2026-11-17T13:30:41Z'}]}}
class ProvenanceBindingTests(unittest.TestCase):
    def bind(self, record=None):
        return summarize_provenance(record or BASE,asof_utc='2026-11-17T13:35:00Z')
    def test_bound_report_does_not_authorize(self):
        r=self.bind()
        self.assertFalse(r['qualified_online_stage'])
        self.assertFalse(r['eligible_for_live_action'])
        self.assertEqual(r['poll_bounded_transition_count'],1)
    def test_rejects_forged_qualification(self):
        with self.assertRaises(ValueError):self.bind({**BASE,'algorithm1_qualified':True})
    def test_rejects_mutation(self):
        with self.assertRaises(ValueError):self.bind({**BASE,'kubernetes_mutations':1})
    def test_rejects_canonical_promotion(self):
        with self.assertRaises(ValueError):self.bind({**BASE,'canonical_t0_t8_events':[{'event':'T1'}]})
    def test_rejects_pod_as_full_stage(self):
        with self.assertRaises(ValueError):self.bind({**BASE,'pod_creation_to_ready':[{'measurement':'T3_T6'}]})
    def test_rejects_inverted_poll(self):
        t=BASE['observed_status_transitions']['desired_replicas'][0]
        bad={**BASE,'observed_status_transitions':{'desired_replicas':[
            {**t,'last_prior_observed_at_utc':'2026-11-17T13:31:00Z'}]}}
        with self.assertRaises(ValueError):self.bind(bad)
    def test_rejects_bad_schema(self):
        with self.assertRaises(ValueError):self.bind({**BASE,'schema':'other'})
    def test_rejects_empty_inventory(self):
        with self.assertRaises(ValueError):self.bind({**BASE,'missing_evidence':[]})
    def test_rejects_status_without_poll_qualification(self):
        t=BASE['observed_status_transitions']['desired_replicas'][0]
        bad={**BASE,'observed_status_transitions':{'desired_replicas':[{**t,'canonical_stage_qualified':True}]}}
        with self.assertRaises(ValueError):self.bind(bad)
