"""R2 consumer boundaries; the existing author29 and independent17 stay intact."""
import importlib.util
from pathlib import Path
import unittest

SPEC = importlib.util.spec_from_file_location(
    "unchanged_author_helpers", Path(__file__).with_name("test_agent_work_pipeline_wait_handoff.py"))
H = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(H)


class DoneStateBoundaries(unittest.TestCase):
    def test_rejected_handoff_done_also_rejects_transitive_done_claim(self):
        packet = H.journal_packet()
        packet["completionStages"]["independentAcceptance"]["status"] = "NOT_RUN"
        plan = [H.handoff_phase(), H.phase("downstream", ["apply"]),
                H.phase("final", ["downstream"]), H.phase("free")]
        code, out = H.run_update(plan, H.state(), done=["apply", "downstream"], packet=packet)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["readyPhaseIds"], ["free"])
        self.assertEqual(out["ignoredDonePhaseIds"], ["apply", "downstream"])
        self.assertEqual(out["effectiveDone"], [])
        self.assertEqual(out["phaseStates"]["apply"]["reason"], "review-or-checks-incomplete")
        self.assertEqual(out["phaseStates"]["downstream"]["reason"], "dependency-incomplete")

    def test_done_does_not_hide_invalid_dependency_evidence(self):
        code, out = H.run_update([H.phase("bad", ["missing"]), H.phase("free")],
                                  H.state(), done=["bad"])
        self.assertEqual(code, 0, out)
        self.assertEqual(out["readyPhaseIds"], ["free"])
        self.assertEqual(out["ignoredDonePhaseIds"], ["bad"])
        self.assertEqual(out["phaseStates"]["bad"]["reason"], "dependency-unknown")

    def test_valid_done_handoff_remains_plan_only_and_preserves_next_selection(self):
        code, out = H.run_update([H.handoff_phase(), H.phase("downstream", ["apply"])],
                                  H.state(), done=["apply"], packet=H.journal_packet())
        self.assertEqual(code, 0, out)
        self.assertEqual(out["effectiveDone"], ["apply"])
        self.assertEqual(out["ignoredDonePhaseIds"], [])
        self.assertEqual(out["nextPhase"]["id"], "downstream")
        self.assertEqual(out["completeBasis"], "plan-only")
        self.assertFalse(out["implementationComplete"])
        self.assertEqual(out["completionStages"]["sourceApplication"]["status"], "NOT_RUN")
        self.assertEqual(out["completionStages"]["runtimeVerification"]["status"], "NOT_RUN")
        self.assertEqual(out["handoffExecution"], "NOT_RUN")

    def test_done_cannot_hide_derived_source_binding_conflict(self):
        packet = H.journal_packet()
        packet["sourceCloseEvidence"]["files"][0]["postimageSha256"] = "b" * 64
        code, out = H.run_update([H.handoff_phase(), H.phase("downstream", ["apply"]), H.phase("free")],
                                  H.state(), done=["apply"], packet=packet)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["readyPhaseIds"], ["free"])
        self.assertEqual(out["ignoredDonePhaseIds"], ["apply"])
        self.assertEqual(out["phaseStates"]["apply"]["reason"], "source-binding-mismatch")


if __name__ == "__main__":
    unittest.main()
