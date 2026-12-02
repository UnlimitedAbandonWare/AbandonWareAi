"""R1 human guidance must not turn supplied metadata into runtime proof."""
import copy
import importlib
import json
import unittest

from test_engine_preparation import NOW, fixture, route


class R1SummaryTest(unittest.TestCase):
    def setUp(self):
        self.engine = importlib.import_module("engine_preparation")

    def decision(self, item):
        return self.engine.prepare_many([item], NOW, route)["decisions"][0]

    def test_ready_guidance_separates_metadata_from_runtime_and_permission(self):
        got = self.decision(fixture())
        self.assertEqual(got["state"], "READY")
        self.assertIn("userSummary", got)
        self.assertIn("입력된 준비 정보", got["userSummary"])
        self.assertIn("실제 연결 미확인", got["userSummary"])
        self.assertIn("실행 승인 아님", got["userSummary"])
        self.assertEqual(got["runtimeState"], "UNKNOWN")
        self.assertIs(got["executionAuthorized"], False)
        self.assertEqual(got["executionStatus"], "NOT_RUN")

    def test_missing_evidence_cannot_be_ready_or_check_a_route(self):
        item = fixture()
        item["evidence"] = None
        def must_not_check_route(_):
            raise AssertionError("no proof: do not consult installation metadata")
        got = self.engine.prepare_many([item], NOW, must_not_check_route)["decisions"][0]
        self.assertEqual((got["state"], got["reason"]), ("UNKNOWN", "proof_missing"))
        self.assertIn("userSummary", got)
        self.assertIn("근거 확인 필요", got["userSummary"])

    def test_nonready_guidance_explains_the_next_safe_step(self):
        cases = [("expired", "EXPIRED", "갱신"),
                 ("needs_consent", "NEEDS_CONSENT", "동의"),
                 ("blocked", "BLOCKED", "재시도 중단"),
                 ("unknown", "UNKNOWN", "근거 확인 필요")]
        for status, state, guidance in cases:
            with self.subTest(status=status):
                item = fixture()
                item["evidence"]["status"] = status
                got = self.decision(item)
                self.assertEqual(got["state"], state)
                self.assertIn("userSummary", got)
                self.assertIn(guidance, got["userSummary"])
                self.assertLessEqual(len(got["userSummary"]), 64)
                self.assertIs(got["executionAuthorized"], False)

    def test_summary_is_bounded_and_does_not_echo_caller_metadata(self):
        item = fixture()
        item["request"]["provider"] = "SYNTHETIC_PRIVATE_PROVIDER"
        item["evidence"]["binding"] = copy.deepcopy(item["request"])
        got = self.decision(item)
        self.assertIn("userSummary", got)
        self.assertLessEqual(len(got["userSummary"]), 64)
        self.assertNotIn("SYNTHETIC_PRIVATE_PROVIDER", json.dumps(got))
        self.assertNotIn(item["request"]["account"], json.dumps(got))


if __name__ == "__main__":
    unittest.main()
