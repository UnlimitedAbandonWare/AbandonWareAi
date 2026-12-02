#!/usr/bin/env python3
"""codex_spool_engine.py — Local Spool Storage Engine for Codex Thread Queue (Worker 1)."""
from __future__ import annotations

import datetime as dt
import itertools
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import uuid
from typing import Any, Dict, List, Optional

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_QUEUE_ROOT = REPO_ROOT / "data" / "agent-handoff" / "codex-queue"


class SpoolQueueEngine:
    """Manages file-based queue persistence and strict FIFO/priority ordering.

    Layout: <queue_root>/<thread_id>/pending/*.json and .../history/*.json.
    Filenames are {prio:02d}_{ts_ns:020d}_{seq:06d}_{msg_id}.json so a plain
    lexicographic sort yields priority-then-FIFO order. Writes are staged in
    a temp file and atomically replaced; corrupt pending files are quarantined
    to history instead of stalling the queue.
    """

    def __init__(self, queue_root: Optional[Path] = None):
        self.queue_root = Path(queue_root or DEFAULT_QUEUE_ROOT)
        self.queue_root.mkdir(parents=True, exist_ok=True)
        self._seq_lock = threading.Lock()
        self._seq = itertools.count()

    def _get_dirs(self, thread_id: str) -> Dict[str, Path]:
        base = self.queue_root / thread_id
        pending = base / "pending"
        history = base / "history"
        pending.mkdir(parents=True, exist_ok=True)
        history.mkdir(parents=True, exist_ok=True)
        return {"base": base, "pending": pending, "history": history}

    @staticmethod
    def _priority_key(priority: Any) -> int:
        """Filename sort key: clamp to 2 digits; real value stays in payload."""
        try:
            return max(0, min(99, int(priority)))
        except (TypeError, ValueError):
            return 10

    @staticmethod
    def _atomic_write_json(path: Path, payload: Dict[str, Any]) -> None:
        staged = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=path.parent,
                prefix=path.name + ".", suffix=".tmp", delete=False,
            ) as handle:
                staged = Path(handle.name)
                handle.write(json.dumps(payload, indent=2, ensure_ascii=False))
            os.replace(staged, path)
            staged = None
        finally:
            if staged is not None:
                staged.unlink(missing_ok=True)

    def _pending_files(self, pending_dir: Path) -> List[Path]:
        return sorted(p for p in pending_dir.glob("*.json") if p.is_file())

    def _quarantine(self, dirs: Dict[str, Path], target: Path, reason: str) -> None:
        """Move an unreadable/duplicate pending file to history so it cannot stall the queue."""
        try:
            quarantined = {
                "msg_id": target.stem,
                "status": "CORRUPT_QUARANTINED",
                "reason": reason,
                "quarantined_at": dt.datetime.now(dt.timezone.utc).isoformat(),
            }
            hist_path = dirs["history"] / target.name
            if hist_path.exists():
                hist_path = dirs["history"] / f"{target.stem}.dup{uuid.uuid4().hex[:6]}.json"
            self._atomic_write_json(hist_path, quarantined)
        except OSError:
            pass
        target.unlink(missing_ok=True)

    def push(
        self,
        thread_id: str,
        prompt: str,
        priority: int = 10,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Path:
        """Enqueue message into pending directory; concurrent pushes never collide."""
        dirs = self._get_dirs(thread_id)
        with self._seq_lock:
            ts_ns = time.time_ns()
            seq = next(self._seq)
        msg_id = f"msg_{ts_ns}_{seq:06d}_{uuid.uuid4().hex[:8]}"
        filename = f"{self._priority_key(priority):02d}_{ts_ns:020d}_{seq:06d}_{msg_id}.json"
        target_path = dirs["pending"] / filename

        now_iso = dt.datetime.now(dt.timezone.utc).isoformat()
        payload = {
            "msg_id": msg_id,
            "thread_id": thread_id,
            "priority": priority,
            "prompt": prompt,
            "metadata": metadata or {},
            "timestamp": now_iso,
            "enqueued_at": now_iso,
            "seq": seq,
            "status": "QUEUED",
        }
        self._atomic_write_json(target_path, payload)
        return target_path

    def peek(self, thread_id: str) -> Optional[Dict[str, Any]]:
        """Peek highest-priority oldest message without removing."""
        dirs = self._get_dirs(thread_id)
        for f in self._pending_files(dirs["pending"]):
            try:
                return json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
        return None

    def list_pending(self, thread_id: str) -> List[Dict[str, Any]]:
        """Return pending payloads in dispatch order (corrupt entries skipped)."""
        dirs = self._get_dirs(thread_id)
        out = []
        for f in self._pending_files(dirs["pending"]):
            try:
                out.append(json.loads(f.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                continue
        return out

    def pop(self, thread_id: str) -> Optional[Dict[str, Any]]:
        """Pop highest-priority oldest message and archive it to history.

        Corrupt files are quarantined to history and skipped; a file that was
        claimed by a concurrent consumer is skipped rather than failing.
        """
        dirs = self._get_dirs(thread_id)
        for target in self._pending_files(dirs["pending"]):
            try:
                data = json.loads(target.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                self._quarantine(dirs, target, f"unreadable:{exc.__class__.__name__}")
                continue
            data["popped_at"] = dt.datetime.now(dt.timezone.utc).isoformat()
            data["status"] = "PROCESSED"
            hist_path = dirs["history"] / target.name
            if hist_path.exists():
                hist_path = dirs["history"] / f"{target.stem}.dup{uuid.uuid4().hex[:6]}.json"
            try:
                self._atomic_write_json(hist_path, data)
                target.unlink()
            except OSError:
                # Lost the claim race to another consumer; try the next file.
                continue
            return data
        return None

    def count(self, thread_id: str) -> int:
        """Count pending messages."""
        dirs = self._get_dirs(thread_id)
        return len(self._pending_files(dirs["pending"]))

    def history_count(self, thread_id: str) -> int:
        """Count archived (processed/quarantined) messages."""
        dirs = self._get_dirs(thread_id)
        return len(list(dirs["history"].glob("*.json")))


if __name__ == "__main__":
    eng = SpoolQueueEngine()
    test_id = "01a1ed6d-0c48-7183-bd98-2ad3b99ae58b"
    p = eng.push(test_id, "Engine self-test message", priority=5)
    print(f"Pushed to: {p.name}, total pending: {eng.count(test_id)}")
    popped = eng.pop(test_id)
    print(f"Popped msg_id: {popped['msg_id'] if popped else 'None'}, remaining: {eng.count(test_id)}")
