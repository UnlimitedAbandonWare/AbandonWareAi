#!/usr/bin/env python3
"""Offline tests for chat_followup_phrase_matrix.py -- run:
    python -B scripts/test_chat_followup_phrase_matrix.py
"""

import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import chat_followup_phrase_matrix as m  # noqa: E402

SCRIPT = ROOT / "scripts" / "chat_followup_phrase_matrix.py"

FOLLOW_UP_PHRASES = [
    "자세히 말해봐.",
    "자세히 말해줘봐.",
    "더 자세히 설명해줘",
    "구체적으로 알려 봐",
    "설명해 봐",
    "좀 더",
    "Tell me more.",
    "그건 왜?",
]

FOLLOW_UP_VARIANTS = [
    "자세히 말해줘봐요",
    "자세히 설명해 주세요",
    "설명해줘 봐",
    "좀더 알려줘",
    "그게 왜 그런데?",
    "tell me more about it",
]

OTHER_PHRASES = [
    "오늘 날씨 어때?",
    "광합성이 뭐야?",
    "What is the capital of France?",
]


class TestClassify(unittest.TestCase):
    def test_spec_phrases_are_follow_up(self):
        for phrase in FOLLOW_UP_PHRASES:
            with self.subTest(phrase=phrase):
                self.assertEqual(m.KIND_FOLLOW_UP, m.classify(phrase), phrase)

    def test_variants_are_follow_up(self):
        for phrase in FOLLOW_UP_VARIANTS:
            with self.subTest(phrase=phrase):
                self.assertEqual(m.KIND_FOLLOW_UP, m.classify(phrase), phrase)

    def test_new_topic_questions_are_other(self):
        for phrase in OTHER_PHRASES:
            with self.subTest(phrase=phrase):
                self.assertEqual(m.KIND_OTHER, m.classify(phrase), phrase)

    def test_empty_is_other(self):
        self.assertEqual(m.KIND_OTHER, m.classify(""))
        self.assertEqual(m.KIND_OTHER, m.classify("   .?!  "))


class TestCli(unittest.TestCase):
    def run_cli(self, phrase):
        proc = subprocess.run(
            [sys.executable, "-B", str(SCRIPT), phrase],
            capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(0, proc.returncode, proc.stderr)
        lines = [ln for ln in proc.stdout.splitlines() if ln.strip()]
        self.assertEqual(1, len(lines), proc.stdout)
        return json.loads(lines[0])

    def test_cli_spec_phrases(self):
        for phrase in FOLLOW_UP_PHRASES:
            with self.subTest(phrase=phrase):
                payload = self.run_cli(phrase)
                self.assertEqual("follow_up", payload["kind"], phrase)

    def test_cli_new_topic_is_other(self):
        payload = self.run_cli("이번 주 회의가 언제야?")
        self.assertEqual("other", payload["kind"])


if __name__ == "__main__":
    unittest.main()
