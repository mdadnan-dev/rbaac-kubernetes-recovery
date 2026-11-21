import unittest
from rbaac_v1.k8s_readonly import parse_snapshot

SAMPLE = {
 'hpa': {'metadata': {'name': 'processing-hpa', 'namespace': 'default'},
         'status': {'currentReplicas': 2, 'desiredReplicas': 3,
                    'currentMetrics': [{'resource': {'name': 'cpu', 'current': {'averageUtilization': 68}}}]}},
 'endpointslices': {'items': [
     {'metadata': {'labels': {'kubernetes.io/service-name': 'processing'}},
      'endpoints': [{'conditions': {'ready': True}, 'targetRef': {'uid': 'a'}},
                    {'conditions': {'ready': False}, 'targetRef': {'uid': 'b'}}]},
     {'metadata': {'labels': {'kubernetes.io/service-name': 'another'}},
      'endpoints': [{'conditions': {'ready': True}, 'targetRef': {'uid': 'c'}}]}
 ]}
}

class ReadonlyTests(unittest.TestCase):
    def test_counts_only_ready_matching_service(self):
        v = parse_snapshot(SAMPLE, service_name='processing')
        self.assertEqual(v['ready_processing_endpoints'], 1)
        self.assertEqual(v['desired_replicas'], 3)
        self.assertEqual(v['hpa_cpu_percent'], 68)
        self.assertFalse(v['qualified_for_live_action'])
    def test_no_fabricated_stage_or_latency(self):
        v = parse_snapshot(SAMPLE, service_name='processing')
        self.assertIsNone(v['active_recovery_stage'])
        self.assertIsNone(v['window_p95_ms'])
    def test_missing_hpa_rejected(self):
        with self.assertRaises(ValueError): parse_snapshot({}, service_name='processing')
    def test_no_slice_not_misreported_as_zero(self):
        v = parse_snapshot({'hpa': SAMPLE['hpa']}, service_name='processing')
        self.assertIsNone(v['ready_processing_endpoints'])
    def test_missing_cpu_retained_unknown(self):
        value = {'hpa': {'status': {'currentReplicas': 1, 'desiredReplicas': 1}}}
        self.assertIsNone(parse_snapshot(value, service_name='processing')['hpa_cpu_percent'])

if __name__ == '__main__': unittest.main()
