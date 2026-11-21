from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parent
RUNNER = (ROOT / "Run-RBAAC-S3-T6T7-Matched-Pilot.ps1").read_text(encoding="utf-8")
CONTRACT = (ROOT / "SCENARIO_CONTRACT_R08.md").read_text(encoding="utf-8")


class StaticPackageTests(unittest.TestCase):
    def test_frozen_identity_and_timing(self):
        self.assertIn("RBAAC_S3_T6T7_TRAFFIC_GATE_R08B", RUNNER)
        self.assertIn("T6T7BudgetSeconds = 20", RUNNER)
        self.assertIn("BaselineReleaseSeconds = 60", RUNNER)

    def test_matched_gate_and_distinct_actions(self):
        self.assertIn("rbaac.net470/traffic-active", RUNNER)
        self.assertIn("BASELINE_FIXED_DELAY_SCENARIO_RELEASE", RUNNER)
        self.assertIn("ACTION_EXECUTED_TARGETED_READY_POD_ACTIVATION", RUNNER)
        self.assertIn("TARGETED_POD_SERVICE_ACTIVATION", RUNNER)

    def test_processing_pods_use_deployment_selector_not_hardcoded_label(self):
        self.assertIn("$deployment.spec.selector.matchLabels.PSObject.Properties", RUNNER)
        self.assertIn("-l $processingPodSelector", RUNNER)
        self.assertNotIn("-l app=processing", RUNNER)

    def test_preflight_covers_all_mutated_resources(self):
        self.assertIn("patch deployment processing", RUNNER)
        self.assertIn("patch service processing", RUNNER)
        self.assertIn("patch pod $baselinePodName", RUNNER)
        self.assertGreaterEqual(RUNNER.count("--dry-run=server"), 5)

    def test_restoration_covers_service_and_deployment(self):
        self.assertIn("S3_ORIGINAL_TRAFFIC_CONFIGURATION_RESTORE_NOT_VERIFIED", RUNNER)
        self.assertIn("S3_SAFETY_RESTORE_VERIFIED", RUNNER)
        self.assertIn("$preflightServiceRestore", RUNNER)
        self.assertIn("$preflightDeploymentRestore", RUNNER)

    def test_contract_limits_claim(self):
        self.assertIn("One pair is feasibility evidence", CONTRACT)
        self.assertIn("confirmatory replication is still required", CONTRACT)

    def test_full_t0_t8_is_mandatory_and_cross_phase(self):
        self.assertIn("'--max-seconds','720'", RUNNER)
        self.assertIn("ONLINE_T0_T8_INCOMPLETE", RUNNER)
        watcher = (ROOT / "online_t2t8_watcher.py").read_text(encoding="utf-8")
        self.assertIn("first_t8_in_episode", watcher)
        self.assertIn('(\"high-challenge\", \"low-recovery\", \"post-observation\")', watcher)


if __name__ == "__main__":
    unittest.main()
