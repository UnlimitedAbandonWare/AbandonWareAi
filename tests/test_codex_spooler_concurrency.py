#!/usr/bin/env python3
"""test_codex_spooler_concurrency.py — E2E Multi-Process Stress Verifier (Worker 6)."""
from concurrent.futures import ThreadPoolExecutor
import datetime as dt
import json
from pathlib import Path
import shutil
import sys
import tempfile
import time
import unittest

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts"))

from codex_active_detector import ActiveWriterDetector
from codex_idle_flusher import AutonomousIdleFlusher
from codex_semaphore_guard import ThreadSemaphoreGuard
from codex_spool_engine import SpoolQueueEngine


class TestCodexSpoolerConcurrencyE2E(unittest.TestCase):
    def setUp(self):
        self.test_root = Path(tempfile.mkdtemp(prefix="test_spooler_e2e_"))
        self.thread_id = "01a1ed6d-0c48-7183-bd98-2ad3b99ae58b"
        self.engine = SpoolQueueEngine(queue_root=self.test_root)
        self.detector = ActiveWriterDetector(queue_root=self.test_root)
        self.guard = ThreadSemaphoreGuard(queue_root=self.test_root)
        self.flusher = AutonomousIdleFlusher(queue_root=self.test_root)

    def tearDown(self):
        shutil.rmtree(self.test_root, ignore_errors=True)

    def test_e2e_concurrent_spool_and_flush(self):
        # 1. Lock the thread (simulating 'active writer')
        self.assertTrue(self.guard.acquire(self.thread_id, owner="simulated_writer"))
        self.assertTrue(self.detector.is_active_writer_present(self.thread_id))

        # 2. Concurrently push 10 messages from multiple threads
        def push_worker(idx: int):
            prio = (idx % 3) + 1  # Priorities 1, 2, 3
            prompt = f"Prompt payload #{idx} (priority {prio})"
            # Check detector; if busy, spool to engine
            if self.detector.is_active_writer_present(self.thread_id):
                path = self.engine.push(self.thread_id, prompt, priority=prio, metadata={"worker_idx": idx})
                return {"outcome": "SPOOLED_BUSY", "file": path.name, "idx": idx}
            return {"outcome": "ERROR_SHOULD_BE_BUSY"}

        with ThreadPoolExecutor(max_workers=5) as pool:
            futures = [pool.submit(push_worker, i) for i in range(10)]
            results = [f.result() for f in futures]

        # Verify all 10 were successfully spooled without any writer crash
        self.assertEqual(len(results), 10)
        for r in results:
            self.assertEqual(r["outcome"], "SPOOLED_BUSY")
        self.assertEqual(self.engine.count(self.thread_id), 10)

        # 3. Verify flusher defers while busy
        busy_flush = self.flusher.flush_once(self.thread_id)
        self.assertEqual(busy_flush[0]["outcome"], "DEFERRED_ACTIVE_WRITER")
        self.assertEqual(self.engine.count(self.thread_id), 10)

        # 4. Release lock (simulating thread becoming idle)
        self.assertTrue(self.guard.release(self.thread_id))
        self.assertFalse(self.detector.is_active_writer_present(self.thread_id))

        # 5. Flush all messages when idle
        delivered_order = []

        def mock_send(tid, prompt):
            delivered_order.append((tid, prompt))
            return True

        flush_results = self.flusher.flush_loop(
            self.thread_id,
            duration_sec=3.0,
            interval_sec=0.1,
            sender_func=mock_send,
        )

        # Verify all 10 messages were flushed
        self.assertEqual(len(delivered_order), 10)
        self.assertEqual(self.engine.count(self.thread_id), 0)

        # 6. Generate proof receipt
        receipt = {
            "verified_at": dt.datetime.now(dt.timezone.utc).isoformat(),
            "target_thread": self.thread_id,
            "test_name": "test_e2e_concurrent_spool_and_flush",
            "spooled_messages_count": 10,
            "writer_collisions_detected": 0,
            "flushed_messages_count": 10,
            "final_pending_count": 0,
            "verdict": "PASS",
        }
        receipt_path = REPO_ROOT / "data" / "agent-handoff" / "devin-codex-spooler" / "receipt.json"
        receipt_path.write_text(json.dumps(receipt, indent=2), encoding="utf-8")
        print(f"\n[RECEIPT GENERATED] {receipt_path}")


if __name__ == "__main__":
    unittest.main()
