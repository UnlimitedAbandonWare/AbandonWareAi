#!/usr/bin/env python3
"""test_dot_devin_session_manager.py — Unit tests for dot_devin_session_manager."""
import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch, MagicMock

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts import dot_devin_session_manager as dsm


class TestDotDevinSessionManager(unittest.TestCase):

    def test_get_devin_status_structure(self):
        st = dsm.get_devin_status()
        self.assertIsInstance(st, dict)
        self.assertIn("active_runs", st)
        self.assertIn("free_slots", st)
        self.assertIn("dead_locks", st)
        self.assertIn("total_locks", st)
        self.assertIn("process_count", st)
        self.assertIn("sessions_db_mb", st)

    def test_get_dot_status_structure(self):
        st = dsm.get_dot_status()
        self.assertIsInstance(st, dict)
        self.assertIn("stale_leases", st)
        self.assertIn("active_leases", st)
        self.assertIn("memsync_age_sec", st)
        self.assertIn("memsync_entries", st)
        self.assertIn("large_rollouts", st)
        self.assertIn("bat_gap", st)
        self.assertIn("missing_bats", st)

    def test_wait_for_enter_non_tty(self):
        # When sys.stdin is not a tty, it should auto-approve and return True
        with patch.object(sys.stdin, "isatty", return_value=False):
            res = dsm.wait_for_enter(timeout_sec=1)
            self.assertTrue(res)

    def test_run_session_management_dry_run(self):
        res = dsm.run_session_management(dry_run=True)
        self.assertIsInstance(res, dict)
        self.assertTrue(res["dry_run"])
        self.assertEqual(res["devin_locks_cleaned"], 0)
        self.assertEqual(res["stale_leases_reclaimed"], 0)

    def test_cli_status_json(self):
        env = dict(dsm.os.environ)
        env["PYTHONUTF8"] = "1"
        cmd = [sys.executable, "-B", str(REPO_ROOT / "scripts" / "dot_devin_session_manager.py"), "--status", "--json"]
        proc = subprocess.run(cmd, cwd=str(REPO_ROOT), text=True, capture_output=True, timeout=15, env=env, encoding="utf-8", errors="replace")
        self.assertEqual(proc.returncode, 0)
        data = json.loads(proc.stdout)
        self.assertIn("devin", data)
        self.assertIn("dot", data)
        self.assertIn("active_runs", data["devin"])
        self.assertIn("stale_leases", data["dot"])

    def test_cli_dry_run_auto(self):
        env = dict(dsm.os.environ)
        env["PYTHONUTF8"] = "1"
        cmd = [sys.executable, "-B", str(REPO_ROOT / "scripts" / "dot_devin_session_manager.py"), "--auto", "--dry-run", "--json"]
        proc = subprocess.run(cmd, cwd=str(REPO_ROOT), text=True, capture_output=True, timeout=15, env=env, encoding="utf-8", errors="replace")
        self.assertEqual(proc.returncode, 0)
        data = json.loads(proc.stdout)
        self.assertTrue(data.get("dry_run"))

    def test_bat_file_exists_and_configured(self):
        bat_path = REPO_ROOT / "Run-Dot-Session-Manager.bat"
        self.assertTrue(bat_path.exists(), "Run-Dot-Session-Manager.bat must exist")
        content = bat_path.read_text(encoding="utf-8")
        self.assertIn("dot_devin_session_manager.py", content)
        self.assertIn("chcp 65001", content)
        self.assertIn("AWX_RAG_NO_PAUSE=1", content)


if __name__ == "__main__":
    unittest.main()
