#!/usr/bin/env python3
"""Parse Grok CLI json/streaming-json outputs, classify errors, build <2.4KB evidence & <=1200-char handoffs.

Stdlib only; Windows cp949-safe.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
from typing import Any

try:
    from cli_subagent_interface import ErrorClass, NON_RETRYABLE_ERRORS
    from grok_cli_policy import redact_grok_text
except ImportError:
    from scripts.cli_subagent_interface import ErrorClass, NON_RETRYABLE_ERRORS
    from scripts.grok_cli_policy import redact_grok_text

MAX_PACKET_BYTES = 2400
MAX_COMPACTION_CHARS = 1200

_HTTP_STATUS_RE = re.compile(r"(?im)(?:\bHTTP(?:/\d(?:\.\d)?)?\s+|\"status_code\"\s*:\s*|\bstatus\s*[:=]\s*)(401|403|429)\b")
_AUTH_TEXT_RE = re.compile(r"(?i)(?:unauthorized|invalid[_ ]api[_ ]key|not logged in|authentication required|forbidden|access denied|\b401\b|\b403\b)")
_RATE_TEXT_RE = re.compile(r"(?i)(?:rate[_ -]?limit|too many requests|usage limit|quota exhausted|weekly pool|\b429\b)")
_GROQ_TEXT_RE = re.compile(r"(?i)(?:groq_api_forbidden|api\.groq\.com|GROQ_API_KEY)")


def parse_grok_output(raw_stdout: str, raw_stderr: str = "") -> dict[str, Any]:
    """Parse Grok CLI `--output-format json` or `streaming-json` output."""
    docs: list[dict[str, Any]] = []
    text = (raw_stdout or "").strip()
    if text.startswith("{"):
        try:
            obj = json.loads(text)
            if isinstance(obj, dict):
                docs = [obj]
        except ValueError:
            docs = []
    if not docs and text:
        for line in text.splitlines():
            cand = line.strip()
            if not cand.startswith("{"):
                continue
            try:
                obj = json.loads(cand)
                if isinstance(obj, dict):
                    docs.append(obj)
            except ValueError:
                continue

    chosen: dict[str, Any] = {}
    for doc in reversed(docs):
        if doc.get("type") == "result" or ("sessionId" in doc and "stopReason" in doc):
            chosen = doc
            break
    if not chosen and docs:
        chosen = docs[-1]

    reply_text = ""
    for key in ("text", "result", "message", "output"):
        val = chosen.get(key)
        if isinstance(val, str) and val.strip():
            reply_text = redact_grok_text(val, limit=4000)
            break

    model_usage = chosen.get("modelUsage") if isinstance(chosen.get("modelUsage"), dict) else {}
    models = sorted(str(k) for k in model_usage.keys() if str(k).strip())
    usage = chosen.get("usage") if isinstance(chosen.get("usage"), dict) else None
    is_error = bool(chosen.get("is_error") or chosen.get("error"))
    error_text = redact_grok_text(
        str(chosen.get("error") or chosen.get("errorMessage") or raw_stderr or ""),
        limit=1200,
    )
    return {
        "parsed": bool(chosen),
        "sessionId": str(chosen.get("sessionId") or ""),
        "requestId": str(chosen.get("requestId") or ""),
        "stopReason": str(chosen.get("stopReason") or ""),
        "numTurns": chosen.get("num_turns"),
        "models": models,
        "usage": usage,
        "modelUsage": model_usage,
        "totalCostUsd": chosen.get("total_cost_usd"),
        "isError": is_error,
        "text": reply_text,
        "errorText": error_text,
    }


def classify_grok_failure(
    *,
    exit_code: int | None,
    stdout: str = "",
    stderr: str = "",
    timed_out: bool = False,
    exit_confirmed: bool = True,
    is_error: bool = False,
    reason: str = "",
) -> tuple[ErrorClass, int | None, bool, str]:
    """Classify Grok failure into (ErrorClass, http_status, retry_safe, normalized_reason)."""
    err_surface = f"{reason}\n{stderr}".strip()
    if _GROQ_TEXT_RE.search(err_surface):
        return ErrorClass.GROQ_API_FORBIDDEN, None, False, "groq_api_forbidden"
    if not exit_confirmed and exit_code is None and not timed_out:
        return ErrorClass.REMOTE_STATE_UNKNOWN, None, False, reason or "remote_state_unknown"
    if timed_out or exit_code == 124:
        if not exit_confirmed:
            return ErrorClass.REMOTE_STATE_UNKNOWN, None, False, "timeout_stop_unconfirmed"
        return ErrorClass.LOCAL_WAIT_TIMEOUT, None, True, "local_wait_timeout"
    if "scope" in reason or "mutation" in reason:
        return ErrorClass.SCOPE_CONFLICT, None, False, reason or "scope_conflict"
    if exit_code == 0 and exit_confirmed and not is_error and not reason:
        return ErrorClass.NONE, None, False, ""

    combined = f"{err_surface}\n{stdout}"
    if _GROQ_TEXT_RE.search(combined):
        return ErrorClass.GROQ_API_FORBIDDEN, None, False, "groq_api_forbidden"

    http_status: int | None = None
    if exit_code in (401, 403, 429):
        http_status = exit_code
    else:
        m = _HTTP_STATUS_RE.search(combined)
        if m:
            http_status = int(m.group(1))

    if http_status in (401, 403) or _AUTH_TEXT_RE.search(combined):
        code = http_status if http_status in (401, 403) else 401
        return ErrorClass.AUTH_ERROR, code, False, f"auth_error_{code}"
    if http_status == 429 or _RATE_TEXT_RE.search(combined):
        return ErrorClass.RATE_LIMIT, 429, False, "rate_limit_429"
    if exit_code == 0 and exit_confirmed:
        return ErrorClass.NONE, None, False, ""
    return ErrorClass.EXECUTION_ERROR, http_status, True, reason or f"grok_exit_{exit_code}"


def build_sol_evidence_packet(
    *,
    run_id: str,
    commander: str,
    provider: str,
    status: str,
    summary: str,
    changed_files: list[dict[str, Any]] | None = None,
    acceptance: list[dict[str, Any]] | None = None,
    session_id: str = "",
    models: list[str] | None = None,
    error_class: ErrorClass = ErrorClass.NONE,
    cap_bytes: int = MAX_PACKET_BYTES,
) -> dict[str, Any]:
    """Build a redacted <2.4KB evidence packet compatible with awx.sol-packet.v1."""
    cap = max(800, min(MAX_PACKET_BYTES, int(cap_bytes)))
    packet: dict[str, Any] = {
        "packetVersion": "awx.sol-packet.v1",
        "runId": run_id,
        "commander": commander,
        "provider": provider,
        "status": status,
        "errorClass": error_class.value,
        "sessionId": session_id,
        "models": list(models or [])[:4],
        "summary": redact_grok_text(summary, limit=600),
        "changedFiles": list(changed_files or [])[:6],
        "acceptance": list(acceptance or [])[:6],
    }

    def _size() -> int:
        return len(json.dumps(packet, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))

    for key in ("models", "acceptance"):
        if _size() <= cap:
            break
        packet[key] = packet[key][:2]
    while len(packet["summary"]) > 120 and _size() > cap:
        packet["summary"] = packet["summary"][: len(packet["summary"]) // 2]
    while packet["changedFiles"] and _size() > cap:
        packet["changedFiles"] = packet["changedFiles"][:-1]
    return packet


def compress_handoff_context(
    *,
    old_run_id: str,
    goal: str,
    reason: str,
    verified_facts: list[str] | None = None,
    remaining_acceptance: list[str] | None = None,
    preimages: dict[str, str | None] | None = None,
    limit: int = MAX_COMPACTION_CHARS,
) -> str:
    """Create a <=1200-char compacted handoff context referencing replaces=<old_run_id>."""
    cap = max(256, min(MAX_COMPACTION_CHARS, int(limit)))
    lines = [
        f"replaces={old_run_id} | reason={redact_grok_text(reason, limit=80)}",
        f"goal={redact_grok_text(goal, limit=240)}",
    ]
    if verified_facts:
        joined = "; ".join(redact_grok_text(item, limit=120) for item in verified_facts[:4] if item)
        if joined:
            lines.append(f"verified={joined}")
    if remaining_acceptance:
        rem = "; ".join(redact_grok_text(item, limit=100) for item in remaining_acceptance[:4] if item)
        if rem:
            lines.append(f"remaining={rem}")
    if preimages:
        digest = hashlib.sha256(json.dumps(preimages, sort_keys=True).encode("utf-8")).hexdigest()[:16]
        lines.append(f"preimageHash={digest} files={len(preimages)}")
    text = "\n".join(lines)
    return text[:cap]


def retry_eligibility(error_class: ErrorClass) -> bool:
    return error_class not in NON_RETRYABLE_ERRORS
