#!/usr/bin/env python3
"""codex_signal_connector.py — Orchestra Signal Bus Bridge (Worker 5).

Broadcasts spooler lifecycle events (THREAD_BUSY, MSG_SPOOLED, IDLE_DETECTED,
FLUSH_COMPLETED) onto the awx.orchestra-signal.v1 bus via
scripts/orchestra_signal.py so grokbot/codex/agy workers stay synchronized.
Fail-soft: emission never raises and never blocks the spool/flush path.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
from pathlib import Path
import subprocess
import sys
from typing import Any, Dict, Optional

REPO_ROOT = Path(__file__).resolve().parents[1]
SIGNAL_PY = REPO_ROOT / "scripts" / "orchestra_signal.py"
DEFAULT_THREAD_ID = "01a1ed6d-0c48-7183-bd98-2ad3b99ae58b"

# Canonical spooler lifecycle event kinds broadcast on the bus.
EVENT_THREAD_BUSY = "THREAD_BUSY"
EVENT_MSG_SPOOLED = "MSG_SPOOLED"
EVENT_IDLE_DETECTED = "IDLE_DETECTED"
EVENT_FLUSH_COMPLETED = "FLUSH_COMPLETED"
EVENT_KINDS = (
    EVENT_THREAD_BUSY,
    EVENT_MSG_SPOOLED,
    EVENT_IDLE_DETECTED,
    EVENT_FLUSH_COMPLETED,
)

# Default priority per event kind; a busy writer is time-sensitive.
EVENT_PRIORITIES = {
    EVENT_THREAD_BUSY: "P0",
    EVENT_MSG_SPOOLED: "P1",
    EVENT_IDLE_DETECTED: "P1",
    EVENT_FLUSH_COMPLETED: "P1",
}


class CodexSignalConnector:
    """Emits awx.orchestra-signal.v1 signals for queue/lock lifecycle events."""

    def __init__(
        self,
        script_path: Optional[Path] = None,
        sender: str = "devin",
        target: str = "grokbot",
    ):
        self.signal_py = Path(script_path or SIGNAL_PY)
        self.sender = sender
        self.target = target
        self.last_result: Optional[Dict[str, Any]] = None

    def emit_event(
        self,
        event_kind: str,
        thread_id: str,
        summary: str,
        details: Optional[Dict[str, Any]] = None,
        priority: Optional[str] = None,
    ) -> bool:
        """Publish one orchestra signal; returns True when the bus accepted it."""
        self.last_result = None
        if not self.signal_py.exists():
            return False

        notes = f"Event: {event_kind}\nThreadId: {thread_id}\nTimestamp: {dt.datetime.now(dt.timezone.utc).isoformat()}"
        if details:
            notes += f"\nDetails: {json.dumps(details, ensure_ascii=False)}"

        cmd = [
            sys.executable,
            "-B",
            str(self.signal_py),
            "new",
            "--from",
            self.sender,
            "--to",
            self.target,
            "--kind",
            "devin-signal",
            "--lane",
            "DEVIN",
            "--priority",
            priority or EVENT_PRIORITIES.get(event_kind, "P1"),
            "--evidence-tier",
            "확인됨",
            "--summary",
            f"[{event_kind}] {summary[:60]}",
            "--notes",
            notes,
        ]
        try:
            res = subprocess.run(
                cmd,
                cwd=str(REPO_ROOT),
                check=False,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
            )
            if res.returncode != 0:
                return False
            try:
                self.last_result = json.loads(res.stdout)
            except ValueError:
                self.last_result = {"raw": (res.stdout or "").strip()[:200]}
            return True
        except Exception:
            return False

    # Named broadcast helpers keep every worker on the same event vocabulary.
    def notify_thread_busy(
        self,
        thread_id: str,
        summary: str = "Active writer present; dispatch deferred to spool",
        details: Optional[Dict[str, Any]] = None,
    ) -> bool:
        return self.emit_event(EVENT_THREAD_BUSY, thread_id, summary, details)

    def notify_message_spooled(
        self,
        thread_id: str,
        msg_id: Optional[str] = None,
        pending_count: Optional[int] = None,
        summary: Optional[str] = None,
        details: Optional[Dict[str, Any]] = None,
    ) -> bool:
        payload = dict(details or {})
        if msg_id is not None:
            payload["msg_id"] = msg_id
        if pending_count is not None:
            payload["pending_count"] = pending_count
        text = summary or f"Message spooled to pending queue (msg_id={msg_id or 'n/a'})"
        return self.emit_event(EVENT_MSG_SPOOLED, thread_id, text, payload)

    def notify_idle_detected(
        self,
        thread_id: str,
        summary: str = "Writer lock released; thread idle, flush may proceed",
        details: Optional[Dict[str, Any]] = None,
    ) -> bool:
        return self.emit_event(EVENT_IDLE_DETECTED, thread_id, summary, details)

    def notify_flush_completed(
        self,
        thread_id: str,
        flushed_count: Optional[int] = None,
        remaining_count: Optional[int] = None,
        summary: Optional[str] = None,
        details: Optional[Dict[str, Any]] = None,
    ) -> bool:
        payload = dict(details or {})
        if flushed_count is not None:
            payload["flushed_count"] = flushed_count
        if remaining_count is not None:
            payload["remaining_count"] = remaining_count
        text = summary or f"Spool flush completed (flushed={flushed_count}, remaining={remaining_count})"
        return self.emit_event(EVENT_FLUSH_COMPLETED, thread_id, text, payload)


def main() -> int:
    parser = argparse.ArgumentParser(description="Orchestra Signal Bus Bridge for the codex spooler fleet")
    parser.add_argument("--event", choices=EVENT_KINDS, default=None, help="lifecycle event to broadcast")
    parser.add_argument("--thread-id", default=DEFAULT_THREAD_ID)
    parser.add_argument("--summary", default=None)
    parser.add_argument("--details", default=None, help="JSON object merged into signal notes")
    parser.add_argument("--priority", choices=("P0", "P1", "P2"), default=None)
    parser.add_argument("--self-test", action="store_true", help="broadcast all four lifecycle events once")
    args = parser.parse_args()

    connector = CodexSignalConnector()
    details = None
    if args.details:
        try:
            details = json.loads(args.details)
        except ValueError:
            details = {"raw_details": args.details}

    if args.self_test:
        stamp = dt.datetime.now(dt.timezone.utc).strftime("%H%M%S")
        results = {
            EVENT_THREAD_BUSY: connector.notify_thread_busy(
                args.thread_id, summary=f"self-test busy broadcast {stamp}"
            ),
            EVENT_MSG_SPOOLED: connector.notify_message_spooled(
                args.thread_id, msg_id=f"msg_selftest_{stamp}", pending_count=1
            ),
            EVENT_IDLE_DETECTED: connector.notify_idle_detected(
                args.thread_id, summary=f"self-test idle broadcast {stamp}"
            ),
            EVENT_FLUSH_COMPLETED: connector.notify_flush_completed(
                args.thread_id, flushed_count=1, remaining_count=0
            ),
        }
        print(json.dumps(results, indent=2))
        return 0 if all(results.values()) else 1

    if not args.event:
        parser.error("pass --event <kind> or --self-test")
    ok = connector.emit_event(
        event_kind=args.event,
        thread_id=args.thread_id,
        summary=args.summary or f"{args.event} broadcast",
        details=details,
        priority=args.priority,
    )
    print(json.dumps({"event": args.event, "emitted": ok, "result": connector.last_result}, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
