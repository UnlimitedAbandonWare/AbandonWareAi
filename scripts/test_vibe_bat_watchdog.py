#!/usr/bin/env python3
"""scripts/test_vibe_bat_watchdog.py — Unit tests for vibe_bat_watchdog.py."""
import json
import subprocess
import sys
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
PROJECT_ROOT = SCRIPTS.parent
WATCHDOG = SCRIPTS / "vibe_bat_watchdog.py"


class TestVibeBatWatchdog(unittest.TestCase):
    def run_cli(self, *args):
        cmd = [sys.executable, "-B", str(WATCHDOG)] + list(args)
        proc = subprocess.run(
            cmd,
            cwd=str(PROJECT_ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        return proc.returncode, proc.stdout, proc.stderr

    def test_check_json(self):
        code, stdout, _ = self.run_cli("--json")
        doc = json.loads(stdout)
        self.assertEqual(doc.get("schemaVersion"), "awx.vibe_bat_watchdog.v1")
        self.assertIn("gap", doc)
        self.assertIn("modifiedCount", doc)


if __name__ == "__main__":
    unittest.main()
