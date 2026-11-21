import json
import tempfile
import unittest
from pathlib import Path
from rbaac_v1.stage_provenance import report, read_observations, main


def snap(sample, desired, current, ready, second, *, include_pod=False):
    pods = [{'metadata': {'name': 'processing-x', 'uid': 'u1', 'creationTimestamp': '2026-11-17T13:30:37Z'},
             'status': {'conditions': [{'type': 'Ready', 'status': 'True', 'lastTransitionTime': '2026-11-17T13:30:40Z'}]}}] if include_pod else []
    return {'sample': sample,
            'capture_started': __import__('datetime').datetime(2026,11,17,13,30,second,tzinfo=__import__('datetime').timezone.utc),
            'capture_ended': __import__('datetime').datetime(2026,11,17,13,30,second,tzinfo=__import__('datetime').timezone.utc),
            'hpa': {'kind': 'HorizontalPodAutoscaler', 'status': {'desiredReplicas':desired,'currentReplicas':current}},
            'pods': {'kind': 'PodList', 'items': pods},
            'endpoints': {'kind': 'EndpointSliceList', 'items': [{'endpoints': [{'conditions': {'ready': True}} for _ in range(ready)]}]}}

class ProvenanceTests(unittest.TestCase):
    def test_kubectl_generic_list_accepted(self):
        a=snap(1,1,1,1,41)
        a['pods']['kind']='List'; a['endpoints']['kind']='List'
        self.assertEqual(report([a])['sample_count'],1)

    def test_wrong_generic_list_object_rejected(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)
            (p/'sample-times.jsonl').write_text(json.dumps({'Sample':1,'ObservedAtUTC':'2026-11-17T13:30:41Z','CompletedAtUTC':'2026-11-17T13:30:42Z'}))
            (p/'sample-0001-hpa.json').write_text(json.dumps({'kind':'HorizontalPodAutoscaler','status':{'currentReplicas':1,'desiredReplicas':1}}))
            (p/'sample-0001-pods.json').write_text(json.dumps({'kind':'List','items':[{'kind':'Service','metadata':{'name':'wrong'}}]}))
            (p/'sample-0001-endpoints.json').write_text(json.dumps({'kind':'List','items':[]}))
            with self.assertRaisesRegex(ValueError,'invalid pods item kind'):
                read_observations(p)

    def test_kubectl_generic_list_read_from_files(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)
            (p/'sample-times.jsonl').write_text(json.dumps({'Sample':1,'ObservedAtUTC':'2026-11-17T13:30:41Z','CompletedAtUTC':'2026-11-17T13:30:42Z'}))
            (p/'sample-0001-hpa.json').write_text(json.dumps({'kind':'HorizontalPodAutoscaler','status':{'currentReplicas':1,'desiredReplicas':1}}))
            (p/'sample-0001-pods.json').write_text(json.dumps({'kind':'List','items':[]}))
            (p/'sample-0001-endpoints.json').write_text(json.dumps({'kind':'List','items':[]}))
            self.assertEqual(len(read_observations(p)),1)

    def test_transition_is_bound_only(self):
        r=report([snap(1,1,1,1,35),snap(2,2,1,2,41)])
        x=r['observed_status_transitions']['desired_replicas'][0]
        self.assertFalse(x['canonical_stage_qualified'])
        self.assertEqual(x['first_new_sample'],2)
    def test_pod_activation(self):
        r=report([snap(1,1,1,1,35),snap(2,2,1,2,41,include_pod=True)])
        self.assertEqual(r['pod_creation_to_ready'][0]['created_to_ready_seconds'],3)
    def test_no_auto_mapping_to_t0_t8(self):
        r=report([snap(1,1,1,1,41,include_pod=True)])
        self.assertFalse(r['algorithm1_qualified'])
        self.assertEqual(r['canonical_t0_t8_events'],[])
    def test_no_k8s_mutation(self):
        r=report([snap(1,1,1,1,41)])
        self.assertEqual(r['kubernetes_mutations'],0)
    def test_missing_hpa_rejected(self):
        s=snap(1,1,1,1,41);del s['hpa']['status']['desiredReplicas']
        with self.assertRaises(ValueError): report([s])
    def test_future_pod_timestamp_rejected(self):
        with self.assertRaises(ValueError): report([snap(1,1,1,1,35,include_pod=True)])
    def test_duplicate_sample_rejected(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t);(p/'sample-times.jsonl').write_text('\n'.join([json.dumps({'Sample':1,'ObservedAtUTC':'2026-11-17T13:30:35Z','CompletedAtUTC':'2026-11-17T13:30:36Z'})]*2))
            with self.assertRaises(ValueError):read_observations(p)
    def test_failure_code_rejected(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t);(p/'sample-times.jsonl').write_text(json.dumps({'Sample':1,'ObservedAtUTC':'2026-11-17T13:30:35Z','CompletedAtUTC':'2026-11-17T13:30:36Z','HPAExitCode':1}))
            with self.assertRaises(ValueError):read_observations(p)
    def test_output_rejects_existing_file(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t);f=p/'out.json';f.write_text('preserve')
            with self.assertRaises(SystemExit):main(['--observations-dir',str(p),'--output',str(f)])
            self.assertEqual(f.read_text(),'preserve')

if __name__=='__main__': unittest.main()
