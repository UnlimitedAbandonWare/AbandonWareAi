#!/usr/bin/env python3
"""codex_thread_spooler.py — Codex App thread concurrency guard & message spooler.

Prevents 'already has an active writer' errors in codex_app:send_message_to_thread
by intercepting outbound calls, checking thread writer locks, spooling messages
into data/agent-handoff/codex-queue/<threadId>/, and flushing on idle.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
from pathlib import Path
import random
import sys
import time
from typing import Any, Callable, Dict, List, Optional

REPO_ROOT = Path(__file__).resolve().parents[1]
QUEUE_DIR = REPO_ROOT / "data" / "agent-handoff" / "codex-queue"
QUEUE_DIR.mkdir(parents=True, exist_ok=True)


class CodexThreadSpooler:
    """Manages thread-scoped message spooling and semaphore locking."""

    def __init__(self, queue_root: Optional[Path] = None):
        self.queue_root = queue_root or QUEUE_DIR
        self.queue_root.mkdir(parents=True, exist_ok=True)

    def _get_thread_dirs(self, thread_id: str) -> Dict[str, Path]:
        base = self.queue_root / thread_id
        pending = base / "pending"
        history = base / "history"
        lock_file = base / "active_writer.lock"
        pending.mkdir(parents=True, exist_ok=True)
        history.mkdir(parents=True, exist_ok=True)
        return {
            "base": base,
            "pending": pending,
            "history": history,
            "lock": lock_file,
        }

    def is_thread_busy(self, thread_id: str, stale_sec: float = 300.0) -> bool:
        """Check if thread currently has an active writer lock."""
        dirs = self._get_thread_dirs(thread_id)
        lock_file = dirs["lock"]
        if not lock_file.exists():
            return False

        try:
            mtime = lock_file.stat().st_mtime
            age = time.time() - mtime
            if age > stale_sec:
                # Lock is stale (timed out), automatically break it
                lock_file.unlink(missing_ok=True)
                return False
            return True
        except Exception:
            return False

    def acquire_lock(self, thread_id: str, owner_info: str = "orchestrator") -> bool:
        """Attempt to acquire active writer lock."""
        dirs = self._get_thread_dirs(thread_id)
        lock_file = dirs["lock"]
        if self.is_thread_busy(thread_id):
            return False

        try:
            payload = {
                "thread_id": thread_id,
                "owner": owner_info,
                "acquired_at": dt.datetime.now(dt.timezone.utc).isoformat(),
                "pid": os.getpid(),
            }
            lock_file.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            return True
        except Exception:
            return False

    def release_lock(self, thread_id: str) -> bool:
        """Release active writer lock."""
        dirs = self._get_thread_dirs(thread_id)
        lock_file = dirs["lock"]
        if lock_file.exists():
            try:
                lock_file.unlink(missing_ok=True)
                return True
            except Exception:
                return False
        return True

    def enqueue(self, thread_id: str, prompt: str, priority: int = 10, metadata: Optional[Dict[str, Any]] = None) -> Path:
        """Spool a message into the pending queue."""
        dirs = self._get_thread_dirs(thread_id)
        now_ts = int(time.time() * 1000)
        msg_id = f"msg_{now_ts}_{random.randint(1000, 9999)}"
        file_path = dirs["pending"] / f"{priority:02d}_{msg_id}.json"

        item = {
            "msg_id": msg_id,
            "thread_id": thread_id,
            "priority": priority,
            "prompt": prompt,
            "metadata": metadata or {},
            "enqueued_at": dt.datetime.now(dt.timezone.utc).isoformat(),
            "status": "QUEUED",
        }
        file_path.write_text(json.dumps(item, indent=2, ensure_ascii=False), encoding="utf-8")
        return file_path

    def get_pending(self, thread_id: str) -> List[Path]:
        """Get pending message files in priority/FIFO order."""
        dirs = self._get_thread_dirs(thread_id)
        files = sorted(dirs["pending"].glob("*.json"))
        return files

    def send_or_enqueue(
        self,
        thread_id: str,
        prompt: str,
        sender_func: Optional[Callable[[str, str], bool]] = None,
        priority: int = 10,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        Primary entry point:
        1. Check if thread has active writer.
        2. If busy, spool to disk and return SPOOLED_BUSY.
        3. If idle, acquire lock and invoke sender_func.
        4. If sender_func reports 'already has an active writer', spool to disk and mark lock.
        """
        if self.is_thread_busy(thread_id):
            enq_path = self.enqueue(thread_id, prompt, priority=priority, metadata=metadata)
            return {
                "outcome": "SPOOLED_BUSY",
                "thread_id": thread_id,
                "detail": f"Thread has active writer. Spooled to {enq_path.name}",
                "spool_file": str(enq_path),
            }

        # Thread appears idle, acquire lock
        if not self.acquire_lock(thread_id, owner_info=f"send_or_enqueue_pid_{os.getpid()}"):
            enq_path = self.enqueue(thread_id, prompt, priority=priority, metadata=metadata)
            return {
                "outcome": "SPOOLED_LOCK_COLLISION",
                "thread_id": thread_id,
                "detail": "Failed to acquire lock. Spooled to disk.",
                "spool_file": str(enq_path),
            }

        # Attempt actual send if sender_func provided
        if sender_func:
            try:
                success = sender_func(thread_id, prompt)
                if success:
                    # Record to history
                    dirs = self._get_thread_dirs(thread_id)
                    hist_path = dirs["history"] / f"direct_{int(time.time()*1000)}.json"
                    hist_data = {
                        "thread_id": thread_id,
                        "prompt": prompt,
                        "sent_at": dt.datetime.now(dt.timezone.utc).isoformat(),
                        "status": "SENT_DIRECT",
                    }
                    hist_path.write_text(json.dumps(hist_data, indent=2, ensure_ascii=False), encoding="utf-8")
                    return {
                        "outcome": "SENT_IMMEDIATE",
                        "thread_id": thread_id,
                        "detail": "Message dispatched directly.",
                    }
                else:
                    # Sender failed (likely active writer race)
                    enq_path = self.enqueue(thread_id, prompt, priority=priority, metadata=metadata)
                    return {
                        "outcome": "SPOOLED_DISPATCH_REJECTED",
                        "thread_id": thread_id,
                        "detail": "Sender rejected dispatch (active writer). Spooled to disk.",
                        "spool_file": str(enq_path),
                    }
            except Exception as e:
                err_msg = str(e)
                enq_path = self.enqueue(thread_id, prompt, priority=priority, metadata={"error": err_msg})
                return {
                    "outcome": "SPOOLED_EXCEPTION",
                    "thread_id": thread_id,
                    "detail": f"Sender exception: {err_msg}. Spooled to disk.",
                    "spool_file": str(enq_path),
                }
        else:
            # Mock or manual mode: mark sent
            return {
                "outcome": "SENT_NO_SENDER_CALLBACK",
                "thread_id": thread_id,
                "detail": "Lock acquired. No callback provided.",
            }

    def flush_thread(
        self,
        thread_id: str,
        sender_func: Optional[Callable[[str, str], bool]] = None,
        max_items: int = 10,
    ) -> List[Dict[str, Any]]:
        """Flush pending spooled messages when thread becomes idle."""
        results = []
        pending = self.get_pending(thread_id)
        if not pending:
            return results

        if self.is_thread_busy(thread_id):
            return [{"outcome": "FLUSH_DEFERRED_BUSY", "thread_id": thread_id, "pending_count": len(pending)}]

        dirs = self._get_thread_dirs(thread_id)

        for p_file in pending[:max_items]:
            try:
                data = json.loads(p_file.read_text(encoding="utf-8"))
            except Exception:
                continue

            # Acquire lock for transmission
            if not self.acquire_lock(thread_id, owner_info="flusher"):
                results.append({"outcome": "FLUSH_BLOCKED_LOCK", "file": p_file.name})
                break

            dispatched = True
            if sender_func:
                try:
                    dispatched = sender_func(thread_id, data["prompt"])
                except Exception:
                    dispatched = False

            if dispatched:
                # Move from pending to history
                data["dispatched_at"] = dt.datetime.now(dt.timezone.utc).isoformat()
                data["status"] = "DISPATCHED_FROM_SPOOL"
                hist_file = dirs["history"] / p_file.name
                hist_file.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
                p_file.unlink(missing_ok=True)
                self.release_lock(thread_id)
                results.append({"outcome": "FLUSHED_SUCCESS", "msg_id": data.get("msg_id"), "file": p_file.name})
            else:
                # Still busy or rejected: leave in pending, release lock
                self.release_lock(thread_id)
                results.append({"outcome": "FLUSH_REJECTED", "file": p_file.name})
                break

        return results

    def status_summary(self) -> Dict[str, Any]:
        """Return status summary of all managed thread queues."""
        threads = {}
        for d in self.queue_root.iterdir():
            if d.is_dir():
                tid = d.name
                busy = self.is_thread_busy(tid)
                pending_count = len(list((d / "pending").glob("*.json"))) if (d / "pending").exists() else 0
                history_count = len(list((d / "history").glob("*.json"))) if (d / "history").exists() else 0
                threads[tid] = {
                    "is_busy": busy,
                    "pending_count": pending_count,
                    "history_count": history_count,
                }
        return {
            "root": str(self.queue_root),
            "threads": threads,
            "total_threads": len(threads),
        }


def main():
    parser = argparse.ArgumentParser(description="Codex Thread Concurrency Guard & Spooler")
    subparsers = parser.add_subparsers(dest="command", required=True)

    # status
    parser_status = subparsers.add_parser("status", help="Show queue status")
    parser_status.add_argument("--thread-id", help="Filter by thread ID")

    # enqueue / send
    parser_send = subparsers.add_parser("send", help="Send prompt or spool if busy")
    parser_send.add_argument("--thread-id", required=True, help="Target thread ID")
    parser_send.add_argument("--prompt", required=True, help="Prompt text")
    parser_send.add_argument("--priority", type=int, default=10, help="Priority (lower = higher prio)")

    # flush
    parser_flush = subparsers.add_parser("flush", help="Flush pending messages for idle threads")
    parser_flush.add_argument("--thread-id", help="Target thread ID (default: all)")

    # unlock
    parser_unlock = subparsers.add_parser("unlock", help="Force release thread active writer lock")
    parser_unlock.add_argument("--thread-id", required=True, help="Thread ID to unlock")

    args = parser.parse_args()
    spooler = CodexThreadSpooler()

    if args.command == "status":
        summary = spooler.status_summary()
        if args.thread_id:
            th = summary["threads"].get(args.thread_id, {"is_busy": False, "pending_count": 0, "history_count": 0})
            print(json.dumps({args.thread_id: th}, indent=2))
        else:
            print(json.dumps(summary, indent=2))

    elif args.command == "send":
        res = spooler.send_or_enqueue(args.thread_id, args.prompt, priority=args.priority)
        print(json.dumps(res, indent=2))

    elif args.command == "flush":
        if args.thread_id:
            res = spooler.flush_thread(args.thread_id)
            print(json.dumps({args.thread_id: res}, indent=2))
        else:
            summary = spooler.status_summary()
            all_res = {}
            for tid in summary["threads"].keys():
                all_res[tid] = spooler.flush_thread(tid)
            print(json.dumps(all_res, indent=2))

    elif args.command == "unlock":
        ok = spooler.release_lock(args.thread_id)
        print(f"Unlocked thread {args.thread_id}: {ok}")


if __name__ == "__main__":
    main()
