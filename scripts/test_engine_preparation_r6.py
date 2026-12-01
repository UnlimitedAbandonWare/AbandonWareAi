"""R6 additive guidance contract; synthetic metadata only."""
import copy
import io
import json
import sys
import unittest
from unittest.mock import patch

import engine_preparation as engine
from test_engine_preparation import NOW, fixture, route


class GuidanceTest(unittest.TestCase):
    def decision(self, status="valid", missing=False, lookup=route):
        item = fixture()
        item["evidence"]["status"] = status
        if missing:
            item["evidence"] = None
        with patch("socket.socket", side_effect=AssertionError("no network")), \
             patch("subprocess.run", side_effect=AssertionError("no dispatch")):
            return engine.prepare_many([item], NOW, lookup)["decisions"][0]

    def test_every_state_has_plain_korean_guidance_and_advisory_code(self):
        cases = [("valid", False, "READY", 0, "메타데이터"),
                 ("expired", False, "EXPIRED", 4, "갱신"),
                 ("needs_consent", False, "NEEDS_CONSENT", 5, "동의"),
                 ("blocked", False, "BLOCKED", 6, "재시도하지"),
                 ("valid", True, "UNKNOWN", 3, "메타데이터")]
        for status, missing, state, code, word in cases:
            with self.subTest(state=state):
                got = self.decision(status, missing)
                self.assertEqual(got["state"], state)
                self.assertNotIn("suggestedExitCode", got)
                self.assertIn(word, got["nextActionKo"])
                self.assertFalse(got["executionAuthorized"])
                self.assertEqual(got["executionStatus"], "NOT_RUN")
                self.assertEqual(got["runtimeState"], "UNKNOWN")

    def test_ready_guidance_cannot_claim_authentication_or_permission(self):
        got = self.decision()
        self.assertIn("인증 성공이나 실행 허가가 아닙니다", got["nextActionKo"])

    def test_blocked_route_guidance_preserves_the_existing_action(self):
        got = self.decision(lookup=lambda _: {**route(), "verifiedExisting": False})
        self.assertEqual(got["nextAction"], "repair_existing_route")
        self.assertIn("경로", got["nextActionKo"])
        self.assertIn("복구", got["nextActionKo"])
        self.assertNotIn("suggestedExitCode", got)

    def test_denied_http_guidance_keeps_stop_without_retry(self):
        for status in [401, 403, 429]:
            with self.subTest(status=status):
                item = fixture()
                item["evidence"]["httpStatus"] = status
                got = engine.prepare_many([item], NOW, route)["decisions"][0]
                self.assertEqual(got["nextAction"], "stop_no_retry")
                self.assertIn("재시도하지", got["nextActionKo"])
                self.assertNotIn("suggestedExitCode", got)

    def test_cli_exit_codes_stay_compatible_with_all_states(self):
        for status, expected in [("valid", 0), ("expired", 3),
                                 ("needs_consent", 3), ("blocked", 3), ("unknown", 3)]:
            with self.subTest(status=status):
                item = fixture()
                item["evidence"]["status"] = status
                with patch.object(engine.dot_tool_pick, "pick", return_value=route()), \
                     patch.object(sys, "stdin", io.StringIO(json.dumps({"items": [item]}))), \
                     patch.object(sys, "stdout", new_callable=io.StringIO):
                    self.assertEqual(engine.main(["--now", str(NOW)]), expected)

    def test_invalid_input_advice_does_not_change_exit_two_or_echo(self):
        marker = "SYNTHETIC_PRIVATE_MARKER"
        with patch.object(sys, "stdin", io.StringIO(marker)), \
             patch.object(sys, "stdout", new_callable=io.StringIO) as out:
            code = engine.main([])
        self.assertEqual(code, 2)
        got = json.loads(out.getvalue())
        self.assertNotIn("suggestedExitCode", got)
        self.assertIn("메타데이터", got["nextActionKo"])
        self.assertNotIn(marker, out.getvalue())


if __name__ == "__main__":
    unittest.main()
