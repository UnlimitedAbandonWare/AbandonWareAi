import unittest
from unittest.mock import patch
import test_engine_preparation as baseline
from test_engine_preparation import NOW, route

class R3TimeAdviceTest(unittest.TestCase):
    setUp = baseline.PreparationTest.setUp

    def run_item(self):
        with patch("socket.socket", side_effect=AssertionError("no network")), \
             patch("subprocess.run", side_effect=AssertionError("no auth or child")):
            return self.module.prepare_many([self.item], NOW, route)["decisions"][0]

    def test_stale_proof_has_metadata_guidance_not_renewal(self):
        for status in ("valid", "expired", "needs_consent"):
            with self.subTest(status=status):
                self.item["evidence"].update(checkedAt=NOW - 301, status=status)
                got = self.run_item()
                self.assertEqual((got["state"], got["reason"], got["nextAction"]),
                                 ("UNKNOWN", "proof_stale", "collect_current_metadata"))
                self.assertFalse(got["executionAuthorized"])

    def test_future_proof_has_clock_guidance_not_renewal(self):
        for status in ("valid", "expired", "needs_consent"):
            with self.subTest(status=status):
                self.item["evidence"].update(checkedAt=NOW + 1, status=status)
                got = self.run_item()
                self.assertEqual((got["state"], got["reason"], got["nextAction"]),
                                 ("UNKNOWN", "proof_from_future", "check_clock_and_metadata"))
                self.assertEqual(got["runtimeState"], "UNKNOWN")
                self.assertEqual(got["executionStatus"], "NOT_RUN")

    def test_freshness_boundary_accepts_exactly_300_seconds(self):
        for age in (0, 299, 300):
            with self.subTest(age=age):
                self.item["evidence"]["checkedAt"] = NOW - age
                self.assertEqual(self.run_item()["state"], "READY")

    def test_expiry_buffer_boundary_requires_more_than_30_seconds(self):
        for remaining, expected in ((-1, "EXPIRED"), (0, "EXPIRED"),
                                    (30, "EXPIRED"), (31, "READY")):
            with self.subTest(remaining=remaining):
                self.item["evidence"]["expiresAt"] = NOW + remaining
                got = self.run_item()
                self.assertEqual(got["state"], expected)
                self.assertEqual(got["nextAction"], "await_authorized_renewal"
                                 if expected == "EXPIRED" else "reuse_existing_session")

    def test_fresh_explicit_expiry_keeps_authorized_renewal_advice(self):
        self.item["evidence"]["status"] = "expired"
        got = self.run_item()
        self.assertEqual((got["state"], got["nextAction"]),
                         ("EXPIRED", "await_authorized_renewal"))
        self.assertFalse(got["executionAuthorized"])
