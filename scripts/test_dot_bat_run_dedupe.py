"""Opt-in BAT ledger dedupe tests with isolated receipts and mocked processes."""

import json
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from scripts import bat_run_ledger, dot_bat_run


class TestLedgerDedupe(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(temp)
        self.bat = self.root / "sample.bat"
        self.bat.write_text("@exit /b 0\n", encoding="utf-8")
        self.enterContext(mock.patch.object(dot_bat_run, "PROJECT_ROOT", self.root))
        self.enterContext(mock.patch.object(dot_bat_run, "LOGS_DIR", self.root / "logs"))
        self.enterContext(mock.patch.object(dot_bat_run, "TRACES_PATH", self.root / "traces.jsonl"))
        self.enterContext(mock.patch.object(bat_run_ledger, "LEDGER_DIR", temp))
        self.enterContext(mock.patch.object(bat_run_ledger, "git_head", return_value=None))
        self.now = datetime.now(timezone.utc)

    def record(self, phase, key="run-1", age=1, **fields):
        row = {
            "phase": phase, "runKey": key, "bat": self.bat.name.upper(), "cwd": str(self.root),
            "args": "", "ts_kst": (self.now - timedelta(seconds=age)).isoformat(),
        }
        bat_run_ledger.append_record({**row, **fields})

    def duplicate(self, args=(), window=10):
        return dot_bat_run.check_recent_duplicate(self.bat, args, window, now=self.now)

    def test_legacy_open_begin(self):
        self.record("begin", args=" --flag")
        self.assertEqual(self.duplicate(["--flag"]), "active")
        self.assertIsNone(self.duplicate(["--FLAG"]))

    def test_legacy_end_matches_by_run_key_with_no_arguments(self):
        self.record("begin", age=200, args=" --flag", invocationStartedAtMs=1234)
        self.record("end", args="", exit=0, invocationStartedAtMs=1234)
        self.assertEqual(self.duplicate(["--flag"]), "recent-success")

    def test_completed_failure_allows_retry(self):
        self.record("begin", age=4, key="successful")
        self.record("end", age=3, key="successful", exit=0)
        self.record("begin", age=2)
        self.record("end", exit=7)
        self.assertIsNone(self.duplicate())

    def test_expired_foreign_and_dry_run_receipts_do_not_dedupe(self):
        self.record("begin", age=20, key="expired")
        self.record("begin", age=3, key="foreign", cwd=str(self.root / "other"))
        self.record("begin", age=2)
        self.record("end", exit=0, status="dry-run")
        self.assertIsNone(self.duplicate())

    def test_lossy_legacy_arguments_do_not_dedupe(self):
        self.record("begin", args=" --flag multi word")
        self.assertIsNone(self.duplicate(["--flag", "multi word"]))

    def test_disabled_window_never_reads_ledger(self):
        with mock.patch.object(bat_run_ledger, "iter_records") as reader:
            self.assertIsNone(self.duplicate(window=0))
            reader.assert_not_called()

    def test_corrupt_ledger_fails_soft(self):
        path = Path(bat_run_ledger.ledger_path())
        path.write_text("{unreadable\n", encoding="utf-8")
        self.assertIsNone(self.duplicate())
        path.unlink()
        self.record("begin", invocationStartedAtMs={"bad": "type"})
        self.assertIsNone(self.duplicate())

    @mock.patch.object(dot_bat_run.subprocess, "run")
    def test_active_dedupe_skips_spawn_and_defers_rest_of_recipe(self, run):
        self.record("begin")
        report = dot_bat_run.run_sequence([self.bat.name, "verify.bat"], dedupe_window_sec=10)
        self.assertEqual(report["overallStatus"], "PASS")
        self.assertEqual(len(report["results"]), 1)
        self.assertEqual(report["results"][0]["dedupeReason"], "active")
        run.assert_not_called()

    @mock.patch.object(dot_bat_run.subprocess, "run")
    def test_unhooked_bat_is_deduped_by_its_own_receipts(self, run):
        run.return_value = subprocess.CompletedProcess([], 0, "", "")
        kwargs = {"dedupe_window_sec": 10, "alerts": False}
        first = dot_bat_run.execute_single_bat(self.bat.name, ["value with spaces"], **kwargs)
        second = dot_bat_run.execute_single_bat(self.bat.name, ["value with spaces"], **kwargs)
        different = dot_bat_run.execute_single_bat(self.bat.name, ["value", "with", "spaces"], **kwargs)
        self.assertEqual((first["status"], second["status"], different["status"]), ("PASS", "SKIPPED_DUPLICATE", "PASS"))
        self.assertEqual(second["dedupeReason"], "recent-success")
        self.assertEqual(run.call_count, 2)
        ledger = Path(bat_run_ledger.ledger_path()).read_text(encoding="utf-8")
        self.assertNotIn("value with spaces", ledger)

    @mock.patch.object(dot_bat_run.subprocess, "run")
    def test_failure_class_on_result_and_trace(self, run):
        run.side_effect = subprocess.TimeoutExpired("sample.bat", timeout=1)
        result = dot_bat_run.execute_single_bat(self.bat.name, alerts=False)
        self.assertEqual(result["exitCode"], 124)
        self.assertEqual(result["failureClass"], "timeout")
        trace = json.loads(dot_bat_run.TRACES_PATH.read_text(encoding="utf-8"))
        self.assertEqual(trace["failureClass"], "timeout")

    def test_cli_window_default_and_opt_in(self):
        entry = Path(dot_bat_run.__file__)
        for flags, expected in (([], 0), (["--dedupe-window-sec", "15"], 15)):
            result = subprocess.run(
                [sys.executable, "-B", str(entry), "status", "--dry-run", "--json", *flags],
                capture_output=True, text=True, encoding="utf-8", check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout)["dedupeWindowSec"], expected)


if __name__ == "__main__":
    unittest.main()
