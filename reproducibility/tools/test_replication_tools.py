import json
import tempfile
import unittest
from pathlib import Path

import replication_tools as tools


class ReplicationToolsTests(unittest.TestCase):
    def write_json(self, root: Path, name: str, value):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value), encoding="utf-8")

    def make_s6(self, root: Path, arm: str):
        events = [
            {"boundary": "T0", "occurred_at_utc": "2026-11-20T00:00:00Z"},
            {"boundary": "T1", "occurred_at_utc": "2026-11-20T00:00:18Z"},
        ]
        (root / "canonical-stage-events.jsonl").write_text(
            "\n".join(json.dumps(row) for row in events) + "\n", encoding="utf-8"
        )
        self.write_json(root, "workload-outcomes.json", [
            {"phase": "high-challenge", "scheduled": 1500, "successful": 1500, "failed": 0},
            {"phase": "low-recovery", "scheduled": 1500, "successful": 1500, "failed": 0},
            {"phase": "post-observation", "scheduled": 150, "successful": 150, "failed": 0},
        ])
        decision = "BASELINE_NO_ACTION_SLO_COMPLIANT" if arm == "C2" else "NO_ACTION_NECESSARY_SLO_COMPLIANT_NO_SCALE"
        self.write_json(root, "rbaac-action-record.json", {
            "arm": arm, "decision": decision, "kubernetes_mutations_by_rbaac": 0,
            "restoration_verified": True,
        })
        self.write_json(root, "no-scale-stage-assessment.json", {"qualified_no_scale_episode": True})
        self.write_json(root, "episode-final-reconciliation.json", {
            "breach_confirmed_final": False, "recovery_confirmed_final": False,
        })

    def test_valid_no_scale_pair_and_summary(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            receipts = root / "receipts"
            receipts.mkdir()
            for arm in ("C2", "RBAAC"):
                episode = root / arm.lower()
                episode.mkdir()
                self.make_s6(episode, arm)
                result = tools.validate_episode(episode, "S6_NO_ACTION", arm, 2)
                self.assertTrue(result["valid"], result["errors"])
                tools.write_json(receipts / f"{arm}.json", result)
            output = root / "output"
            tools.summarize(receipts, output)
            manifest = tools.load_json(output / "replication-manifest.json")
            self.assertEqual(manifest["valid_episodes"], 2)
            self.assertEqual(manifest["complete_matched_blocks"], 1)

    def test_unaccounted_requests_are_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.make_s6(root, "C2")
            outcomes = tools.load_json(root / "workload-outcomes.json")
            outcomes[0]["failed"] = 1
            self.write_json(root, "workload-outcomes.json", outcomes)
            result = tools.validate_episode(root, "S6_NO_ACTION", "C2", 2)
            self.assertFalse(result["valid"])
            self.assertTrue(any(error.startswith("UNACCOUNTED_OUTCOMES") for error in result["errors"]))

    def test_nonsequential_boundaries_are_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.make_s6(root, "C2")
            events = [
                {"boundary": "T0", "occurred_at_utc": "2026-11-20T00:00:00Z"},
                {"boundary": "T2", "occurred_at_utc": "2026-11-20T00:00:18Z"},
            ]
            (root / "canonical-stage-events.jsonl").write_text(
                "\n".join(json.dumps(row) for row in events), encoding="utf-8"
            )
            result = tools.validate_episode(root, "S6_NO_ACTION", "C2", 2)
            self.assertFalse(result["valid"])
            self.assertTrue(any(error.startswith("NONSEQUENTIAL_BOUNDARIES") for error in result["errors"]))


if __name__ == "__main__":
    unittest.main()
