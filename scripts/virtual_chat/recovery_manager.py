"""Checkpoint, interruption recovery, and safe failure classification."""
from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .redaction import atomic_write_json, safe_var_path

QUOTA_OR_AUTH_RE = re.compile(r"\b(?:401|403|429)\b|rate[_-]?limit|usage[_-]?limit|quota|unauthorized|forbidden", re.I)
TIMEOUT_RE = re.compile(r"timeout|timed[_\s-]?out|deadline", re.I)
TRANSPORT_RE = re.compile(r"dropped|econnreset|socket|broken pipe|unexpected_content_type|network_error|sse", re.I)


def classify_termination(
    *,
    http_status: int | None = None,
    error_text: str = "",
    timed_out: bool = False,
    transport_dropped: bool = False,
    clean_complete: bool = False,
) -> str:
    """Distinguish provider limits (no retry) vs local timeout vs transport drop vs clean completion."""
    if http_status in (401, 403, 429) or QUOTA_OR_AUTH_RE.search(error_text or ""):
        return "PROVIDER_LIMIT_NO_RETRY"
    if timed_out or TIMEOUT_RE.search(error_text or ""):
        return "LOCAL_TIMEOUT"
    if transport_dropped or TRANSPORT_RE.search(error_text or ""):
        return "TRANSPORT_DROP"
    if clean_complete:
        return "CLEAN_COMPLETE"
    if http_status is not None and http_status >= 400:
        return f"HTTP_{http_status}"
    return "UNCLASSIFIED_FAILURE"


class RecoveryCheckpoint:
    """Persistent checkpoint enabling resume, skip-completed, and failed-only re-runs."""

    def __init__(self, run_dir: Path, run_id: str, target_url: str, git_head: str = "") -> None:
        self.run_dir = safe_var_path(run_dir)
        self.path = self.run_dir / "checkpoint.json"
        self.run_id = run_id
        self.state = self._load_or_init(target_url, git_head)

    def _load_or_init(self, target_url: str, git_head: str) -> dict[str, Any]:
        if self.path.is_file():
            try:
                loaded = json.loads(self.path.read_text(encoding="utf-8-sig"))
                if isinstance(loaded, dict) and loaded.get("schema") == "awx.virtual-chat-checkpoint.v1":
                    return loaded
            except (OSError, ValueError):
                pass
        doc = {
            "schema": "awx.virtual-chat-checkpoint.v1",
            "runId": self.run_id,
            "targetUrl": target_url,
            "gitHead": git_head,
            "createdAtUtc": datetime.now(timezone.utc).isoformat(),
            "updatedAtUtc": datetime.now(timezone.utc).isoformat(),
            "status": "ACTIVE",
            "haltedReason": None,
            "scenarios": {},
        }
        atomic_write_json(self.path, doc)
        return doc

    def save(self) -> None:
        self.state["updatedAtUtc"] = datetime.now(timezone.utc).isoformat()
        atomic_write_json(self.path, self.state)

    def completed_ids(self) -> set[str]:
        return {
            sid for sid, row in (self.state.get("scenarios") or {}).items()
            if isinstance(row, dict) and row.get("status") == "PASS"
        }

    def failed_ids(self) -> set[str]:
        return {
            sid for sid, row in (self.state.get("scenarios") or {}).items()
            if isinstance(row, dict) and row.get("status") in {"FAIL", "ERROR", "STOPPED_LIMIT", "PARTIAL"}
        }

    def should_run(self, scenario_id: str, *, resume: bool = False, only_failed: bool = False) -> bool:
        if only_failed:
            existing = (self.state.get("scenarios") or {}).get(scenario_id)
            return existing is None or existing.get("status") != "PASS"
        if resume:
            return scenario_id not in self.completed_ids()
        return True

    def record_scenario(
        self,
        scenario_id: str,
        *,
        status: str,
        last_turn: int,
        termination_class: str,
        artifact_path: str,
        chat_session_id: str | None = None,
        codex_session_id: str | None = None,
    ) -> None:
        self.state.setdefault("scenarios", {})[scenario_id] = {
            "status": status,
            "lastCompletedTurn": last_turn,
            "terminationClass": termination_class,
            "artifactPath": artifact_path,
            "chatSessionId": chat_session_id,
            "codexSessionId": codex_session_id,
            "updatedAtUtc": datetime.now(timezone.utc).isoformat(),
        }
        if termination_class == "PROVIDER_LIMIT_NO_RETRY":
            self.state["status"] = "HALTED_PROVIDER_LIMIT"
            self.state["haltedReason"] = f"{scenario_id}:provider_401_403_429_no_retry"
        self.save()

    def mark_finished(self) -> None:
        if self.state.get("status") != "HALTED_PROVIDER_LIMIT":
            self.state["status"] = "COMPLETED"
        self.save()


def wait_for_target_reconnect(url: str, *, retries: int = 3, delay_sec: float = 1.5, timeout_sec: float = 5.0) -> dict[str, Any]:
    """Wait safely for browser/server target availability after restart or reconnect."""
    attempts = 0
    last_reason = ""
    for _ in range(max(1, retries)):
        attempts += 1
        try:
            req = urllib.request.Request(url, method="GET", headers={"User-Agent": "virtual-chat-recover/1.0"})
            with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
                if resp.status == 200:
                    return {"reconnected": True, "attempts": attempts, "httpStatus": 200}
                last_reason = f"http_{resp.status}"
        except urllib.error.HTTPError as exc:
            last_reason = f"http_{exc.code}"
            if exc.code in (401, 403, 429):
                return {"reconnected": False, "attempts": attempts, "httpStatus": exc.code, "noRetry": True}
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_reason = type(exc).__name__
        time.sleep(delay_sec)
    return {"reconnected": False, "attempts": attempts, "reason": last_reason}
