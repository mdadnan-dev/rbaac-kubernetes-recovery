import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "config" / "r6-shadow-config.json"
BUDGETS = ROOT / "tests" / "stage-budgets.json"


class ShadowControllerTests(unittest.TestCase):
    def run_case(self, fixture: str) -> dict:
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / "decision.json"
            subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "r6_shadow_controller.py"),
                    "--input",
                    str(ROOT / "tests" / "fixtures" / fixture),
                    "--config",
                    str(CONFIG),
                    "--budgets",
                    str(BUDGETS),
                    "--output",
                    str(output),
                ],
                check=True,
                capture_output=True,
                text=True,
            )
            return json.loads(output.read_text(encoding="utf-8"))

    def test_incomplete_evidence_fails_closed(self):
        result = self.run_case("a0_incomplete.json")
        self.assertEqual("A0", result["recommendation"])
        self.assertFalse(result["authorized_live"])
        self.assertEqual(0, result["kubernetes_mutations"])

    def test_fully_qualified_evidence_can_recommend_a1(self):
        result = self.run_case("a1_qualified.json")
        self.assertEqual("A1", result["recommendation"])
        self.assertEqual(2, result["target_min_replicas"])
        self.assertTrue(result["algorithm1_diagnosis"]["qualified_live_diagnosis"])
        self.assertFalse(result["authorized_live"])
        self.assertEqual(0, result["kubernetes_mutations"])

    def test_source_contains_no_kubernetes_mutation_command(self):
        source = (ROOT / "r6_shadow_controller.py").read_text(encoding="utf-8").lower()
        for forbidden in ("kubectl patch", "kubectl scale", "replace_namespaced", "patch_namespaced"):
            self.assertNotIn(forbidden, source)

    def test_collector_uses_only_read_only_kubectl_get(self):
        source = (ROOT / "Collect-RBAAC-R6-Live-Evidence.ps1").read_text(encoding="utf-8").lower()
        kubectl_lines = [line.strip() for line in source.splitlines() if "& kubectl" in line]
        self.assertEqual(4, len(kubectl_lines))
        self.assertIn("config current-context", kubectl_lines[0])
        for line in kubectl_lines[1:]:
            self.assertIn(" get ", line)
        for forbidden in ("kubectl patch", "kubectl apply", "kubectl scale", "kubectl delete"):
            self.assertNotIn(forbidden, source)


if __name__ == "__main__":
    unittest.main()
