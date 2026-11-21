from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parent
RUNNER = (ROOT / "Run-RBAAC-S5-Capacity-Exhausted-Matched-Pilot.ps1").read_text(encoding="utf-8")
CONTRACT = (ROOT / "SCENARIO_CONTRACT_R10.md").read_text(encoding="utf-8")


class StaticPackageTests(unittest.TestCase):
    def test_frozen_identity_and_pressure(self):
        self.assertIn("RBAAC_S5_CAPACITY_EXHAUSTED_R10A", RUNNER)
        self.assertIn("'--work-units','50000'", RUNNER)
        self.assertIn("StabilizationBudgetSeconds = 30", RUNNER)

    def test_quota_is_preflighted_injected_and_removed(self):
        self.assertIn("S5_QUOTA_PREFLIGHT_FAILED", RUNNER)
        self.assertIn("S5_CAPACITY_CONSTRAINT_INJECTED=TRUE", RUNNER)
        self.assertIn("S5_CAPACITY_CONSTRAINT_RESTORED=TRUE", RUNNER)
        self.assertIn("URGENT_MANUAL_CLEANUP_REQUIRED", RUNNER)
        self.assertIn("--ignore-not-found=true", RUNNER)
        self.assertIn("$existingQuota", RUNNER)
        self.assertIn("$remainingQuota", RUNNER)
        self.assertGreaterEqual(RUNNER.count("--ignore-not-found=true"), 3)
        self.assertNotIn("get resourcequota $quotaName -o name 2>$null", RUNNER)

    def test_actionability_guard_is_no_action(self):
        self.assertIn("NO_ACTION_CAPACITY_EXHAUSTED", RUNNER)
        self.assertIn("COUNTERFACTUAL_CAPACITY_EXHAUSTED_NO_MUTATION", RUNNER)
        self.assertIn("NO_MUTATION_CAPACITY_EXHAUSTED", RUNNER)
        self.assertIn("kubernetes_mutations_by_rbaac=0", RUNNER)

    def test_gate_requires_measured_exhaustion(self):
        for value in (
            "$quotaExhausted", "$completeSloViolation", "$backlogThreshold",
            "$throughputDeficit", "$atBaselineCeiling", "$twoPressurePolls",
        ):
            self.assertIn(value, RUNNER)

    def test_full_coverage_and_limited_claim(self):
        self.assertIn("'--max-seconds','720'", RUNNER)
        self.assertIn("ONLINE_T0_T8_INCOMPLETE", RUNNER)
        self.assertIn("does not prove behavior under every form", CONTRACT)


if __name__ == "__main__":
    unittest.main()
