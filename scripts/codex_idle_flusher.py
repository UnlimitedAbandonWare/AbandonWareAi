#!/usr/bin/env python3
"""codex_idle_flusher.py — Autonomous Idle Flusher Daemon (Worker 4)."""
from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
import random
import sys
import time
from typing import Any, Callable, Dict, List, Optional

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts"))

from codex_active_detector import ActiveWriterDetector
from codex_semaphore_guard import ThreadSemaphoreGuard
from codex_spool_engine import SpoolQueueEngine

DEFAULT_BASE_DELAY_SEC = 0.5
DEFAULT_MAX_DELAY_SEC = 30.0
DEFAULT_JITTER_RATIO = 0.5


class AutonomousIdleFlusher:
    """Monitors idle transitions and flushes spooled messages in order.

    Sequential delivery keeps the base ``interval_sec`` cadence while a round
    makes progress. Stalled rounds — writer reappeared, lock collision, or
    sender rejection — switch to exponential backoff with jitter
    (``base * 2**stall`` capped at ``max_delay_sec``, uniform ±``jitter_ratio``
    spread) so retries are spaced out instead of hammering the sender or
    racing a flapping writer. The streak resets on the first productive round.
    """

    def __init__(
        self,
        queue_root: Optional[Path] = None,
        base_delay_sec: float = DEFAULT_BASE_DELAY_SEC,
        max_delay_sec: float = DEFAULT_MAX_DELAY_SEC,
        jitter_ratio: float = DEFAULT_JITTER_RATIO,
    ):
        self.engine = SpoolQueueEngine(queue_root=queue_root)
        self.detector = ActiveWriterDetector(queue_root=queue_root)
        self.guard = ThreadSemaphoreGuard(queue_root=queue_root)
        self.base_delay_sec = float(base_delay_sec)
        self.max_delay_sec = float(max_delay_sec)
        self.jitter_ratio = float(jitter_ratio)
        self._stall_streak: Dict[str, int] = {}

    def backoff_delay(self, thread_id: str) -> float:
        """Exponential backoff with symmetric jitter for the current stall streak."""
        streak = self._stall_streak.get(thread_id, 0)
        delay = min(self.max_delay_sec, self.base_delay_sec * (2 ** streak))
        spread = delay * self.jitter_ratio
        return max(0.0, delay + random.uniform(-spread, spread))

    def _note_stall(self, thread_id: str) -> int:
        streak = self._stall_streak.get(thread_id, 0) + 1
        self._stall_streak[thread_id] = streak
        return streak

    def _note_progress(self, thread_id: str) -> None:
        self._stall_streak[thread_id] = 0

    def flush_once(
        self,
        thread_id: str,
        sender_func: Optional[Callable[[str, str], bool]] = None,
        max_batch: int = 5,
    ) -> List[Dict[str, Any]]:
        """Flush up to max_batch pending messages if thread is currently idle."""
        results = []
        if self.detector.is_active_writer_present(thread_id):
            return [{"outcome": "DEFERRED_ACTIVE_WRITER", "pending_count": self.engine.count(thread_id)}]

        pending_count = self.engine.count(thread_id)
        if pending_count == 0:
            return [{"outcome": "NO_PENDING_MESSAGES"}]

        flushed = 0
        while flushed < max_batch and self.engine.count(thread_id) > 0:
            # Recheck idle before each item
            if self.detector.is_active_writer_present(thread_id):
                results.append({"outcome": "INTERRUPTED_BY_ACTIVE_WRITER", "flushed_count": flushed})
                break

            with self.guard.guard(thread_id, owner="flusher") as acquired:
                if not acquired:
                    results.append({"outcome": "LOCK_COLLISION", "flushed_count": flushed})
                    break

                item = self.engine.pop(thread_id)
                if not item:
                    break

                success = True
                if sender_func:
                    try:
                        success = sender_func(thread_id, item["prompt"])
                    except Exception:
                        success = False

                if success:
                    flushed += 1
                    results.append({"outcome": "FLUSHED_SUCCESS", "msg_id": item["msg_id"]})
                else:
                    # Push back to pending if rejected by sender; retry_count
                    # feeds the loop-level exponential backoff.
                    meta = item.get("metadata")
                    metadata = dict(meta) if isinstance(meta, dict) else {}
                    metadata["retry"] = True
                    metadata["retry_count"] = int(metadata.get("retry_count", 0)) + 1
                    self.engine.push(thread_id, item["prompt"], priority=item.get("priority", 10), metadata=metadata)
                    results.append({
                        "outcome": "REJECTED_REQUEUED",
                        "msg_id": item["msg_id"],
                        "retry_count": metadata["retry_count"],
                    })
                    break

        return results

    def flush_loop(
        self,
        thread_id: str,
        duration_sec: float = 10.0,
        interval_sec: float = 0.5,
        sender_func: Optional[Callable[[str, str], bool]] = None,
    ) -> List[Dict[str, Any]]:
        """Loop for duration_sec, periodically flushing when idle.

        Productive rounds poll every interval_sec; stalled rounds sleep an
        exponentially backed-off, jittered delay (never below interval_sec,
        never past the loop deadline).
        """
        start = time.time()
        aggregated = []
        while time.time() - start < duration_sec:
            res = self.flush_once(thread_id, sender_func=sender_func)
            progressed = False
            for r in res:
                outcome = r.get("outcome")
                if outcome in ("FLUSHED_SUCCESS", "REJECTED_REQUEUED"):
                    aggregated.append(r)
                if outcome == "FLUSHED_SUCCESS":
                    progressed = True
            if self.engine.count(thread_id) == 0:
                self._note_progress(thread_id)
                break
            if progressed:
                self._note_progress(thread_id)
                delay = interval_sec
            else:
                delay = max(interval_sec, self.backoff_delay(thread_id))
                self._note_stall(thread_id)
            remaining = duration_sec - (time.time() - start)
            if remaining <= 0:
                break
            time.sleep(min(delay, remaining))
        return aggregated


if __name__ == "__main__":
    flusher = AutonomousIdleFlusher()
    tid = "01a1ed6d-0c48-7183-bd98-2ad3b99ae58b"
    res = flusher.flush_once(tid)
    print(f"Flush check: {res}")
