import importlib.util
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

MODULE_PATH = Path(__file__).with_name("reconcile_episode_outcome_aware.py")
SPEC = importlib.util.spec_from_file_location("outcome_reconciler", MODULE_PATH)
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(MODULE)


class OutcomeAwareReconciliationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def build(self, post_failures=2, unaccounted=False):
        start = datetime(2026, 11, 18, 10, 0, tzinfo=timezone.utc)
        definitions = (
            ("high-challenge", 20, 400, 0, False),
            ("low-recovery", 20, 100, 0, True),
            ("post-observation", 2, 75, post_failures, True),
        )
        outcomes = []
        for phase, count, expected, failures, good in definitions:
            destination = self.root / "phases" / phase / "observation"
            destination.mkdir(parents=True)
            windows = []
            remaining_failures = failures
            for index in range(count):
                failed = min(remaining_failures, expected)
                remaining_failures -= failed
                windows.append({
                    "window_index": index,
                    "expected": expected,
                    "recorded": expected - (1 if unaccounted and phase == "post-observation" and index == 0 else 0),
                    "completed": expected - failed,
                    "fully_recorded": not (unaccounted and phase == "post-observation" and index == 0),
                    "final_slo_good": good,
                    "p95_ms": 80 if good else 200,
                })
            summary = {
                "status": "COMPLETE_FINAL_COVERAGE",
                "collector_errors": [],
                "expected_windows": count,
                "actual_phase_start_utc": start.isoformat(),
                "request_records_first_seen": count * expected,
                "expected_records": count * expected,
            }
            (destination / "summary.json").write_text(json.dumps(summary), encoding="utf-8")
            (destination / "final-reconciliation.json").write_text(json.dumps(windows), encoding="utf-8")
            scheduled = count * expected
            outcomes.append({
                "phase": phase,
                "scheduled": scheduled,
                "successful": scheduled - failures,
                "failed": failures,
                "completion_rate": (scheduled - failures) / scheduled,
            })
            start += timedelta(seconds=count * 15 + 1)
        (self.root / "workload-outcomes.json").write_text(json.dumps(outcomes), encoding="utf-8")

    def test_recorded_errors_are_retained_as_outcomes(self):
        self.build(post_failures=2)
        result = MODULE.reconcile(self.root)
        self.assertEqual(result["failed_window_requests"], 2)
        self.assertTrue(result["all_scheduled_outcomes_accounted"])
        self.assertTrue(result["breach_confirmed_final"])
        self.assertTrue(result["recovery_confirmed_final"])

    def test_unaccounted_request_is_rejected(self):
        self.build(post_failures=2, unaccounted=True)
        with self.assertRaisesRegex(ValueError, "incomplete window"):
            MODULE.reconcile(self.root)


if __name__ == "__main__":
    unittest.main()
