#!/usr/bin/env python3
"""Offline tests for scripts/chat_release_gap.py. No network."""
from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "chat_release_gap.py"
sys.path.insert(0, str(ROOT / "scripts"))

import chat_release_gap as gap  # noqa: E402

SAME = "a" * 64
OTHER = "b" * 64


def _run(*args):
    proc = subprocess.run(
        [sys.executable, "-B", str(SCRIPT), *args],
        cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8")
    return proc.returncode, json.loads(proc.stdout)


class ReleaseGapTest(unittest.TestCase):
    def test_match_exit_0(self):
        self.assertEqual("MATCH", gap.compare_release(SAME, SAME.upper())["verdict"])
        code, body = _run(SAME, SAME.upper())
        self.assertEqual(0, code)
        self.assertEqual("MATCH", body["verdict"])

    def test_public_stale_exit_3(self):
        code, body = _run(SAME, OTHER)
        self.assertEqual(3, code)
        self.assertEqual("PUBLIC_STALE", body["verdict"])

    def test_not_observed_exit_2(self):
        code, body = _run("abc", SAME)
        self.assertEqual(2, code)
        self.assertEqual("NOT_OBSERVED", body["verdict"])
        code, body = _run(SAME)
        self.assertEqual(2, code)
        self.assertEqual("NOT_OBSERVED", body["verdict"])


if __name__ == "__main__":
    unittest.main()
