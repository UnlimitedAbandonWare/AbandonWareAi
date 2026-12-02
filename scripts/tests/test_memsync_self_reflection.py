#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_memsync_self_reflection.py — memsync LEARN/REFLECT 자가 개선 루프 하네스.

SSOT: docs/kb/AGENT_SELF_IMPROVEMENT_DOT_GROK.md (P2 항목)
검증 범위:
  - `memsync note --kind LEARN|REFLECT` 가 journal.jsonl 에 유실 없이 기록되는가
  - 상대 에이전트 digest(MEMORY_FOR_*.md)로 LEARN 이 전달되고 tick 이 자동 ACK 하는가
  - note 경로의 시크릿 마스킹(redact)이 저널에 적용되는가
  - DOT_MEMORY_PACK TIER 1 헤드라인이 grok digest 에 노출되는가
  - 실제 리포지토리 팩/룰 파일이 60줄 상한·자가반추 앵커·R32 규칙을 유지하는가

격리: MEMSYNC_REPO/MEMSYNC_HOME/MEMSYNC_TEMP 를 임시 디렉터리로 패치하고
MEMSYNC_NO_CHANNEL=1 로 채널 송신을 차단한다. 실 리포지토리 데이터는 읽기 전용 테스트에서만 접근.
"""
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

import scripts.memsync as ms  # noqa: E402


class _QuietStdout:
    """sys.stdout 대체: .buffer(BytesIO)만 노출해 memsync.out()/main() 출력을 삼킨다."""

    def __init__(self):
        self.buffer = io.BytesIO()

    def write(self, *a, **k):
        return 0

    def flush(self):
        return None


class MemsyncSandbox(unittest.TestCase):
    """매 테스트마다 임시 리포지토리/홈/TEMP 로 격리된 memsync 환경."""

    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        td = Path(self._td.name)
        self.root = td / "repo"
        (self.root / "data" / "agent-handoff").mkdir(parents=True)
        (td / "home").mkdir()
        (td / "tmp").mkdir()
        self.env = {
            "MEMSYNC_REPO": str(self.root),
            "MEMSYNC_HOME": str(td / "home"),
            "MEMSYNC_TEMP": str(td / "tmp"),
            "MEMSYNC_NO_CHANNEL": "1",
        }

    def tearDown(self):
        self._td.cleanup()

    def run_ms(self, argv):
        with mock.patch.dict(os.environ, self.env):
            with mock.patch.object(sys, "stdout", _QuietStdout()):
                return ms.main(argv)

    def journal(self):
        path = self.root / "data" / "agent-handoff" / "shared-memory" / "journal.jsonl"
        if not path.exists():
            return []
        return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]

    def digest(self, agent):
        path = self.root / "data" / "agent-handoff" / ("MEMORY_FOR_%s.md" % agent.upper())
        return path.read_text(encoding="utf-8") if path.exists() else ""

    def pending(self, agent):
        with mock.patch.dict(os.environ, self.env):
            p = ms.P()
            return ms.unacked(ms.load_state(p), ms.Journal(p), agent)

    def test_note_learn_journaled(self):
        rc = self.run_ms(["note", "--agent", "dot", "--kind", "LEARN",
                          "--text", "G2 해상도는 SSOT 576x288 유지, 임의 변경 금지"])
        self.assertEqual(rc, 0)
        kinds = [(e["agent"], e["kind"]) for e in self.journal()]
        self.assertIn(("dot", "LEARN"), kinds)

    def test_note_kind_normalized_upper(self):
        rc = self.run_ms(["note", "--agent", "grok", "--kind", "reflect",
                          "--text", "중간 확인 질문 없이 Acceptance 까지 한 번에 간다"])
        self.assertEqual(rc, 0)
        self.assertEqual(self.journal()[0]["kind"], "REFLECT")

    def test_learn_reaches_peer_and_auto_ack(self):
        marker = "LEARN-ANCHOR-7f3c"
        self.assertEqual(self.run_ms(["note", "--agent", "dot", "--kind", "LEARN",
                                      "--text", marker]), 0)
        # dot가 쓴 LEARN이 grok digest에 미확인 항목으로 보여야 한다 (자가학습 신호 전달)
        self.assertIn(marker, self.digest("grok"))
        self.assertTrue(any(e["id"] for e in self.pending("grok") if e["kind"] == "LEARN"))
        # grok tick -> 자동 ACK(맞장구) 후 pending 소진
        self.assertEqual(self.run_ms(["tick", "--agent", "grok"]), 0)
        self.assertFalse([e for e in self.pending("grok") if e["kind"] == "LEARN"])
        self.assertTrue(any(e["agent"] == "grok" and e["kind"] == "ACK" for e in self.journal()))

    def test_note_secret_redacted(self):
        self.assertEqual(self.run_ms(["note", "--agent", "dot", "--kind", "LEARN",
                                      "--text", "api_key=sk-fakefakefakefake123456"]), 0)
        body = "\n".join(e["text"] for e in self.journal())
        self.assertNotIn("sk-fakefakefakefake123456", body)
        self.assertIn("[REDACTED]", body)

    def test_pack_tier1_headlines_surface_to_grok(self):
        pack = self.root / "data" / "agent-handoff" / "DOT_MEMORY_PACK.md"
        pack.write_text(
            "# DOT_MEMORY_PACK\n\n## TIER 1 - standing core principles\n"
            "- ANCHOR-SELF-REFLECT-9z8y 반추 루프 상시 가동\n- second anchor\n\n"
            "## TIER 2 - open product issues\n- open item\n",
            encoding="utf-8")
        self.assertEqual(self.run_ms(["note", "--agent", "dot", "--kind", "NOTE", "--text", "ping"]), 0)
        self.assertIn("ANCHOR-SELF-REFLECT-9z8y", self.digest("grok"))


class LiveReflectionAnchors(unittest.TestCase):
    """실 리포지토리 산출물(읽기 전용): 팩 상한·앵커·봇 규칙 반영 확인."""

    def test_pack_within_60_lines_and_has_reflection_anchor(self):
        pack = REPO / "data" / "agent-handoff" / "DOT_MEMORY_PACK.md"
        lines = pack.read_text(encoding="utf-8").splitlines()
        self.assertLessEqual(len(lines), 60, "DOT_MEMORY_PACK.md exceeds 60-line cap")
        tier1 = lines[lines.index("## TIER 1 - standing core principles (fixed at top)"):]
        self.assertTrue(any("Self-Improvement" in l or "반추" in l or "LEARN|REFLECT" in l
                            for l in tier1),
                        "TIER 1 missing Self-Improvement & Reflection anchor")

    def test_grokbot_rules_has_reflection_rule(self):
        rules = (REPO / "docs" / "GROKBOT_BOT_RULES.md").read_text(encoding="utf-8")
        self.assertIn("R32", rules, "R23 슬롯은 N3 VIBE_OPEN 선점 -> R32 자가 반추 규칙 누락")
        self.assertIn("반추", rules)
        self.assertIn("prompt_cache_key", rules)


if __name__ == "__main__":
    unittest.main()
