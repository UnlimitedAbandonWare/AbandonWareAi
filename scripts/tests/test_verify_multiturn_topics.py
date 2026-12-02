#!/usr/bin/env python3
"""Unit tests for scripts/verify_multiturn_topics.py."""
from __future__ import annotations

import pathlib
import sys
import unittest

SCRIPTS = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SCRIPTS))
import verify_multiturn_topics as vmt  # noqa: E402


class VerifyMultiTurnTopicsTest(unittest.TestCase):
    def test_tokens_cannot_hide_an_empty_final(self):
        extract = vmt.extract_turn(
            'event: session\ndata: {"sessionId":42}\n\n'
            'event: token\ndata: {"data":"REQUIRES_NEW starts a new transaction."}\n\n'
            'event: final\ndata: {"data":"","sessionId":42}\n\n'
        )
        self.assertIn("empty_body", vmt.judge_turn(extract, vmt.TOPICS[1], 1)["reasons"])

    def test_error_event_without_text_is_still_an_error(self):
        extract = vmt.extract_turn('event: error\ndata: {"code":"provider_unavailable"}\n\n')
        self.assertIn("sse_error_events", vmt.judge_turn(extract, vmt.TOPICS[1], 1)["reasons"])

    def test_error_header_cannot_be_overridden_by_final_payload(self):
        extract = vmt.extract_turn('event: error\ndata: {"type":"final",'
                                   '"data":"Propagation REQUIRED","sessionId":42}\n\n')
        reasons = vmt.judge_turn(extract, vmt.TOPICS[1], 1)["reasons"]
        self.assertIn("sse_error_events", reasons)
        self.assertIn("no_final_event", reasons)

    def test_second_terminal_event_fails_the_turn(self):
        raw = vmt.mock_sse("Propagation REQUIRED", 42) + 'event: done\ndata: {}\n\n'
        reasons = vmt.judge_turn(vmt.extract_turn(raw), vmt.TOPICS[1], 1)["reasons"]
        self.assertIn("extra_terminal_events", reasons)

    def test_cut_off_event_header_fails_even_when_previous_final_exists(self):
        raw = vmt.mock_sse("Propagation REQUIRED", 42) + 'event: token\n'
        reasons = vmt.judge_turn(vmt.extract_turn(raw), vmt.TOPICS[1], 1)["reasons"]
        self.assertIn("truncated_events", reasons)

    def test_final_metadata_cannot_fill_its_empty_data_field(self):
        extract = vmt.extract_turn(
            'event: final\ndata: {"data":"","message":"Propagation REQUIRED",'
            '"sessionId":42}\n\n'
        )
        self.assertIn("empty_body", vmt.judge_turn(extract, vmt.TOPICS[1], 1)["reasons"])

    def test_nonempty_partial_generation_is_not_a_completed_turn(self):
        extract = vmt.extract_turn(
            'event: final\ndata: {"data":"Propagation REQUIRED","sessionId":42,'
            '"generationTermination":{"status":"incomplete","partial":true}}\n\n'
        )
        self.assertIn("generation_terminated", vmt.judge_turn(extract, vmt.TOPICS[1], 1)["reasons"])

    def test_conflicting_session_and_final_events_are_rejected(self):
        extract = vmt.extract_turn(
            'event: session\ndata: {"sessionId":41}\n\n'
            'event: final\ndata: {"data":"Propagation REQUIRED","sessionId":42}\n\n'
        )
        self.assertIn("session_conflict", vmt.judge_turn(extract, vmt.TOPICS[1], 1)["reasons"])

    def test_new_session_on_follow_up_fails_the_scenario(self):
        transport = vmt.MockTransport()
        send = transport.send

        def split_session(topic, turn_index, message, session_id):
            result = send(topic, turn_index, message, session_id)
            if turn_index == 1:
                result["sse"] = vmt.mock_sse(topic["mockAnswers"][turn_index], 43)
            return result

        transport.send = split_session
        report = vmt.run_all(transport, topics=[vmt.TOPICS[1]], mode="mock")
        self.assertIn("session_changed", report["scenarios"][0]["turns"][1]["reasons"])
        self.assertEqual(transport.requests[2]["sessionId"], 42)

    def test_spring_season_is_not_transaction_propagation(self):
        extract = vmt.extract_turn(vmt.mock_sse("Spring is a season with warmer weather.", 42))
        self.assertIn("topic_drift", vmt.judge_turn(extract, vmt.TOPICS[1], 1)["reasons"])

    def test_mock_all_four_topics_pass(self):
        transport = vmt.MockTransport()
        report = vmt.run_all(transport, mode="mock")
        self.assertEqual(report["status"], "PASS")
        self.assertEqual(report["scenarioCount"], 4)
        self.assertEqual(report["passCount"], 4)
        self.assertEqual(report["failedTurns"], 0)
        self.assertEqual(len(transport.requests), 12)
        # Turn 2 and Turn 3 must receive the sessionId emitted on Turn 1.
        self.assertIsNone(transport.requests[0]["sessionId"])
        self.assertEqual(transport.requests[1]["sessionId"], 42)
        self.assertEqual(transport.requests[2]["sessionId"], 42)

    def test_detects_turn2_blank_sentinel_failure(self):
        transport = vmt.MockTransport(answers={
            "genshin-vesna": [
                "베스나는 바람 원소 한손검 캐릭터입니다.",
                "응답 본문을 확보하지 못했습니다. 잠시 후 다시 시도해 주세요.",
                "베스나의 무기는 원소 마스터리와 팀 편성을 고려해 고릅니다.",
            ]
        })
        report = vmt.run_all(transport, topics=[vmt.TOPICS[0]], mode="mock")
        self.assertEqual(report["status"], "FAIL")
        t2 = report["scenarios"][0]["turns"][1]
        self.assertEqual(t2["status"], "FAIL")
        self.assertIn("sentinel_body", t2["reasons"])

    def test_detects_turn2_topic_drift(self):
        transport = vmt.MockTransport(answers={
            "spring-tx": [
                "@Transactional은 프록시가 트랜잭션을 열고 닫습니다.",
                "오늘 서울 날씨는 맑고 기온은 15도입니다.",
                "@Transactional rollbackFor는 예외 롤백 지정 옵션입니다.",
            ]
        })
        report = vmt.run_all(transport, topics=[vmt.TOPICS[1]], mode="mock")
        self.assertEqual(report["status"], "FAIL")
        t2 = report["scenarios"][0]["turns"][1]
        self.assertEqual(t2["status"], "FAIL")
        self.assertIn("topic_drift", t2["reasons"])


if __name__ == "__main__":
    unittest.main()
