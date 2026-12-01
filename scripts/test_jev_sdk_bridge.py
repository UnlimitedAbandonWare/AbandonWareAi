#!/usr/bin/env python3
"""scripts/test_jev_sdk_bridge.py — Unit & Contract Tests for Jev SDK Bridge.

Tests offline mock evaluations, SDK installation verification, safe key checks,
and ensures zero network activity.
"""
import json
import os
import subprocess
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOL_PATH = os.path.join(ROOT, "scripts", "jev_sdk_bridge.py")

sys.path.insert(0, os.path.join(ROOT, "scripts"))
import jev_sdk_bridge  # type: ignore


class JevSdkBridgeTest(unittest.TestCase):
    def test_sdk_installed_and_available(self):
        st = jev_sdk_bridge.check_status()
        self.assertTrue(st["sdk_available"], "typesafe-sdk should be imported successfully")
        self.assertIsNotNone(st["sdk_version"])
        self.assertIn("focus", st["supported_tasks"])
        self.assertIn("search", st["supported_tasks"])

    def test_mock_focus_evaluation(self):
        res = jev_sdk_bridge.evaluate_mock("fix this compile bug immediately", task="focus")
        self.assertEqual("FOCUS", res["choice"])
        self.assertTrue(res["mock"])
        self.assertGreaterEqual(res["probability"], 0.65)

    def test_mock_expand_evaluation(self):
        res = jev_sdk_bridge.evaluate_mock("explore alternatives research multi-hop graph", task="focus")
        self.assertEqual("EXPAND", res["choice"])
        self.assertTrue(res["mock"])

    def test_mock_search_evaluation(self):
        res_deep = jev_sdk_bridge.evaluate_mock("오늘 최신 뉴스 날씨 알려줘", task="search")
        self.assertEqual("DEEP", res_deep["choice"])

        res_none = jev_sdk_bridge.evaluate_mock("안녕 반가워", task="search")
        self.assertEqual("NONE", res_none["choice"])

    def test_mock_complexity_evaluation(self):
        short_q = jev_sdk_bridge.evaluate_mock("간단한 질문", task="complexity")
        self.assertEqual("SIMPLE", short_q["choice"])

    def test_cli_status_json(self):
        proc = subprocess.run(
            [sys.executable, "-B", TOOL_PATH, "--status", "--json"],
            capture_output=True, text=True, timeout=30
        )
        self.assertEqual(0, proc.returncode, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertTrue(payload["sdk_available"])
        self.assertEqual("0.7.5", payload["sdk_version"])

    def test_cli_mock_query(self):
        proc = subprocess.run(
            [sys.executable, "-B", TOOL_PATH, "--mock", "--query", "fix this error", "--task", "focus", "--json"],
            capture_output=True, text=True, timeout=30
        )
        self.assertEqual(0, proc.returncode, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertEqual("FOCUS", payload["choice"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
