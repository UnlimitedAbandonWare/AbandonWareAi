"""Synthetic R8 metadata adapter contract; no credential/network fixtures."""
import copy
import json
from pathlib import Path
import unittest
from unittest.mock import patch
import test_engine_preparation as baseline
import engine_preparation as ENGINE


class AdapterTest(unittest.TestCase):
    def setUp(self):
        self.item = baseline.fixture()
        self.report = {"schemaVersion": "awx.engine-session-metadata.v1",
                       "evidence": copy.deepcopy(self.item["evidence"])}

    def decide(self, report):
        with patch("socket.socket", side_effect=AssertionError("network forbidden")), \
             patch("subprocess.run", side_effect=AssertionError("dispatch forbidden")), \
             patch.object(Path, "read_bytes", side_effect=AssertionError("file read forbidden")), \
             patch.object(Path, "read_text", side_effect=AssertionError("file read forbidden")):
            return ENGINE.prepare_session_metadata(
                self.item["request"], report, baseline.NOW,
                lambda _: {"intent": "oauth-check", "verifiedExisting": True,
                           "generation": self.item["request"]["generation"]})["decisions"][0]

    def test_native_status_is_not_validation(self):
        result = self.decide({"status": "valid", "expires_at": baseline.NOW + 3600})
        self.assertEqual((result["state"], result["reason"]), ("UNKNOWN", "proof_missing"))

    def test_native_smoke_is_not_bound_validation(self):
        result = self.decide({"schemaVersion": "awx.chatgpt-oauth-smoke.v1",
                              "status": "pass", "completed": True, "httpStatus": 200,
                              "model": "gpt-6.1-sol"})
        self.assertEqual(result["state"], "UNKNOWN")

    def test_explicit_metadata_stays_metadata_only(self):
        result = self.decide(self.report)
        self.assertEqual(result["state"], "READY")
        self.assertEqual(result["readinessScope"], "SUPPLIED_METADATA_ONLY")
        self.assertEqual(result["runtimeState"], "UNKNOWN")
        self.assertFalse(result["executionAuthorized"])
        self.assertEqual(result["executionStatus"], "NOT_RUN")

    def test_extra_envelope_field_does_not_get_laundered(self):
        self.report["authorization"] = "SYNTHETIC_PRIVATE_MARKER"
        result = self.decide(self.report)
        self.assertEqual(result["state"], "UNKNOWN")
        self.assertNotIn("SYNTHETIC_PRIVATE_MARKER", json.dumps(result))

    def test_extra_evidence_field_keeps_existing_rejection(self):
        self.report["evidence"]["authorization"] = "SYNTHETIC_PRIVATE_MARKER"
        result = self.decide(self.report)
        self.assertEqual(result["reason"], "proof_schema_invalid")
        self.assertNotIn("SYNTHETIC_PRIVATE_MARKER", json.dumps(result))

    def test_wrong_schema_and_missing_report_stay_unknown(self):
        for report in (None, [], {}, {"schemaVersion": "other", "evidence": self.report["evidence"]}):
            with self.subTest(report_type=type(report).__name__):
                self.assertEqual(self.decide(report)["state"], "UNKNOWN")

    def test_binding_mismatch_is_not_rebound_to_request(self):
        self.report["evidence"]["binding"]["model"] = "other_model"
        self.assertEqual(self.decide(self.report)["reason"], "binding_mismatch")

    def test_http_denial_stops_without_retry(self):
        for status in (401, 403, 429):
            with self.subTest(status=status):
                self.report["evidence"]["httpStatus"] = status
                result = self.decide(self.report)
                self.assertEqual((result["state"], result["nextAction"]),
                                 ("BLOCKED", "stop_no_retry"))

    def test_no_current_time_or_validation_is_invented(self):
        self.report["evidence"]["checkedAt"] = baseline.NOW - 301
        self.assertEqual(self.decide(self.report)["reason"], "proof_stale")
        self.report["evidence"]["checkedAt"] = baseline.NOW - 10
        self.report["evidence"]["proofKind"] = "selection_only"
        self.assertEqual(self.decide(self.report)["reason"], "proof_not_validated")

    def test_inputs_are_not_changed(self):
        before = copy.deepcopy((self.item, self.report))
        self.decide(self.report)
        self.assertEqual((self.item, self.report), before)


if __name__ == "__main__":
    unittest.main()
