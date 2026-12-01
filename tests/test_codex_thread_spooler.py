#!/usr/bin/env python3
"""test_codex_thread_spooler.py — Unit tests for CodexThreadSpooler."""
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts"))

from codex_thread_spooler import CodexThreadSpooler


class TestCodexThreadSpooler(unittest.TestCase):
    def setUp(self):
        self.test_dir = Path(tempfile.mkdtemp(prefix="test_spooler_"))
        self.spooler = CodexThreadSpooler(queue_root=self.test_dir)
        self.thread_id = "01a1ed6d-0c48-7183-bd98-2ad3b99ae58b"

    def tearDown(self):
        shutil.rmtree(self.test_dir, ignore_errors=True)

    def test_spool_when_busy(self):
        # 1. Acquire lock to simulate active writer
        self.assertTrue(self.spooler.acquire_lock(self.thread_id, owner_info="active_run"))
        self.assertTrue(self.spooler.is_thread_busy(self.thread_id))

        # 2. Attempt to send while busy -> should SPOOL_BUSY without raising error
        res = self.spooler.send_or_enqueue(
            thread_id=self.thread_id,
            prompt="Parent orchestration update for SAME websearch SOL implementation role",
            priority=5,
        )
        self.assertEqual(res["outcome"], "SPOOLED_BUSY")
        self.assertTrue(Path(res["spool_file"]).exists())

        # Check pending queue
        pending = self.spooler.get_pending(self.thread_id)
        self.assertEqual(len(pending), 1)

    def test_flush_when_idle(self):
        # 1. Acquire lock and spool 2 messages
        self.spooler.acquire_lock(self.thread_id)
        self.spooler.send_or_enqueue(self.thread_id, "Msg 1: Prio 10", priority=10)
        self.spooler.send_or_enqueue(self.thread_id, "Msg 2: Prio 01", priority=1)

        # Pending count should be 2
        pending = self.spooler.get_pending(self.thread_id)
        self.assertEqual(len(pending), 2)
        # Prio 1 file should be sorted before Prio 10
        self.assertTrue(pending[0].name.startswith("01_"))

        # Flush while still busy -> deferred
        res_busy = self.spooler.flush_thread(self.thread_id)
        self.assertEqual(res_busy[0]["outcome"], "FLUSH_DEFERRED_BUSY")

        # 2. Release lock (thread becomes idle)
        self.spooler.release_lock(self.thread_id)
        self.assertFalse(self.spooler.is_thread_busy(self.thread_id))

        # Mock dispatch function
        dispatched_messages = []

        def mock_sender(tid, prompt):
            dispatched_messages.append((tid, prompt))
            return True

        # 3. Flush now -> should dispatch in order
        flush_res = self.spooler.flush_thread(self.thread_id, sender_func=mock_sender)
        self.assertEqual(len(flush_res), 2)
        self.assertEqual(flush_res[0]["outcome"], "FLUSHED_SUCCESS")
        self.assertEqual(flush_res[1]["outcome"], "FLUSHED_SUCCESS")

        # Verify dispatched order: Prio 01 first, then Prio 10
        self.assertEqual(dispatched_messages[0][1], "Msg 2: Prio 01")
        self.assertEqual(dispatched_messages[1][1], "Msg 1: Prio 10")

        # Pending should now be empty
        self.assertEqual(len(self.spooler.get_pending(self.thread_id)), 0)

    def test_status_summary(self):
        self.spooler.enqueue(self.thread_id, "Test prompt")
        summary = self.spooler.status_summary()
        self.assertIn(self.thread_id, summary["threads"])
        self.assertEqual(summary["threads"][self.thread_id]["pending_count"], 1)


if __name__ == "__main__":
    unittest.main()
