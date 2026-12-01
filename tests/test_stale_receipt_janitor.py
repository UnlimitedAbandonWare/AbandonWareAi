#!/usr/bin/env python3
"""test_stale_receipt_janitor.py — Safety & idempotency tests for the receipt lock janitor.

Validates:
  1. Dead-PID locks older than grace are archived (apply) / only reported (dry-run)
  2. Live-PID, in-grace, no-PID and unparsed locks are never touched
  3. Missing scan dirs are tolerated
  4. Repeated apply runs are no-ops (idempotent); archive dir is never rescanned
"""
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import stale_receipt_janitor as janitor


class TestStaleReceiptJanitor(unittest.TestCase):

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="srj-test-"))
        self.locks_dir = self.tmp / "locks"
        self.var_locks = self.tmp / "var" / "grokbot-codex-runs" / ".locks"
        self.archive_dir = self.locks_dir / "_stale_archive"
        self.locks_dir.mkdir(parents=True)
        self.var_locks.mkdir(parents=True)
        self.now = time.time()
        self._alive = mock.patch.object(janitor, "is_pid_alive", side_effect=lambda pid: pid == 11111)
        self._alive.start()
        self.addCleanup(self._alive.stop)

    def _write_lock(self, directory: Path, name: str, payload=None, age_seconds=0.0, raw=None):
        path = directory / name
        path.write_text(raw if raw is not None else json.dumps(payload or {}), encoding="utf-8")
        if age_seconds:
            old = self.now - age_seconds
            os.utime(path, (old, old))
        return path

    def _sweep(self, dry_run=True, grace_seconds=3600.0):
        return janitor.sweep(
            scan_dirs=[self.locks_dir, self.var_locks],
            archive_dir=self.archive_dir,
            grace_seconds=grace_seconds,
            dry_run=dry_run,
            now=self.now,
        )

    def test_01_dry_run_reports_but_does_not_move(self):
        lock = self._write_lock(self.locks_dir, "dead01.lock.json",
                                {"pid": 99999, "briefHash": "dead01"}, age_seconds=7200)
        res = self._sweep(dry_run=True)
        self.assertEqual(res["stale"], 1)
        self.assertEqual(res["moved"], 0)
        self.assertTrue(lock.exists(), "dry-run must not move the lock")
        self.assertFalse(self.archive_dir.exists(), "dry-run must not create the archive dir")

    def test_02_apply_moves_stale_lock_to_archive(self):
        lock = self._write_lock(self.var_locks, "dead02.lock.json",
                                {"pid": 99999, "runDir": "x"}, age_seconds=7200)
        res = self._sweep(dry_run=False)
        self.assertEqual(res["moved"], 1)
        self.assertFalse(lock.exists())
        moved = list(self.archive_dir.iterdir())
        self.assertEqual(len(moved), 1)
        self.assertTrue(moved[0].name.endswith("dead02.lock.json"))
        self.assertIn("grokbot-codex-runs", moved[0].name, "archive name carries source slug")

    def test_03_live_pid_lock_is_never_archived(self):
        lock = self._write_lock(self.locks_dir, "live.lock.json",
                                {"pid": 11111}, age_seconds=99999)
        res = self._sweep(dry_run=False)
        self.assertEqual(res["stale"], 0)
        self.assertEqual(res["skipped"]["active"], 1)
        self.assertTrue(lock.exists())

    def test_04_dead_pid_within_grace_is_kept(self):
        lock = self._write_lock(self.locks_dir, "young.lock.json",
                                {"pid": 99999}, age_seconds=300)
        res = self._sweep(dry_run=False, grace_seconds=3600)
        self.assertEqual(res["skipped"]["grace"], 1)
        self.assertTrue(lock.exists())

    def test_05_no_pid_and_shared_locks_are_kept(self):
        shared = self._write_lock(self.var_locks, "abc.shared.lock.json",
                                  {"briefSha256": "abc", "runDir": "y"}, age_seconds=99999)
        res = self._sweep(dry_run=False)
        self.assertEqual(res["skipped"]["no_pid"], 1)
        self.assertTrue(shared.exists())

    def test_06_unparsed_and_non_lock_files_are_kept(self):
        bad = self._write_lock(self.locks_dir, "broken.lock.json", raw="{not json", age_seconds=99999)
        other = self._write_lock(self.locks_dir, "notes.txt", raw="hi", age_seconds=99999)
        res = self._sweep(dry_run=False)
        self.assertEqual(res["skipped"]["unparsed"], 1)
        self.assertEqual(res["scanned"], 1, "only *.lock/*.lock.json files are scanned")
        self.assertTrue(bad.exists())
        self.assertTrue(other.exists())

    def test_07_missing_scan_dirs_are_tolerated(self):
        res = janitor.sweep(
            scan_dirs=[self.tmp / "no-such-dir", self.tmp / "also-missing"],
            archive_dir=self.archive_dir,
            grace_seconds=60,
            dry_run=False,
            now=self.now,
        )
        self.assertEqual(res["scanned"], 0)
        self.assertEqual(res["moved"], 0)

    def test_08_apply_is_idempotent(self):
        self._write_lock(self.locks_dir, "dead08.lock.json", {"pid": 99999}, age_seconds=7200)
        first = self._sweep(dry_run=False)
        second = self._sweep(dry_run=False)
        self.assertEqual(first["moved"], 1)
        self.assertEqual(second["scanned"], 0, "archive must be outside the scan set")
        self.assertEqual(second["moved"], 0)

    def test_09_grace_zero_archives_any_dead_pid(self):
        self._write_lock(self.locks_dir, "fresh.lock.json", {"pid": 99999}, age_seconds=1.0)
        res = self._sweep(dry_run=False, grace_seconds=0)
        self.assertEqual(res["moved"], 1)

    def test_10_started_at_newer_than_mtime_keeps_lock(self):
        payload = {"pid": 99999, "startedAt": "2999-01-01T00:00:00+00:00"}
        lock = self._write_lock(self.locks_dir, "future.lock.json", payload, age_seconds=99999)
        res = self._sweep(dry_run=False)
        self.assertEqual(res["skipped"]["grace"], 1, "newest evidence timestamp wins")
        self.assertTrue(lock.exists())

    def test_11_is_pid_alive_real_current_process(self):
        self._alive.stop()
        try:
            self.assertTrue(janitor.is_pid_alive(os.getpid()))
            self.assertFalse(janitor.is_pid_alive(-1))
        finally:
            self._alive.start()


if __name__ == "__main__":
    unittest.main()
