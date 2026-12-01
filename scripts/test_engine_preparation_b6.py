"""B6 contract: supplied metadata and native report never become auth proof."""
import copy
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import engine_preparation as engine

NOW = 1800000000
OBSERVATIONS = []
MARKER = "SYNTHETIC_B6_PRIVATE_MARKER"


def fixture():
    binding = {"tool": "oauth-check", "provider": "chatgpt_oauth",
               "account": "a" * 64, "session": "b" * 64,
               "generation": "c" * 64, "scopes": ["resource.invoke"],
               "model": "gpt-6.1-sol", "mode": "chat"}
    return binding, {"schemaVersion": "awx.engine-session-metadata.v1", "evidence": {
        "binding": copy.deepcopy(binding), "status": "valid",
        "proofKind": "session_validated", "checkedAt": NOW - 10,
        "expiresAt": NOW + 3600, "httpStatus": None}}


def native_smoke():
    # Existing cmd_test_smoke schema. No tokens/account stores/provider calls.
    return {"schemaVersion": "awx.chatgpt-oauth-smoke.v1", "status": "pass",
            "ranAtUtc": "2027-01-15T08:00:00+00:00", "model": "gpt-6.1-sol",
            "httpStatus": 200, "completed": True, "eventCount": 3,
            "eventTypesSeen": ["response.completed"],
            "terminalType": "response.completed", "usage": {},
            "outputTextChars": 80, "outputTextPreview": MARKER}


class B6ReadinessBoundaryTest(unittest.TestCase):
    def call(self, report, request=None):
        binding = fixture()[0] if request is None else request
        before = copy.deepcopy((binding, report))
        with patch("socket.socket", side_effect=AssertionError("no network")), \
             patch("subprocess.run", side_effect=AssertionError("no dispatch")), \
             patch.object(Path, "read_bytes", side_effect=AssertionError("no data read")), \
             patch.object(Path, "read_text", side_effect=AssertionError("no data read")):
            got = engine.prepare_session_metadata(binding, report, NOW,
                lambda _: {"intent": "oauth-check", "verifiedExisting": True,
                           "generation": "c" * 64})
        self.assertEqual((binding, report), before)
        self.assertNotIn(MARKER, json.dumps(got))
        OBSERVATIONS.append(got)
        return got

    def assert_untrusted(self, got):
        decision = got["decisions"][0]
        self.assertEqual(decision["authenticationState"], "UNKNOWN")
        self.assertEqual(decision["nativeValidationStatus"], "NOT_OBSERVED")
        self.assertEqual(decision["runtimeState"], "UNKNOWN")
        self.assertFalse(decision["executionAuthorized"])
        self.assertEqual(decision["executionStatus"], "NOT_RUN")
        self.assertEqual(got["proofProvenance"], "CALLER_SUPPLIED")

    def test_metadata_ready_explicitly_has_no_native_auth_validation(self):
        got = self.call(fixture()[1])
        self.assertEqual(got["decisions"][0]["state"], "READY")
        self.assert_untrusted(got)
        self.assertNotIn("nativeReceiptObservation", got)

    def test_native_smoke_is_classified_without_promoting_it(self):
        got = self.call(native_smoke())
        self.assertEqual(got["decisions"][0]["state"], "UNKNOWN")
        self.assert_untrusted(got)
        self.assertEqual(got["nativeReceiptObservation"], {
            "schemaVersion": "awx.chatgpt-oauth-smoke.v1",
            "provenance": "CALLER_SUPPLIED_UNVERIFIED",
            "verificationScope": "UNBOUND_NATIVE_SMOKE_REPORT_ONLY",
            "bindingStatus": "NOT_ESTABLISHED", "validationStatus": "NOT_RUN"})

    def test_native_denials_stop_without_auth_or_retry(self):
        for code in (401, 403, 429):
            with self.subTest(httpStatus=code):
                report = native_smoke()
                report["httpStatus"] = code
                got = self.call(report)
                self.assert_untrusted(got)
                decision = got["decisions"][0]
                self.assertEqual((decision["state"], decision["nextAction"]),
                                 ("BLOCKED", "stop_no_retry"))

    def test_native_model_time_success_and_forged_trust_cannot_bind_request(self):
        for field, value in (("model", "other-model"), ("ranAtUtc", "1900-01-01"),
                             ("ranAtUtc", "2999-01-01"), ("completed", True),
                             ("proofProvenance", "TRUSTED_AUTH"),
                             ("executionAuthorized", True), ("status", "READY")):
            with self.subTest(field=field, value=value):
                report = native_smoke()
                report[field] = value
                got = self.call(report)
                self.assertEqual(got["decisions"][0]["state"], "UNKNOWN")
                self.assert_untrusted(got)

    def test_all_wrong_metadata_bindings_remain_unknown(self):
        for field, value in (("account", "d" * 64), ("session", "d" * 64),
                             ("generation", "d" * 64), ("model", "other-model"),
                             ("scopes", ["other.scope"])):
            with self.subTest(field=field):
                report = fixture()[1]
                report["evidence"]["binding"][field] = value
                got = self.call(report)
                self.assertEqual(got["decisions"][0]["reason"], "binding_mismatch")
                self.assert_untrusted(got)

    def test_future_stale_and_missing_proof_remain_untrusted(self):
        for checked in (NOW + 1, NOW - 301):
            report = fixture()[1]
            report["evidence"]["checkedAt"] = checked
            got = self.call(report)
            self.assertEqual(got["decisions"][0]["state"], "UNKNOWN")
            self.assert_untrusted(got)
        self.assert_untrusted(self.call(None))

    def test_native_fields_are_never_copied_or_parsed_as_credentials(self):
        report = native_smoke()
        report.update({"binding": fixture()[0], "evidence": fixture()[1]["evidence"],
                       "authorization": MARKER, "credentialPath": MARKER})
        got = self.call(report)
        self.assert_untrusted(got)
        self.assertEqual(len(got["nativeReceiptObservation"]), 5)

    def test_denial_status_must_be_an_exact_integer(self):
        for code in ("401", True, None, [401], {"code": 403}):
            with self.subTest(httpStatus=code):
                report = native_smoke()
                report["httpStatus"] = code
                got = self.call(report)
                self.assertEqual(got["decisions"][0]["state"], "UNKNOWN")
                self.assert_untrusted(got)

    def test_unrecognized_report_does_not_claim_a_native_receipt(self):
        for report in (None, {}, [], {"schemaVersion": "unknown", "status": "pass"},
                       {"status": "valid", "expires_at": NOW + 3600}):
            with self.subTest(report=report):
                got = self.call(report)
                self.assert_untrusted(got)
                self.assertNotIn("nativeReceiptObservation", got)

    def test_dry_run_keeps_same_authentication_boundary(self):
        binding, report = fixture()
        got = engine.prepare_dispatch_dry_run(
            [{"request": binding, "evidence": report["evidence"]}], NOW,
            lambda _: {"intent": "oauth-check", "verifiedExisting": True,
                       "generation": "c" * 64})
        self.assert_untrusted(got)
        self.assertEqual(got["dispatchDryRun"]["nonDispatchIndices"], [0])


if __name__ == "__main__":
    unittest.main(verbosity=2)
