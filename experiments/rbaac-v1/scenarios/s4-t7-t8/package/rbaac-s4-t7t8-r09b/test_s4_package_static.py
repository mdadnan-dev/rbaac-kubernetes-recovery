from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parent
RUNNER = (ROOT / "Run-RBAAC-S4-T7T8-Matched-Pilot.ps1").read_text(encoding="utf-8")
CONTRACT = (ROOT / "SCENARIO_CONTRACT_R09.md").read_text(encoding="utf-8")


class StaticPackageTests(unittest.TestCase):
    def test_frozen_identity_and_pressure(self):
        self.assertIn("RBAAC_S4_T7T8_QUEUE_AWARE_STABILIZATION_R09B", RUNNER)
        self.assertIn("'--work-units','50000'", RUNNER)
        self.assertIn("StabilizationBudgetSeconds = 30", RUNNER)

    def test_queue_evidence_is_recorded(self):
        for value in (
            "backlog_proxy", "throughput_last_15s_rps",
            "latest_post_t7_p95_ms", "latest_post_t7_p95_complete",
            "consecutive_pressure_polls", "pressure_polls_required",
        ):
            self.assertIn(value, RUNNER)

    def test_incomplete_p95_is_diagnostic_only(self):
        self.assertIn("PROVISIONAL_P95_DIAGNOSTIC_ONLY=TRUE", RUNNER)
        self.assertIn("$sloRows=@($allSloRows | Where-Object {$_.complete_asof -eq $true})", RUNNER)
        self.assertIn("$twoPressurePolls", RUNNER)
        self.assertIn("incomplete-window p95 is provisional diagnostic evidence only", CONTRACT)
        self.assertIn("$completeSloViolation", RUNNER)
        self.assertIn("$backlogThreshold", RUNNER)

    def test_negative_gate_retains_diagnostics(self):
        self.assertIn("$lastQueueEvidence", RUNNER)
        self.assertIn("$lastPreState", RUNNER)
        self.assertIn("confirmed_online_breach=$lastConfirmedBreach", RUNNER)
        self.assertIn("complete_slo_violation=$lastCompleteSloViolation", RUNNER)

    def test_distinct_matched_actions(self):
        self.assertIn("COUNTERFACTUAL_ELIGIBLE_NO_MUTATION", RUNNER)
        self.assertIn("ACTION_EXECUTED_QUEUE_AWARE_BOUNDED_CAPACITY_BURST", RUNNER)
        self.assertIn("PROVISIONAL_BOUNDED_PROCESSING_CAPACITY_BURST", RUNNER)

    def test_preflight_restoration_and_full_coverage(self):
        self.assertGreaterEqual(RUNNER.count("--dry-run=server"), 2)
        self.assertIn("S4_CAPACITY_BURST_RESTORED=TRUE", RUNNER)
        self.assertIn("S4_SAFETY_RESTORE_VERIFIED=TRUE", RUNNER)
        self.assertIn("'--max-seconds','720'", RUNNER)
        self.assertIn("ONLINE_T0_T8_INCOMPLETE", RUNNER)

    def test_claim_is_limited(self):
        self.assertIn("not an application concurrency or queue-management control", CONTRACT)
        self.assertIn("confirmatory replication is still required", CONTRACT)


if __name__ == "__main__":
    unittest.main()
