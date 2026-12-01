#!/usr/bin/env python3
"""codex_semaphore_guard.py — Semaphore & Distributed File Lock Guard for Thread Concurrency (Worker 3).

Per-thread ``active_writer.lock`` file semaphore under
``<queue_root>/<thread_id>/``:

- Atomic acquire/release via ``os.open(O_CREAT | O_EXCL | O_WRONLY)`` — the
  kernel decides the winner, so two acquirers can never both hold the lock
  (no check-then-create or temp+rename race, POSIX and Windows alike).
- Stale-lock GC: a lock whose mtime is older than ``stale_ttl_sec``
  (default 300s) is treated as abandoned. It is reclaimed lazily inside
  ``acquire`` on contention and proactively via ``collect_stale()``.
- ``touch()`` refreshes the lock mtime so a long-lived active writer is
  never GC'd while it is still working.
"""
from __future__ import annotations

from contextlib import contextmanager
import datetime as dt
import json
import os
from pathlib import Path
import time
from typing import Any, Dict, Generator, List, Optional

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_QUEUE_ROOT = REPO_ROOT / "data" / "agent-handoff" / "codex-queue"
LOCK_NAME = "active_writer.lock"
TMP_GLOB = "active_writer.tmp.*"


class ThreadSemaphoreGuard:
    """Thread-scoped binary semaphore backed by an atomic lock file."""

    def __init__(self, queue_root: Optional[Path] = None, stale_ttl_sec: float = 300.0):
        self.queue_root = Path(queue_root or DEFAULT_QUEUE_ROOT)
        self.stale_ttl_sec = stale_ttl_sec

    def _get_lock_file(self, thread_id: str) -> Path:
        base = self.queue_root / thread_id
        base.mkdir(parents=True, exist_ok=True)
        return base / LOCK_NAME

    def _is_stale(self, lock_file: Path, now: Optional[float] = None) -> bool:
        try:
            age = (now if now is not None else time.time()) - lock_file.stat().st_mtime
        except OSError:
            return False
        return age > self.stale_ttl_sec

    def _try_create_lock(self, lock_file: Path, payload: Dict[str, Any]) -> bool:
        """Atomically create the lock file; False when it already exists."""
        try:
            fd = os.open(str(lock_file), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except (FileExistsError, OSError):
            return False
        try:
            os.write(fd, json.dumps(payload).encode("utf-8"))
        finally:
            os.close(fd)
        return True

    def acquire(
        self,
        thread_id: str,
        owner: str = "caller",
        wait_sec: float = 0.0,
        poll_interval_sec: float = 0.05,
    ) -> bool:
        """Atomically acquire the active-writer lock for thread_id.

        A contended lock that is stale (mtime older than stale_ttl_sec) is
        collected and the create is retried. With wait_sec > 0 the attempt
        retries until the deadline; otherwise a live lock returns False.
        """
        lock_file = self._get_lock_file(thread_id)
        payload = {
            "thread_id": thread_id,
            "owner": owner,
            "pid": os.getpid(),
            "acquired_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        }
        deadline = time.monotonic() + max(0.0, wait_sec)
        while True:
            if self._try_create_lock(lock_file, payload):
                return True
            if self._is_stale(lock_file):
                try:
                    lock_file.unlink()
                except OSError:
                    pass
                continue
            if time.monotonic() >= deadline:
                return False
            time.sleep(poll_interval_sec)

    def release(self, thread_id: str) -> bool:
        """Release the active-writer lock for thread_id (idempotent)."""
        lock_file = self._get_lock_file(thread_id)
        try:
            lock_file.unlink(missing_ok=True)
            return True
        except OSError:
            return False

    def touch(self, thread_id: str) -> bool:
        """Refresh lock mtime so a live writer is not collected as stale."""
        lock_file = self._get_lock_file(thread_id)
        if not lock_file.exists():
            return False
        try:
            os.utime(str(lock_file), None)
            return True
        except OSError:
            return False

    def collect_stale(self, thread_id: Optional[str] = None) -> List[str]:
        """GC pass: remove lock files older than stale_ttl_sec.

        With thread_id only that thread's lock is inspected; otherwise every
        ``<queue_root>/<tid>/active_writer.lock`` is scanned. Returns the
        thread_ids whose stale lock was removed. Orphaned ``active_writer.tmp.*``
        staging files from older implementations are swept under the same TTL.
        """
        removed: List[str] = []
        now = time.time()
        if thread_id is not None:
            candidates = [self.queue_root / thread_id]
        elif self.queue_root.is_dir():
            candidates = [p for p in self.queue_root.iterdir() if p.is_dir()]
        else:
            return removed
        for thread_dir in candidates:
            lock_file = thread_dir / LOCK_NAME
            if lock_file.exists() and self._is_stale(lock_file, now):
                try:
                    lock_file.unlink()
                    removed.append(thread_dir.name)
                except OSError:
                    pass
            for tmp in thread_dir.glob(TMP_GLOB):
                if self._is_stale(tmp, now):
                    tmp.unlink(missing_ok=True)
        return removed

    @contextmanager
    def guard(self, thread_id: str, owner: str = "context") -> Generator[bool, None, None]:
        """Context manager to hold active writer semaphore lock."""
        acquired = self.acquire(thread_id, owner=owner)
        try:
            yield acquired
        finally:
            if acquired:
                self.release(thread_id)


if __name__ == "__main__":
    import sys

    sem = ThreadSemaphoreGuard()
    tid = "01a1ed6d-0c48-7183-bd98-2ad3b99ae58b"
    if "--gc" in sys.argv:
        print(f"Stale locks collected: {sem.collect_stale()}")
    else:
        with sem.guard(tid, owner="main-test") as ok:
            print(f"Acquired: {ok}")
        print("Released cleanly.")
