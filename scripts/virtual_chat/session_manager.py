"""Session correlation, browser profile integration, and isolation verification."""
from __future__ import annotations

import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .redaction import REPO_ROOT, atomic_write_json, hash12, safe_var_path

DEFAULT_PROFILE_NAME = "virtual-chat-test"


class SessionTracker:
    """Separately tracks virtualRunId, codexSessionId (CLI), and AbandonWareAi chatSessionId."""

    def __init__(self, run_dir: Path, *, target_url: str, git_head: str = "") -> None:
        self.run_dir = safe_var_path(run_dir)
        self.target_url = target_url
        self.git_head = git_head
        self.ledger_path = self.run_dir / "sessions.json"
        self.records: list[dict[str, Any]] = []
        if self.ledger_path.is_file():
            try:
                loaded = json.loads(self.ledger_path.read_text(encoding="utf-8-sig"))
                if isinstance(loaded.get("sessions"), list):
                    self.records = loaded["sessions"]
            except (OSError, ValueError):
                self.records = []

    def record_session(
        self,
        *,
        virtual_run_id: str,
        scenario_id: str,
        persona_id: str,
        chat_session_id: Any,
        codex_session_id: str | None = None,
        request_ids: list[str] | None = None,
        isolated_session_id: Any = None,
        reload_verified: bool | None = None,
        deleted_after_test: bool | None = None,
    ) -> dict[str, Any]:
        """Persist one session correlation record without mixing Codex and Chat session IDs."""
        entry = {
            "recordedAtUtc": datetime.now(timezone.utc).isoformat(),
            "virtualRunId": virtual_run_id,
            "scenarioId": scenario_id,
            "personaId": persona_id,
            "codexSessionId": codex_session_id or None,
            "chatSessionId": str(chat_session_id) if chat_session_id is not None else None,
            "chatSessionIdHash": hash12(str(chat_session_id)) if chat_session_id is not None else None,
            "isolatedChatSessionId": str(isolated_session_id) if isolated_session_id is not None else None,
            "requestIds": [str(r) for r in (request_ids or []) if r],
            "targetUrl": self.target_url,
            "gitHead": self.git_head,
            "reloadVerified": reload_verified,
            "deletedAfterTest": deleted_after_test,
        }
        self.records = [r for r in self.records if not (r.get("virtualRunId") == virtual_run_id and r.get("scenarioId") == scenario_id)]
        self.records.append(entry)
        atomic_write_json(self.ledger_path, {"schema": "awx.virtual-chat-sessions.v1", "sessions": self.records})
        return entry


def check_profile_status(url: str, profile: str = DEFAULT_PROFILE_NAME) -> dict[str, Any]:
    """Query existing scripts/vibe_browser_session.py non-destructively."""
    script = REPO_ROOT / "scripts" / "vibe_browser_session.py"
    if not script.is_file():
        return {"ok": False, "reason": "vibe_browser_session_missing"}
    proc = subprocess.run(
        [sys.executable, "-B", str(script), "status", "--url", url, "--profile", profile, "--json"],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=15,
    )
    try:
        return json.loads((proc.stdout or "").splitlines()[-1])
    except (IndexError, ValueError):
        return {"ok": proc.returncode == 0, "rc": proc.returncode}


def verify_cross_session_isolation(
    session_a_canary: str,
    session_b_answer: str,
    session_b_history: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Ensure no canary secret/token from session A appears in session B output or restored history."""
    canary = str(session_a_canary or "").strip()
    if not canary:
        return {"checked": False, "isolated": None, "reason": "empty_canary"}
    in_answer = canary in str(session_b_answer or "")
    hist_blob = json.dumps(session_b_history or {}, ensure_ascii=False)
    in_history = canary in hist_blob
    return {
        "checked": True,
        "isolated": not (in_answer or in_history),
        "leakedInAnswer": in_answer,
        "leakedInHistory": in_history,
    }
