"""Collects and normalizes per-turn browser, SSE, session restore, and debug trace evidence."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

from .redaction import REPO_ROOT, atomic_write_json, hash12, redact_obj, safe_var_path

SCRIPTS_DIR = REPO_ROOT / "scripts"


def extract_trace_facts(trace_obj: dict[str, Any] | None) -> dict[str, Any]:
    """Normalize AnswerExecutionTrace facts without inventing missing observations."""
    if not isinstance(trace_obj, dict):
        return {}
    facts = trace_obj.get("facts") if isinstance(trace_obj.get("facts"), dict) else trace_obj
    out: dict[str, Any] = {}
    for key, val in facts.items():
        if isinstance(val, (str, int, float, bool)) or val is None:
            out[str(key)] = val
    if isinstance(trace_obj.get("searches"), list):
        out["searchesCount"] = len(trace_obj["searches"])
        out["searchProviders"] = sorted({
            str(row.get("provider") or row.get("engine") or "unknown")
            for row in trace_obj["searches"] if isinstance(row, dict)
        })
        out["searchStatuses"] = [
            row.get("httpStatus") for row in trace_obj["searches"]
            if isinstance(row, dict) and row.get("httpStatus") is not None
        ]
    return redact_obj(out)


def lookup_server_debug_trace(session_id: str | None) -> dict[str, Any] | None:
    """Query existing scripts/chat_session_debug_export.py if local trace exists."""
    if not session_id:
        return None
    script = SCRIPTS_DIR / "chat_session_debug_export.py"
    if not script.is_file():
        return None
    try:
        proc = subprocess.run(
            [sys.executable, "-B", str(script), "show", str(session_id), "--compact-json", "--tail", "40"],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return redact_obj(json.loads(proc.stdout.splitlines()[-1]))
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return None
    return None


def to_dynamic_rag_row(scenario_id: str, turn_obs: dict[str, Any]) -> dict[str, Any]:
    """Build a row compatible with scripts/dynamic_rag_benchmark.py comparison."""
    facts = turn_obs.get("traceFacts") or {}
    return {
        "scenarioId": f"{scenario_id}#T{turn_obs.get('turn', 0)}",
        "observedProvider": facts.get("observedProvider") or turn_obs.get("observedProvider"),
        "observedModel": facts.get("observedModel") or turn_obs.get("observedModel"),
        "facts": facts,
        "metrics": {
            "ttftMs": turn_obs.get("firstTokenMs"),
            "firstBodyMs": turn_obs.get("firstBodyMs"),
            "totalLatencyMs": turn_obs.get("totalMs"),
            "presentationMs": turn_obs.get("presentationMs"),
        },
    }


def save_scenario_bundle(run_dir: Path, scenario_id: str, bundle: dict[str, Any]) -> Path:
    """Write a redacted scenario conversation+trace artifact under var/."""
    safe_dir = safe_var_path(run_dir)
    out_path = safe_dir / f"{scenario_id}.json"
    cleaned = redact_obj(bundle)
    if cleaned.get("chatSessionId"):
        cleaned.setdefault("chatSessionIdHash", hash12(str(cleaned["chatSessionId"])))
    atomic_write_json(out_path, cleaned)
    return out_path
