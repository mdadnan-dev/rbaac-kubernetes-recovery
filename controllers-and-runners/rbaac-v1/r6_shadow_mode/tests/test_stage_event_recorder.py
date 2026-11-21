import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "record_stage_event.py"


class StageEventRecorderTests(unittest.TestCase):
    def record(self, path: Path, boundary: str, source: str, when: str, event_id: str, check=True):
        return subprocess.run(
            [
                sys.executable, str(SCRIPT), "--events", str(path),
                "--episode-id", "episode-test", "--boundary", boundary,
                "--occurred-at", when, "--source-type", source,
                "--source-identity", "test-source", "--native-event-id", event_id,
                "--attest", "--attestation", "unit-test-attestation",
            ],
            capture_output=True, text=True, check=check,
        )

    def test_sequential_events_form_valid_hash_chain(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "events.jsonl"
            self.record(path, "T0", "WORKLOAD_RUNNER_PHASE_TRANSITION", "2026-11-17T18:00:00Z", "e0")
            self.record(path, "T1", "SLO_MONITOR_METRIC_OBSERVATION", "2026-11-17T18:00:15Z", "e1")
            records = [json.loads(line) for line in path.read_text().splitlines()]
            self.assertEqual(["T0", "T1"], [item["boundary"] for item in records])
            self.assertEqual(records[0]["record_sha256"], records[1]["previous_record_sha256"])
            self.assertTrue(all(item["qualified"] for item in records))

    def test_skipped_boundary_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "events.jsonl"
            result = self.record(
                path, "T1", "SLO_MONITOR_METRIC_OBSERVATION",
                "2026-11-17T18:00:15Z", "e1", check=False,
            )
            self.assertNotEqual(0, result.returncode)
            self.assertIn("next boundary must be T0", result.stderr)

    def test_wrong_source_type_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "events.jsonl"
            result = self.record(
                path, "T0", "SLO_MONITOR_METRIC_OBSERVATION",
                "2026-11-17T18:00:00Z", "e0", check=False,
            )
            self.assertNotEqual(0, result.returncode)
            self.assertIn("requires source_type", result.stderr)

    def test_t7_requires_request_trace_not_endpoint_snapshot(self):
        source = SCRIPT.read_text(encoding="utf-8")
        self.assertIn('"T7": "APPLICATION_REQUEST_TRACE_NEW_POD_ACTIVATION"', source)
        self.assertNotIn('"T7": "KUBERNETES_ENDPOINTSLICE_READY"', source)


if __name__ == "__main__":
    unittest.main()
