from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parent
RUNNER = (ROOT / "Run-RBAAC-S6-No-Action-Matched-Pilot-R11B.ps1").read_text(encoding="utf-8")
AUDIT = (ROOT / "audit_no_scale_episode.py").read_text(encoding="utf-8")
CONTRACT = (ROOT / "SCENARIO_CONTRACT_R11B.md").read_text(encoding="utf-8")


class StaticPackageTests(unittest.TestCase):
    def test_frozen_identity_and_light_workload(self):
        self.assertIn("RBAAC_S6_NO_ACTION_NECESSARY_R11B", RUNNER)
        self.assertIn('"RBAAC-S6-NOACTION-$Arm-R11B"', RUNNER)
        self.assertIn("'--work-units','1000'", RUNNER)
        self.assertEqual(RUNNER.count("rate=5; duration="), 3)

    def test_active_gate_is_sustained_compliant_no_scale(self):
        self.assertIn("$latestThree.Count -eq 3", RUNNER)
        self.assertIn("$decisionReady=($sustainedCompliant -and -not $confirmedBreach -and $noScaleState)", RUNNER)
        self.assertIn("currentReplicas -eq 1", RUNNER)
        self.assertIn("desiredReplicas -eq 1", RUNNER)

    def test_no_action_decisions_and_zero_mutations(self):
        self.assertIn("BASELINE_NO_ACTION_SLO_COMPLIANT", RUNNER)
        self.assertIn("NO_ACTION_NECESSARY_SLO_COMPLIANT_NO_SCALE", RUNNER)
        self.assertIn("NO_MUTATION_SLO_COMPLIANT_NO_SCALE", RUNNER)
        self.assertIn("scenario_setup_mutations=0", RUNNER)
        self.assertIn("kubernetes_mutations_by_rbaac=0", RUNNER)

    def test_dedicated_audit_rejects_false_scale_evidence(self):
        self.assertIn("unexpected post-T1 HPA rescale events", AUDIT)
        self.assertIn("unexpected post-T1 processing Pods", AUDIT)
        self.assertIn("HPA did not remain at the 1/5/1/1", AUDIT)
        self.assertIn("expected exactly T0,T1", AUDIT)

    def test_claim_boundary_is_explicit(self):
        self.assertIn("STRUCTURALLY_NOT_APPLICABLE_NO_SCALE_OUT", CONTRACT)
        self.assertIn("not a complete T0–T8 recovery episode", CONTRACT)
        self.assertIn("must not be pooled", CONTRACT)
        self.assertNotIn("resourcequota", RUNNER.lower())
        self.assertNotIn("S5_", RUNNER)


if __name__ == "__main__":
    unittest.main()
