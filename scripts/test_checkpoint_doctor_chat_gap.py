"""chat_release_gap classifier fixtures for checkpoint_doctor; offline, no server/network."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS))
import checkpoint_doctor as doctor


class ChatReleaseGapTest(unittest.TestCase):
    def test_candidate_passed_public_mismatch_is_public_stale(self):
        receipt = {"candidatePassed": True, "publicMatch": False}
        self.assertEqual("PUBLIC_STALE", doctor.chat_release_gap(receipt))

    def test_public_match_true_is_match(self):
        self.assertEqual("MATCH", doctor.chat_release_gap(
            {"candidatePassed": True, "publicMatch": True}))
        self.assertEqual("MATCH", doctor.chat_release_gap({"publicMatch": True}))
        self.assertEqual("MATCH", doctor.chat_release_gap(
            {"candidatePassed": False, "publicMatch": True}))

    def test_absent_fields_are_not_observed(self):
        self.assertEqual("NOT_OBSERVED", doctor.chat_release_gap({}))
        self.assertEqual("NOT_OBSERVED", doctor.chat_release_gap({"cycleId": "c1"}))

    def test_missing_public_match_is_not_a_failure(self):
        self.assertEqual("NOT_OBSERVED", doctor.chat_release_gap({"candidatePassed": True}))
        self.assertEqual("NOT_OBSERVED", doctor.chat_release_gap({"publicMatch": False}))
        self.assertEqual("NOT_OBSERVED", doctor.chat_release_gap(
            {"candidatePassed": False, "publicMatch": False}))

    def test_non_dict_and_non_bool_values_are_not_observed(self):
        for bad in (None, [], "receipt", 5):
            self.assertEqual("NOT_OBSERVED", doctor.chat_release_gap(bad))
        self.assertEqual("NOT_OBSERVED", doctor.chat_release_gap(
            {"candidatePassed": "true", "publicMatch": False}))
        self.assertEqual("NOT_OBSERVED", doctor.chat_release_gap(
            {"candidatePassed": True, "publicMatch": "false"}))

    def test_receipt_input_is_not_mutated(self):
        receipt = {"candidatePassed": True, "publicMatch": False, "extra": 1}
        doctor.chat_release_gap(receipt)
        self.assertEqual({"candidatePassed": True, "publicMatch": False, "extra": 1}, receipt)

    def test_check_complete_ignores_receipts_without_the_fields(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        contract = {"schemaVersion": doctor.CONTINUITY_SCHEMA, "taskId": "fixture-chat-gap",
                    "revision": 1, "instructionRef": "user:fixture", "observedAt": "2026-10-08T11:00:00Z",
                    "goal": "g", "nonGoals": [], "taskStatus": "active", "supersedes": None,
                    "deliverables": [], "remaining": [], "blockers": [], "nextAction": "n",
                    "accessFailures": [], "preferenceEvents": []}
        state = Path(tmp.name) / "state.md"
        state.write_text("continuity: " + json.dumps(contract) + "\n", encoding="utf-8")
        out = doctor.check_continuity(state, latest_ref="user:fixture", expected_revision=1,
                                      complete=True, environment="desktop")
        self.assertEqual([], out["errors"])
        self.assertTrue(out["allowed"])


if __name__ == "__main__":
    unittest.main()
