#!/usr/bin/env python3
"""test_agent_session_watch_nmb1110.py — nmb-d11 silent-failure visibility.

Each test forces an exception at a swallowed path in agent_session_watch.py
and asserts the failure is visible (stderr [NMB] line and/or a failure
record in the returned structure). RED before the nmb1110 fix; GREEN after.
"""
import argparse
import contextlib
import io
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import agent_session_watch as w  # noqa: E402


class SwallowedFailureVisibility(unittest.TestCase):
    """B-class swallows: a failure that upstream must see was hidden."""

    def test_omni_summary_scan_error_is_visible(self):
        # B1: omni_summary `except OSError: continue` dropped a failed scan
        # with no anomaly and no count — cmd_scan records E0 instead.
        a = argparse.Namespace(since_hours=24, stale_hours=48,
                               max_files=4, max_file_mb=1, max_lines=100)
        fake = Path("ghost-session.jsonl")
        homes = {"codex": Path("h1"), "agy": Path("h2"), "devin": Path("h3")}
        err = io.StringIO()
        with patch.object(w, "agent_homes", return_value=homes), \
             patch.object(w, "discover_stores", return_value=[]), \
             patch.object(w, "gather_files",
                          return_value=([("codex", fake)], False, [])), \
             patch.object(w, "scan_codex", side_effect=OSError("denied")), \
             patch.object(w, "scan_generic", side_effect=OSError("denied")), \
             contextlib.redirect_stderr(err):
            report = w.omni_summary(a)
        e0 = [x for x in report["anomalies"] if x["pattern"] == "E0"]
        self.assertTrue(e0, report["anomalies"])
        self.assertEqual(e0[0]["severity"], "warn")
        self.assertIn("ghost-session.jsonl", e0[0]["file"])
        self.assertIn("[NMB]", err.getvalue())

    def test_gather_files_stat_error_reported(self):
        # B2: gather_files `except OSError: continue` dropped a matched file
        # with no skipped record — a coverage gap invisible to P13.
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            d = home / "sessions" / "enc" / "s1"
            d.mkdir(parents=True)
            target = d / "chat_history.jsonl"
            target.write_text("{}\n", encoding="utf-8")
            real_stat = Path.stat
            seen = {"n": 0}

            def flaky(self, *args, **kwargs):
                if self.name == "chat_history.jsonl":
                    seen["n"] += 1
                    if seen["n"] > 1:  # glob exists() passes, gather stat fails
                        raise OSError("gone")
                return real_stat(self, *args, **kwargs)

            err = io.StringIO()
            with patch.object(Path, "stat", flaky), \
                 contextlib.redirect_stderr(err):
                files, bounded, skipped = w.gather_files(
                    "grok", {"grok": home}, 0, 64, 32)
            self.assertEqual(files, [])
            hits = [s for s in skipped if s.get("reason") == "stat-error"]
            self.assertTrue(hits, skipped)
            self.assertIn("chat_history.jsonl", hits[0]["file"])
            self.assertIn("[NMB]", err.getvalue())

    def test_clean_devin_locks_stat_error_reported(self):
        # B3: clean_devin_locks `except OSError: continue` skipped an
        # unstatable lock file with no errors[] entry — unlink failures ARE
        # recorded, so stat failures must be too.
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            d = home / "cli" / "session_locks"
            d.mkdir(parents=True)
            lock = d / "old.lock"
            lock.write_text("1", encoding="ascii")
            old = time.time() - 48 * 3600
            os.utime(lock, (old, old))
            real_stat = Path.stat
            seen = {"n": 0}

            def flaky(self, *args, **kwargs):
                if self.name == "old.lock":
                    seen["n"] += 1
                    if seen["n"] > 1:  # is_file() passes, later stat fails
                        raise OSError("gone")
                return real_stat(self, *args, **kwargs)

            err = io.StringIO()
            with patch.object(Path, "stat", flaky), \
                 contextlib.redirect_stderr(err):
                out = w.clean_devin_locks(home, 24.0, dry_run=True)
            self.assertEqual(out["before"], 1)
            self.assertTrue(out["errors"], out)
            self.assertIn("[NMB]", err.getvalue())

    def test_count_devin_locks_iterdir_failure_is_finding(self):
        # B4: count_devin_locks `except OSError: return -1` was then treated
        # by devin_lock_pileup_finding as "no pileup" -> clean report.
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            (home / "cli" / "session_locks").mkdir(parents=True)
            err = io.StringIO()
            with patch.object(Path, "iterdir",
                              side_effect=OSError("denied")), \
                 contextlib.redirect_stderr(err):
                count = w.count_devin_locks(home)
            self.assertEqual(count, -1)
            self.assertIn("[NMB] count_devin_locks: OSError",
                          err.getvalue())
            finding = w.devin_lock_pileup_finding(count)
            self.assertIsNotNone(finding)
            self.assertEqual(finding["pattern"], "P15")
            self.assertEqual(finding["severity"], "warn")


if __name__ == "__main__":
    unittest.main()
