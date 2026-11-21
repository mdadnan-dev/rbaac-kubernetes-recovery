import json
import tempfile
import unittest
from pathlib import Path

from reconcile_episode_outcome_aware import reconcile


class ReconcileTests(unittest.TestCase):
    def make_episode(self, failed_post=0, censor_post=False):
        temp = tempfile.TemporaryDirectory()
        root = Path(temp.name)
        starts = {
            "high-challenge": "2026-11-18T00:00:00Z",
            "low-recovery": "2026-11-18T00:05:00Z",
            "post-observation": "2026-11-18T00:10:00Z",
        }
        counts = {"high-challenge": 20, "low-recovery": 20, "post-observation": 2}
        for phase, count in counts.items():
            folder = root / "phases" / phase / "observation"
            folder.mkdir(parents=True)
            summary = {
                "status": "COMPLETE_FINAL_COVERAGE", "collector_errors": [],
                "expected_windows": count, "actual_phase_start_utc": starts[phase],
                "request_records_first_seen": count * 10, "expected_records": count * 10,
            }
            windows = []
            for i in range(count):
                failed = failed_post if phase == "post-observation" and i == 0 else 0
                recorded = 9 if censor_post and phase == "post-observation" and i == 0 else 10
                windows.append({
                    "window_index": i, "expected": 10, "recorded": recorded,
                    "completed": 10 - failed, "fully_recorded": recorded == 10,
                    "final_slo_good": phase != "high-challenge", "p95_ms": 100,
                })
            (folder / "summary.json").write_text(json.dumps(summary), encoding="utf-8")
            (folder / "final-reconciliation.json").write_text(json.dumps(windows), encoding="utf-8")
        return temp, root

    def test_failures_are_observed_bad_outcomes(self):
        temp, root = self.make_episode(failed_post=3)
        with temp:
            result = reconcile(root)
            first_post = next(x for x in result["final_windows"] if x["phase"] == "post-observation")
            self.assertEqual(first_post["status"], "OBSERVED")
            self.assertEqual(first_post["failed"], 3)
            self.assertFalse(first_post["final_slo_good"])
            self.assertEqual(result["right_censored_windows"], 0)

    def test_missing_records_are_right_censored(self):
        temp, root = self.make_episode(censor_post=True)
        with temp:
            result = reconcile(root)
            first_post = next(x for x in result["final_windows"] if x["phase"] == "post-observation")
            self.assertEqual(first_post["status"], "RIGHT_CENSORED")
            self.assertEqual(result["right_censored_windows"], 1)


if __name__ == "__main__":
    unittest.main()
