#!/usr/bin/env python3
# scripts/test_grok_memory_recall.py
"""Unit tests for grok_memory_recall (pytk-D10: startup cost + CLI contract).

Run: python -B -m unittest scripts/test_grok_memory_recall.py
"""
import importlib.util
import json
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import grok_memory_recall  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "grok_memory_recall.py"


def _run(*args):
    return subprocess.run(
        [sys.executable, "-B", str(SCRIPT), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        cwd=str(ROOT), timeout=60)


class TestStartupCost(unittest.TestCase):
    """import 시 무거운 모듈(argparse)이 sys.modules 에 없어야 한다."""

    def test_no_argparse_on_import(self):
        code = (
            "import importlib.util, sys;"
            "spec = importlib.util.spec_from_file_location('m', r'%s');"
            "m = importlib.util.module_from_spec(spec);"
            "spec.loader.exec_module(m);"
            "print('argparse' in sys.modules)"
        ) % str(SCRIPT)
        r = subprocess.run([sys.executable, "-B", "-c", code],
                           capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), "False")

    def test_help_fast_exit(self):
        r = _run("--help")
        self.assertEqual(r.returncode, 0)
        self.assertIn("usage", r.stdout.lower())


class TestRecallContract(unittest.TestCase):
    def test_recall_returns_hit_dicts(self):
        hits = grok_memory_recall.recall("memory", root=str(ROOT))
        self.assertIsInstance(hits, list)
        for h in hits:
            for key in ("kind", "ref", "when", "line", "score"):
                self.assertIn(key, h)
            self.assertIn(h["kind"], ("session", "prompt", "brief"))

    def test_empty_and_missing_root_failsoft(self):
        self.assertEqual(grok_memory_recall.recall("", root=str(ROOT)), [])
        self.assertEqual(grok_memory_recall.recall("   ", root=str(ROOT)), [])
        self.assertEqual(
            grok_memory_recall.recall("memory", root="Z:/nonexistent"), [])


class TestCliJson(unittest.TestCase):
    def test_json_parseable(self):
        r = _run("memory", "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        payload = json.loads(r.stdout)
        self.assertIsInstance(payload, list)

    def test_no_hits_exit2(self):
        r = _run("zzzz-no-such-term-qqq")
        self.assertEqual(r.returncode, 2)
        self.assertIn("no recall hits", r.stdout)


if __name__ == "__main__":
    unittest.main()
