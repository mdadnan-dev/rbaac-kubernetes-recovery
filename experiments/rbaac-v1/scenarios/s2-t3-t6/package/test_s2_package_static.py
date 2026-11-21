from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parent
RUNNER = (ROOT / "Run-RBAAC-S2-T3T6-Matched-Pilot.ps1").read_text(encoding="utf-8")
CONTRACT = (ROOT / "SCENARIO_CONTRACT_R07.md").read_text(encoding="utf-8")


class StaticPackageTests(unittest.TestCase):
    def test_frozen_s2_identity_and_gate_are_present(self):
        self.assertIn("RBAAC_S2_T3T6_DELAY_R07C", RUNNER)
        self.assertIn("T3T6BudgetSeconds = 20", RUNNER)
        self.assertIn("InjectedStartupDelaySeconds = 30", RUNNER)
        self.assertIn("NO_ACTION_PROVISIONING_DELAY_NOT_SHORTENABLE_ON_ACTIVE_POD", RUNNER)
        self.assertIn("MANIPULATION_NOT_ESTABLISHED_T6_WITHIN_BUDGET", RUNNER)

    def test_s2_does_not_mutate_hpa(self):
        self.assertNotIn("patch hpa", RUNNER.lower())
        self.assertNotIn("BOUNDED_HPA_MINIMUM_OVERRIDE", RUNNER)
        self.assertIn("kubernetes_mutations_by_rbaac=0", RUNNER)

    def test_absent_init_containers_do_not_create_a_null_array_entry(self):
        self.assertGreaterEqual(RUNNER.count("Where-Object {$null -ne $_}"), 4)
        self.assertIn("@($existingInitContainers)+@($delayContainer)", RUNNER)

    def test_all_restoration_comparisons_filter_null_entries(self):
        self.assertIn("@($restoredInitContainers)", RUNNER)
        self.assertIn("@($finalInitContainers)", RUNNER)
        self.assertIn("@($safetyInitContainers)", RUNNER)

    def test_init_container_satisfies_restricted_pod_security(self):
        self.assertIn("allowPrivilegeEscalation=$false", RUNNER)
        self.assertIn("capabilities=@{drop=@('ALL')}", RUNNER)

    def test_successful_patch_is_marked_before_rollout_wait(self):
        patch_marker = RUNNER.index("$scenarioPatchExitCode -ne 0")
        injected_marker = RUNNER.index("$scenarioInjected=$true", patch_marker)
        rollout_marker = RUNNER.index("rollout status deployment/processing", injected_marker)
        self.assertLess(injected_marker, rollout_marker)

    def test_injection_and_restoration_are_preflighted_and_verified(self):
        self.assertIn("--dry-run=server", RUNNER)
        self.assertIn("patch deployment processing", RUNNER)
        self.assertIn("S2_ORIGINAL_DEPLOYMENT_TEMPLATE_RESTORE_NOT_VERIFIED", RUNNER)
        self.assertIn("S2_SAFETY_RESTORE_VERIFIED", RUNNER)
        self.assertIn("rollout status deployment/processing", RUNNER)

    def test_contract_does_not_overclaim_calibration_or_efficacy(self):
        self.assertIn("not claimed as a statistically calibrated production threshold", CONTRACT)
        self.assertIn("One matched pair is feasibility evidence, not statistical proof", CONTRACT)


if __name__ == "__main__":
    unittest.main()
