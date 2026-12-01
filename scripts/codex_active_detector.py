#!/usr/bin/env python3
"""codex_active_detector.py — Preflight Active-Writer State Detector (Worker 2).

Interposes right before ``codex_app:send_message_to_thread``: checks the
thread's Active Writer / Busy state in well under 10 ms (a single filesystem
``stat``) so the caller can divert to the local spool instead of hitting the
'already has an active writer' error (~401ms wasted round-trip).

Decision surface:

- ``is_active_writer_present(tid)`` — live (non-stale) writer lock held.
- ``is_busy(tid)``              — protocol-level 'thread busy' == live lock.
- ``preflight_send(tid)``       — the interceptor: returns a SEND/SPOOL
                                  decision dict with measured elapsed_ms.
- ``wait_for_idle(tid, ...)``   — bounded backoff poll for post-busy retry.

The check path never creates directories or files — a preflight read must be
side-effect free. ``get_lock_file`` still mkdirs for callers that write the
lock (kept for backward compatibility).
"""
from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
import time
from typing import Any, Dict, Optional

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_QUEUE_ROOT = REPO_ROOT / "data" / "agent-handoff" / "codex-queue"
LOCK_NAME = "active_writer.lock"


class ActiveWriterDetector:
    """Detects active writer presence or busy status before dispatch."""

    def __init__(self, queue_root: Optional[Path] = None, stale_ttl_sec: float = 300.0):
        self.queue_root = Path(queue_root or DEFAULT_QUEUE_ROOT)
        self.stale_ttl_sec = stale_ttl_sec

    def _lock_path(self, thread_id: str) -> Path:
        """Pure path join — no mkdir; safe for the hot read path."""
        return self.queue_root / thread_id / LOCK_NAME

    def get_lock_file(self, thread_id: str) -> Path:
        """Lock path for writers (creates the thread dir). Read paths use _lock_path."""
        base = self.queue_root / thread_id
        base.mkdir(parents=True, exist_ok=True)
        return base / LOCK_NAME

    def is_active_writer_present(self, thread_id: str) -> bool:
        """Return True if active writer lock exists and is within TTL."""
        lock_file = self._lock_path(thread_id)
        try:
            age = time.time() - lock_file.stat().st_mtime
        except OSError:
            return False
        return age <= self.stale_ttl_sec

    def is_busy(self, thread_id: str) -> bool:
        """True when the thread is busy: a live active-writer lock is held."""
        return self.is_active_writer_present(thread_id)

    def preflight_send(self, thread_id: str) -> Dict[str, Any]:
        """Sub-10ms interceptor to run right before codex_app:send_message_to_thread.

        ``send_now`` True  -> safe to call send_message_to_thread immediately.
        ``send_now`` False -> divert to the local spool; calling send now would
                              burn ~401ms and return 'already has an active writer'.
        """
        start = time.perf_counter()
        busy = self.is_busy(thread_id)
        elapsed_ms = (time.perf_counter() - start) * 1000.0
        return {
            "thread_id": thread_id,
            "active_writer": busy,
            "busy": busy,
            "send_now": not busy,
            "decision": "SPOOL" if busy else "SEND",
            "elapsed_ms": round(elapsed_ms, 3),
            "checked_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        }

    def wait_for_idle(
        self,
        thread_id: str,
        timeout_sec: float = 5.0,
        poll_interval_sec: float = 0.2,
    ) -> bool:
        """Poll until thread becomes idle or timeout is reached."""
        start = time.time()
        while time.time() - start < timeout_sec:
            if not self.is_active_writer_present(thread_id):
                return True
            time.sleep(poll_interval_sec)
        return False


if __name__ == "__main__":
    detector = ActiveWriterDetector()
    tid = "01a1ed6d-0c48-7183-bd98-2ad3b99ae58b"
    print(json.dumps(detector.preflight_send(tid), indent=2))
