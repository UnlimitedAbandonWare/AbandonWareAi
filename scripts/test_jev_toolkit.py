#!/usr/bin/env python3
"""Unit tests for `scripts/jev_toolkit.py`."""
import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOOLKIT = ROOT / "scripts" / "jev_toolkit.py"
FIXTURES = ROOT / "scripts" / "fixtures" / "jev"


class JevToolkitTest(unittest.TestCase):
    def test_status_json(self):
        res = subprocess.run(
            [sys.executable, "-B", str(TOOLKIT), "status", "--json"],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8"
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        data = json.loads(res.stdout)
        self.assertEqual(data["status"], "healthy")
        self.assertTrue(data["fixtures"]["factMetaFixtures"])
        self.assertTrue(data["fixtures"]["javaEvaluateRequest"])
        self.assertTrue(data["boundaryCompliance"]["passed"])

    def test_focus_command_focus_verdict(self):
        res = subprocess.run(
            [sys.executable, "-B", str(TOOLKIT), "focus", "--query", "당면 과제 버그 수정", "--json"],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8"
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        data = json.loads(res.stdout)
        self.assertEqual(data["verdict"], "FOCUS")

    def test_focus_command_expand_verdict(self):
        res = subprocess.run(
            [sys.executable, "-B", str(TOOLKIT), "focus", "--query", "explore alternative architectures", "--json"],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8"
        )
        # Exit code 3 represents EXPAND gate open
        self.assertEqual(res.returncode, 3, res.stderr)
        data = json.loads(res.stdout)
        self.assertEqual(data["verdict"], "EXPAND")

    def test_blend_command(self):
        res = subprocess.run(
            [sys.executable, "-B", str(TOOLKIT), "blend", "--query", "explore graph", "--blend-ratio", "0.5", "--seed", "42", "--json"],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8"
        )
        self.assertIn(res.returncode, (0, 3))
        data = json.loads(res.stdout)
        self.assertIn("selected", data)
        self.assertIn("selectedProbability", data)

    def test_guard_clean_payload(self):
        payload_path = FIXTURES / "java_evaluate_request.json"
        res = subprocess.run(
            [sys.executable, "-B", str(TOOLKIT), "guard", str(payload_path)],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8"
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        data = json.loads(res.stdout)
        self.assertTrue(data["ok"])
        self.assertEqual(data["violations"], [])

    def test_verify_contract(self):
        res = subprocess.run(
            [sys.executable, "-B", str(TOOLKIT), "verify-contract", "--json"],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8"
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        raw_json = res.stdout.split("RESULT:")[0].strip()
        data = json.loads(raw_json)
        self.assertEqual(data["fixtureCount"], 8)
        self.assertEqual(data["mismatches"], [])


if __name__ == "__main__":
    unittest.main()
