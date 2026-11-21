import json
import unittest
from rbaac_v1.live_arrivals import capture, candidate


class LiveArrivalsTest(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.payloads = {
            'hpa': {'metadata': {'uid':'h1', 'resourceVersion':'11'},
                    'status': {'lastScaleTime':'2026-11-17T10:00:00Z'}},
            'pods': {'metadata': {'resourceVersion':'12'}, 'items': [
                {'metadata': {'uid':'p1','creationTimestamp':'2026-11-17T09:00:00Z'},
                 'status': {'containerStatuses': [{'state': {'running': {
                     'startedAt':'2026-11-17T09:01:00Z'}}}],
                     'conditions': [{'type':'Ready','status':'True',
                                     'lastTransitionTime':'2026-11-17T09:02:00Z'}]}}]},
            'endpointslices': {'metadata': {'resourceVersion':'13'},'items': []},
        }

    def run_fake(self, args):
        self.calls.append(args)
        if 'hpa' in args: return json.dumps(self.payloads['hpa'])
        if 'pods' in args: return json.dumps(self.payloads['pods'])
        return json.dumps(self.payloads['endpointslices'])

    def test_only_read_commands(self):
        c = capture('net470-v3', 'net470-v3', 'processing-hpa',
                    'app.kubernetes.io/name=processing', runner=self.run_fake,
                    clock=lambda:'2026-11-17T10:05:00Z')
        self.assertEqual(len(self.calls),3)
        for call in self.calls:
            self.assertIn('get',call)
            self.assertEqual(call[0], 'kubectl')
            self.assertFalse(set(call) & {'patch','apply','scale','delete'})
        self.assertFalse(c['live_action_authorized'])
        self.assertEqual(c['kubernetes_mutations'],0)
        self.assertEqual(len(c['candidates']),4)
        self.assertTrue(all(not row['canonical_stage_qualified'] for row in c['candidates']))

    def test_source_provenance_present(self):
        c=capture('net470-v3','net470-v3','processing-hpa','x',runner=self.run_fake,
                  clock=lambda:'2026-11-17T10:05:00Z')
        self.assertEqual(c['snapshots']['pods']['resource_version'],'12')
        self.assertEqual(c['candidates'][0]['source_identity'],'h1')

    def test_time_order_failure_not_qualified(self):
        c=candidate('pod','POD_CREATED','2026-11-17T10:06:00Z',
                    '2026-11-17T10:05:00Z','p1')
        self.assertFalse(c['availability_proven'])
        self.assertFalse(c['time_order_valid'])

    def test_missing_timestamp_rejected(self):
        self.assertIsNone(candidate('pod','POD_CREATED',None,'2026-11-17T10:05:00Z','p1'))

    def test_no_ready_condition_no_claim(self):
        self.payloads['pods']['items'][0]['status']['conditions']=[]
        c=capture('net470-v3','net470-v3','processing-hpa','x',runner=self.run_fake,
                  clock=lambda:'2026-11-17T10:05:00Z')
        self.assertNotIn('POD_READY_CONDITION',[r['candidate'] for r in c['candidates']])

if __name__=='__main__': unittest.main()
