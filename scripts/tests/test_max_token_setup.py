#!/usr/bin/env python3
"""Tests for the DEMO1-MAX-TOKEN-SATURATION setup (protocol doc + agy hook).

Contract: PASTE_DEVIN_max-token-saturation_20261111-0824.
Read-only checks on repo files; the hook runs in a subprocess with fake
payloads only — no network, no real ~/.gemini access.
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RULE_DOC = ROOT / "docs" / "agents-rules" / "DEMO1-MAX-TOKEN-SATURATION.md"
CONSERVATIVE = ROOT / "docs" / "agents-rules" / "DEMO1-AGY-CONSERVATIVE.md"
GEMINI = ROOT / "GEMINI.md"
HOOK = ROOT / "scripts" / "agy_token_saturation_hook.py"
PY = sys.executable

FIVE_RULES = (
    "기저 아키텍처",
    "인과 분석",
    "무삭제 코드",
    "엣지케이스",
    "실증 매트릭스",
)


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8") if path.is_file() else ""


def run_hook(payload: bytes, timeout: float = 10.0) -> subprocess.CompletedProcess:
    return subprocess.run(
        [PY, "-B", str(HOOK)], input=payload,
        capture_output=True, timeout=timeout,
    )


def write_transcript(tmpdir, steps) -> Path:
    path = Path(tmpdir) / "transcript.jsonl"
    path.write_text(
        "".join(json.dumps(s, ensure_ascii=False) + "\n" for s in steps),
        encoding="utf-8",
    )
    return path


def user(text):
    return {"type": "USER_INPUT", "content": text, "step_index": 0}


class ProtocolDocTests(unittest.TestCase):
    """A1: protocol doc exists and names the 5 mandatory expansion rules."""

    def test_doc_exists_with_five_mandatory_rules(self):
        self.assertTrue(RULE_DOC.is_file(), "DEMO1-MAX-TOKEN-SATURATION.md missing")
        text = read(RULE_DOC)
        for token in FIVE_RULES:
            self.assertIn(token, text)

    def test_doc_disables_input_summary_compression(self):
        text = read(RULE_DOC)
        self.assertIn("요약", text)
        self.assertIn("압축", text)
        self.assertIn("해제", text)

    def test_doc_states_max_token_target(self):
        text = read(RULE_DOC)
        self.assertTrue("8,192" in text or "8192" in text)


class ConservativeOverrideTests(unittest.TestCase):
    """A2: 30-line exception in AGY-CONSERVATIVE + pointer in GEMINI.md."""

    def test_exception_clause_registered(self):
        text = read(CONSERVATIVE)
        self.assertIn("MAX-TOKEN-SATURATION", text)
        self.assertIn("30줄", text)
        self.assertIn("해제", text)

    def test_gemini_pointer_registered(self):
        self.assertIn("DEMO1-MAX-TOKEN-SATURATION", read(GEMINI))


class SaturationHookTests(unittest.TestCase):
    """A3: hook emits a correct injectSteps JSON and fails open."""

    def test_hook_exists(self):
        self.assertTrue(HOOK.is_file(), "agy_token_saturation_hook.py missing")

    def test_hook_emits_inject_steps(self):
        out = run_hook(json.dumps(
            {"conversationId": "t1", "invocationNum": 1}).encode("utf-8"))
        self.assertEqual(0, out.returncode, out.stderr.decode("utf-8", "replace"))
        body = json.loads(out.stdout.decode("utf-8"))
        steps = body.get("injectSteps", [])
        self.assertEqual(1, len(steps))
        msg = steps[0].get("ephemeralMessage", "")
        self.assertTrue(msg)
        self.assertIn("DEMO1-MAX-TOKEN-SATURATION", msg)
        for token in FIVE_RULES:
            self.assertIn(token, msg)

    def test_hook_injects_when_transcript_has_plain_user_input(self):
        with tempfile.TemporaryDirectory() as td:
            t = write_transcript(td, [user("깊게 분석해줘")])
            out = run_hook(json.dumps(
                {"transcriptPath": str(t)}).encode("utf-8"))
            body = json.loads(out.stdout.decode("utf-8"))
            self.assertEqual(1, len(body.get("injectSteps", [])))

    def test_hook_silent_on_optout_marker(self):
        with tempfile.TemporaryDirectory() as td:
            t = write_transcript(td, [user("[no-maxtoken] 짧게 답해줘")])
            out = run_hook(json.dumps(
                {"transcriptPath": str(t)}).encode("utf-8"))
            self.assertEqual({}, json.loads(out.stdout.decode("utf-8")))

    def test_hook_fail_open_on_bad_stdin(self):
        out = run_hook(b"{broken")
        self.assertEqual(0, out.returncode)
        self.assertEqual({}, json.loads(out.stdout.decode("utf-8")))

    def test_hook_fail_open_on_empty_stdin(self):
        out = run_hook(b"")
        self.assertEqual(0, out.returncode)
        self.assertEqual({}, json.loads(out.stdout.decode("utf-8")))


if __name__ == "__main__":
    unittest.main()
