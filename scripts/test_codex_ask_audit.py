import io
import json
import os
import unittest
from contextlib import redirect_stdout

# [WHY 2026-10-25] `python -m unittest <path>` loads this file as a
# [WHY 2026-10-25] namespace-package member, so neither the checkout root nor
# [WHY 2026-10-25] scripts/ lands on sys.path; insert both so `scripts.*` and
# [WHY 2026-10-25] sibling imports resolve under every documented invocation.
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from codex_ask_audit import (
    find_rollouts, main, redact, scan_free_text, scan_rollout, summarize)

FIXTURE = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                       "fixtures", "codex_ask", "ask_cards_sample.jsonl")


class CodexAskAuditTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.cards = scan_rollout(FIXTURE)

    def test_card_count_from_fixture(self):
        # fixture has 7 function_call cards; event_msg duplicate must be ignored
        self.assertEqual(7, len(self.cards))

    def test_verdicts_and_rules_attached(self):
        by_call = {c["call_id"]: c for c in self.cards}
        self.assertEqual("AUTO", by_call["call_FIXRESTART1"]["verdict"])
        self.assertEqual("AUTO", by_call["call_FIXSCOPE02"]["verdict"])
        self.assertEqual("AUTO", by_call["call_FIXGUARD03"]["verdict"])
        self.assertEqual("AUTO", by_call["call_FIXXCHAT04"]["verdict"])
        self.assertEqual("AUTO", by_call["call_FIXSYNTH06"]["verdict"])
        self.assertEqual("ASK_ONCE", by_call["call_FIXAUTH005"]["verdict"])
        rules = {q["rule"] for q in
                 by_call["call_FIXXCHAT04"]["questions"]}
        self.assertIn("D21", rules)

    def test_wait_minutes_and_no_reply(self):
        by_call = {c["call_id"]: c for c in self.cards}
        self.assertAlmostEqual(42.0, by_call["call_FIXRESTART1"]["wait_min"])
        self.assertAlmostEqual(30.0, by_call["call_FIXSCOPE02"]["wait_min"])
        self.assertTrue(by_call["call_FIXRESTART1"]["replied"])
        # Strict questionItemId correlation: the plain "계속 진행해 주세요"
        # user turn after call_FIXGUARD03 is not a structured card reply.
        for cid in ("call_FIXGUARD03", "call_FIXXCHAT04", "call_FIXAUTH005",
                    "call_FIXSYNTH06", "call_FIXSECRET7"):
            self.assertIsNone(by_call[cid]["wait_min"], cid)
            self.assertFalse(by_call[cid]["replied"], cid)

    def test_summary_counts(self):
        s = summarize(self.cards)
        self.assertEqual(7, s["cards"])
        self.assertEqual(6, s["avoidable"])
        self.assertEqual(1, s["ask_once"])
        self.assertEqual(5, s["no_reply"])
        self.assertEqual(2, s["replied"])
        self.assertAlmostEqual(36.0, s["avg_wait_min"], places=1)

    def test_redaction(self):
        self.assertEqual("[REDACTED]",
                         redact("api_key=ABCDEF1234567890"))
        self.assertNotIn("ABCDEF1234567890", redact("key sk-abcdef123456"))
        for c in self.cards:
            for q in c["questions"]:
                self.assertNotIn("ABCDEF1234567890", q["title"])
        secret_card = [c for c in self.cards
                       if c["call_id"] == "call_FIXSECRET7"][0]
        self.assertIn("[REDACTED]", secret_card["questions"][0]["title"])

    def test_main_rollout_json(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = main(["--rollout", FIXTURE, "--json"])
        self.assertEqual(0, code)
        out = json.loads(buf.getvalue())
        self.assertEqual(7, out["summary"]["cards"])
        self.assertEqual(6, out["summary"]["avoidable"])

    def test_find_rollouts_scoped_dir(self):
        # point --sessions-dir at a temp dir holding the fixture copy
        import shutil
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            sub = os.path.join(td, "2026", "10", "02")
            os.makedirs(sub)
            shutil.copy(FIXTURE, os.path.join(sub, "rollout-fixture.jsonl"))
            found = find_rollouts(3, sessions_dir=td)
            self.assertEqual(1, len(found))


def _response_payload(payload, timestamp):
    return {"type": "response_item", "timestamp": timestamp,
            "payload": payload}


def _input_call(call_id, timestamp):
    return _response_payload({
        "type": "function_call", "id": "fc_" + call_id[-6:],
        "name": "request_user_input_async",
        "arguments": json.dumps({"questions": [{
            "title": "테스트 URL을 알려주세요.",
            "options": ["계속", "보류"]}]}),
        "call_id": call_id}, timestamp)


def _user_text_message(text, timestamp):
    return _response_payload({
        "type": "message", "id": "msg_u", "role": "user",
        "content": [{"type": "input_text", "text": text}]}, timestamp)


def _question_reply_message(call_id, timestamp):
    item_id = json.dumps(["request_user_input_async", call_id, 0],
                         separators=(",", ":"))
    body = json.dumps([{"questionItemId": item_id,
                        "question": "테스트 URL을 알려주세요.",
                        "answer": "계속"}], ensure_ascii=False)
    return _user_text_message(
        "<send_user_message_question_reply>\n" + body +
        "\n</send_user_message_question_reply>", timestamp)


def _question_reply_event(call_id, timestamp):
    response = _question_reply_message(call_id, timestamp)
    text = response["payload"]["content"][0]["text"]
    return {"type": "event_msg", "timestamp": timestamp,
            "payload": {"type": "item_completed", "item": {
                "type": "UserMessage",
                "content": [{"type": "text", "text": text}]}}}


def _write_rows(path, rows):
    with open(path, "w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")


class CodexAskAsyncCorrelationTest(unittest.TestCase):

    def _named_rollout(self, td, session_id):
        return os.path.join(
            td, "rollout-2026-12-08T09-58-23-%s.jsonl" % session_id)

    def test_r25328_async_replies_strict_questionitemid_correlation(self):
        import tempfile
        session_id = "01a25328-a8b2-73e2-955c-84695600d4bd"
        c1 = "call_7710f5f509174bbf9ff7829d6816f6a7"
        c2 = "call_d0d4c8b9558a4eea8afcf9df75b3a413"
        c3 = "call_25a7181a4e354beca77b9047b84b3e9b"
        rows = [
            _input_call(c1, "2026-12-08T02:24:36Z"),
            _question_reply_message(c1, "2026-12-08T02:26:10Z"),
            _input_call(c2, "2026-12-08T02:32:23Z"),
            _question_reply_message(c2, "2026-12-08T02:44:03Z"),
            _input_call(c3, "2026-12-08T02:44:15Z"),
            _question_reply_event(c3, "2026-12-08T02:44:22Z"),
        ]
        with tempfile.TemporaryDirectory() as td:
            path = self._named_rollout(td, session_id)
            _write_rows(path, rows)
            cards = scan_rollout(path)
        self.assertEqual(3, len(cards))
        self.assertEqual(session_id, cards[0]["session"])
        waits = {c["call_id"]: c["wait_min"] for c in cards}
        self.assertAlmostEqual(1.6, waits[c1], places=1)
        self.assertAlmostEqual(11.7, waits[c2], places=1)
        self.assertAlmostEqual(0.1, waits[c3], places=1)
        for card in cards:
            self.assertTrue(card["replied"])
            self.assertEqual("questionItemId", card["reply_kind"])
        summary = summarize(cards)
        self.assertEqual(3, summary["strict_replies"])
        self.assertAlmostEqual(4.5, summary["avg_strict_wait_min"], places=1)

    def test_r2417d_non_reply_next_turn_gap_is_not_wait(self):
        import tempfile
        session_id = "01a2417d-8786-70e2-969c-83b0564aefa9"
        call_id = "call_4c30579f871e45be9395a3d83acf669f"
        rows = [
            _input_call(call_id, "2026-12-04T17:08:37Z"),
            {"type": "event_msg", "timestamp": "2026-12-04T17:37:40Z",
             "payload": {"type": "task_complete"}},
            _user_text_message("다음 턴 지시", "2026-12-04T19:02:13Z"),
        ]
        with tempfile.TemporaryDirectory() as td:
            path = self._named_rollout(td, session_id)
            _write_rows(path, rows)
            cards = scan_rollout(path)
        self.assertEqual(1, len(cards))
        card = cards[0]
        self.assertFalse(card["replied"])
        self.assertIsNone(card["wait_min"])
        self.assertAlmostEqual(84.5, card["idle_gap_min"], places=1)
        summary = summarize(cards)
        self.assertEqual(0, summary["replied"])
        self.assertEqual(1, summary["no_reply"])
        self.assertEqual(1, summary["idle_gaps"])
        self.assertAlmostEqual(84.5, summary["avg_idle_gap_min"], places=1)


class CodexAskFreeTextTest(unittest.TestCase):
    """자유 문장 질문 스캔 — 카드를 거치지 않는 어시스턴트 메시지의
    URL·계정 요구도 분류기에 태워 AUTO면 AVOIDABLE_ASK_FREE_TEXT로 센다.
    (2026-10-07 rollout-…18-27-17 사례 2 재현)"""

    CASE2_LIKE = ("진행 중입니다. 정상 관리자 로그인과 보호 URL 차단을 검증할 "
                  "기존 테스트 환경 URL이 있으면 알려주세요. 관리자 "
                  "비밀번호는 채팅에 보내지 말고 해당 브라우저에서 직접 "
                  "입력해 주세요.")

    def _write_rollout(self, payloads):
        import tempfile
        fd, path = tempfile.mkstemp(suffix=".jsonl")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            for p in payloads:
                f.write(json.dumps(
                    {"type": "response_item",
                     "timestamp": "2026-10-07T18:30:00Z",
                     "payload": p}, ensure_ascii=False) + "\n")
        return path

    def _assistant_msg(self, text, phase="final_answer"):
        return {"type": "message", "role": "assistant", "phase": phase,
                "content": [{"type": "output_text", "text": text}]}

    def test_free_text_admin_url_ask_flagged_avoidable(self):
        path = self._write_rollout([self._assistant_msg(self.CASE2_LIKE)])
        try:
            asks = scan_free_text(path)
        finally:
            os.unlink(path)
        auto = [a for a in asks if a["avoidable"]]
        self.assertTrue(auto, asks)
        self.assertEqual("FREE_TEXT", auto[0]["kind"])
        self.assertIn(auto[0]["verdict"], ("AUTO",))

    def test_user_message_not_scanned(self):
        path = self._write_rollout([
            {"type": "message", "role": "user",
             "content": [{"type": "input_text", "text": self.CASE2_LIKE}]}])
        try:
            self.assertEqual([], scan_free_text(path))
        finally:
            os.unlink(path)

    def test_non_ask_assistant_text_ignored(self):
        path = self._write_rollout([
            self._assistant_msg("수정을 적용하고 포커스 테스트를 돌렸습니다. "
                                "남은 항목을 계속 진행하겠습니다.")])
        try:
            self.assertEqual([], scan_free_text(path))
        finally:
            os.unlink(path)

    def test_main_json_has_free_text_fields(self):
        path = self._write_rollout([self._assistant_msg(self.CASE2_LIKE)])
        try:
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = main(["--rollout", path, "--json"])
        finally:
            os.unlink(path)
        self.assertEqual(0, code)
        out = json.loads(buf.getvalue())
        self.assertIn("avoidable_free_text", out["summary"])
        self.assertGreaterEqual(out["summary"]["avoidable_free_text"], 1)
        self.assertTrue(out["free_text_asks"])

    def test_send_message_to_user_async_is_scanned(self):
        payload = {"type": "function_call", "id": "fc_async1",
                   "name": "send_message_to_user_async",
                   "arguments": json.dumps({
                       "message": "중요 차단 질문입니다. 테스트 URL을 알려주세요."},
                       ensure_ascii=False),
                   "call_id": "call_ASYNCMSG1"}
        path = self._write_rollout([payload])
        try:
            asks = scan_free_text(path)
        finally:
            os.unlink(path)
        self.assertEqual(1, len(asks))
        self.assertEqual("send_message_to_user_async", asks[0]["source"])
        self.assertEqual("call_ASYNCMSG1", asks[0]["call_id"])

    def test_commentary_and_json_payload_nonquestions_filtered(self):
        json_payload = json.dumps({"question": "테스트 URL을 알려주세요."},
                                  ensure_ascii=False)
        missing_phase = self._assistant_msg("테스트 URL을 알려주세요.")
        missing_phase.pop("phase")
        rows = [
            self._assistant_msg("진행 상황입니다. 테스트 URL을 알려주세요.",
                                phase="commentary"),
            missing_phase,
            self._assistant_msg(
                "완료 보고입니다.\n```json\n" + json_payload + "\n```\n" +
                "> 테스트 URL을 알려주세요.\n" +
                "`테스트 URL을 알려주세요.`\n" + json_payload),
        ]
        path = self._write_rollout(rows)
        try:
            self.assertEqual([], scan_free_text(path))
        finally:
            os.unlink(path)

    def test_free_text_scans_matched_sentence_not_report_prose(self):
        text = ("테스트 URL을 알려주세요. 이후 git push와 운영 배포를 "
                "승인받아 수행했습니다.")
        path = self._write_rollout([self._assistant_msg(text)])
        try:
            asks = scan_free_text(path)
        finally:
            os.unlink(path)
        self.assertEqual(1, len(asks))
        self.assertEqual("AUTO", asks[0]["verdict"])
        self.assertEqual("SELFASK", asks[0]["rule"])
        self.assertEqual("CONTINUE_LANE", asks[0]["laneAction"])

    def test_main_json_structured_metrics(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = main(["--rollout", FIXTURE, "--json"])
        self.assertEqual(0, code)
        out = json.loads(buf.getvalue())
        self.assertEqual(6, len(out["avoidable_cards"]))
        self.assertEqual(1, len(out["mandatory_cards"]))
        self.assertIn("D21", out["rule_ids"])
        self.assertIn("laneActionBreakdown", out)
        self.assertGreaterEqual(
            out["laneActionBreakdown"].get("CONTINUE_LANE", 0), 6)
        self.assertGreaterEqual(
            out["laneActionBreakdown"].get("DEFER_ASK_ONCE", 0), 1)
        self.assertIn("laneAction",
                      out["cards"][0]["questions"][0])
        self.assertIn("async_messages", out)
        self.assertEqual(0, out["summary"]["async_messages"])


if __name__ == "__main__":
    unittest.main()
