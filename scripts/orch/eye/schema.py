#!/usr/bin/env python3
"""Canonical schemas, 13-state definitions, redaction, and deterministic hashing for Agent Eye."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import importlib.util
import json
import ntpath
from pathlib import Path
import re
from typing import Any

SNAPSHOT_SCHEMA = "awx.agent-eye.snapshot.v1"
DELTA_SCHEMA = "awx.agent-eye.delta.v1"
ADMISSION_SCHEMA = "awx.agent-eye.admission.v1"
SERVER_GUARD_SCHEMA = "awx.agent-eye.server-guard.v1"

CANONICAL_STATES: tuple[str, ...] = (
    "RUNNING",
    "IDLE",
    "QUEUED",
    "WAITING",
    "BLOCKED",
    "RATE_LIMITED",
    "UNRESPONSIVE",
    "DELIVERY_UNKNOWN",
    "RETURNED",
    "VERIFYING",
    "COMPLETED",
    "FAILED",
    "UNKNOWN",
)

LEGACY_TO_CANONICAL: dict[str, str] = {
    "RUNNING": "RUNNING",
    "ACTIVE": "RUNNING",
    "DISPATCHING": "RUNNING",
    "IDLE": "IDLE",
    "PENDING": "QUEUED",
    "QUEUED": "QUEUED",
    "SUBMITTING": "QUEUED",
    "READY": "WAITING",
    "WAITING": "WAITING",
    "CLAIM_WAIT": "WAITING",
    "BLOCKED": "BLOCKED",
    "ACCESS_HOLD": "BLOCKED",
    "REGISTRATION_HOLD": "BLOCKED",
    "HOLD": "BLOCKED",
    "RATE_LIMITED": "RATE_LIMITED",
    "UNRESPONSIVE": "UNRESPONSIVE",
    "DELIVERY_UNKNOWN": "DELIVERY_UNKNOWN",
    "SOL_DELIVERY_HOLD": "DELIVERY_UNKNOWN",
    "UNOBSERVED": "DELIVERY_UNKNOWN",
    "NEEDS_CONFIRM": "RETURNED",
    "RETURNED": "RETURNED",
    "DONE": "RETURNED",
    "REVIEW": "VERIFYING",
    "VERIFYING": "VERIFYING",
    "PASS": "COMPLETED",
    "COMPLETED": "COMPLETED",
    "VERIFIED": "COMPLETED",
    "FAILED": "FAILED",
    "FAIL": "FAILED",
    "CANCELLED": "FAILED",
    "STOPPED": "FAILED",
    "UNKNOWN": "UNKNOWN",
}

VOLATILE_HASH_KEYS: frozenset[str] = frozenset({
    "collectedAtUtc",
    "collectedEpochMs",
    "elapsedMs",
    "ageMs",
    "ttlMs",
    "stale",
    "cacheHit",
    "snapshotSeq",
    "stateHash",
})

_SECRET_KV_RE = re.compile(
    r"(?i)\b(api[_-]?key|token|secret|password|passwd|client[_-]?secret|"
    r"access[_-]?token|authorization|bearer)\b(\s*[=:]\s*)([^\s\"',;]+)"
)
_BEARER_RE = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._\-+/=]{8,}")
_RAW_TOKEN_RE = re.compile(
    r"\b(?:sk-[A-Za-z0-9_-]{10,}|ghp_[A-Za-z0-9]{20,}|xox[bp]-[A-Za-z0-9-]{10,}|AKIA[0-9A-Z]{16})\b"
)
_URL_CRED_RE = re.compile(r"(https?://)[^\s/@:]+:[^\s/@]+@", re.I)
_SOL_OUTPUT_RE = re.compile(r'(?:^|\s)-o\s+(?:"([^"]+)"|([^\s"]+))')
_SOL_OUTPUT_PLACEHOLDER = "<managed-result>"


def sol_output_key(path: str | Path) -> str:
    """Fingerprint the exact output path supplied by the local SOL launcher."""
    normalized = ntpath.normcase(ntpath.normpath(path))
    if not ntpath.isabs(normalized) or ntpath.basename(normalized) != "last_message.md":
        return ""
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def redact_sol_process_argv(argv: list[str]) -> tuple[str, list[str]]:
    """Mask the output argument while preserving argv-level secret redaction."""
    if "-o" not in argv[:-1]:
        return "", argv
    index = argv.index("-o") + 1
    key = sol_output_key(argv[index])
    if not key:
        return "", argv
    return key, [*argv[:index], _SOL_OUTPUT_PLACEHOLDER, *argv[index + 1:]]


def redact_sol_process_output(command_line: str) -> tuple[str, str]:
    """Return the output fingerprint and mask its path before snippet projection."""
    match = _SOL_OUTPUT_RE.search(command_line)
    if not match:
        return "", command_line
    start, end = match.span(1 if match.group(1) is not None else 2)
    key = sol_output_key(command_line[start:end])
    if not key:
        return "", command_line
    return key, command_line[:start] + _SOL_OUTPUT_PLACEHOLDER + command_line[end:]


def _load_pex_redact() -> Any:
    root = Path(__file__).resolve().parents[3]
    cand = root / "proc-toolkit" / "pex" / "redact" / "redact.py"
    if not cand.is_file():
        return None
    try:
        spec = importlib.util.spec_from_file_location("agent_eye_pex_redact", cand)
        if not spec or not spec.loader:
            return None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod
    except Exception:
        return None


_PEX_REDACT = _load_pex_redact()


def utc_now_iso() -> str:
    """Return current UTC ISO-8601 timestamp."""
    return datetime.now(timezone.utc).isoformat()


def utc_epoch_ms() -> int:
    """Return current UTC epoch in integer milliseconds."""
    return int(datetime.now(timezone.utc).timestamp() * 1000)


def redact_text(text: Any, max_len: int = 240) -> str:
    """Mask secret flags, tokens, bearer headers, and URL credentials."""
    raw = str(text or "")
    if not raw:
        return ""
    masked = _URL_CRED_RE.sub(r"\1***:***@", raw)
    masked = _BEARER_RE.sub("Bearer ***", masked)
    masked = _SECRET_KV_RE.sub(r"\1\2***", masked)
    masked = _RAW_TOKEN_RE.sub("***", masked)
    if "-cp " in masked or "-classpath " in masked:
        masked = re.sub(r"(-cp|-classpath)\s+\S+", r"\1 [classpath]", masked)
    return masked[:max_len] + ("..." if len(masked) > max_len else "")


def redact_argv(argv: list[str] | tuple[str, ...] | None, max_len: int = 220) -> str:
    """Redact command-line token list using proc-toolkit/pex/redact when available."""
    if not argv:
        return ""
    items = [str(x) for x in argv]
    if _PEX_REDACT is not None and callable(getattr(_PEX_REDACT, "redact_cmdline", None)):
        try:
            items = [str(x) for x in _PEX_REDACT.redact_cmdline(items)]
        except Exception:
            pass
    return redact_text(" ".join(items), max_len=max_len)


def _strip_volatile(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {
            str(k): _strip_volatile(v)
            for k, v in sorted(obj.items(), key=lambda kv: str(kv[0]))
            if str(k) not in VOLATILE_HASH_KEYS
        }
    if isinstance(obj, list):
        return [_strip_volatile(x) for x in obj]
    if isinstance(obj, float):
        return round(obj, 2)
    return obj


def compute_state_hash(snapshot: dict[str, Any]) -> str:
    """Compute normalized SHA-256 hex prefix excluding timestamps/timings."""
    cleaned = _strip_volatile(snapshot)
    encoded = json.dumps(cleaned, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()[:24]


def fit_utf8_budget(
    payload: dict[str, Any],
    cap_bytes: int,
    trim_keys: tuple[str, ...] = (),
    core_keys: tuple[str, ...] = (
        "ok",
        "schema",
        "view",
        "snapshotSeq",
        "stateHash",
        "collectedAtUtc",
        "stale",
        "admission",
        "canonicalStateCounts",
    ),
) -> dict[str, Any]:
    """Ensure formatted JSON UTF-8 byte length stays within cap_bytes without dropping core state."""
    limit = max(256, int(cap_bytes))
    doc = dict(payload)

    def size_of(candidate: dict[str, Any]) -> int:
        return len(json.dumps(candidate, ensure_ascii=False, indent=2).encode("utf-8"))

    if size_of(doc) <= limit:
        return doc
    doc["truncated"] = True
    omitted = int(doc.get("omittedCount") or 0)
    for key in trim_keys:
        val = doc.get(key)
        while isinstance(val, list) and val and size_of(doc) > limit:
            val = val[:-1]
            omitted += 1
            doc[key] = val
            doc["omittedCount"] = omitted
    for key in trim_keys:
        if size_of(doc) <= limit:
            break
        if key in doc:
            doc.pop(key, None)
            omitted += 1
            doc["omittedCount"] = omitted
    if size_of(doc) <= limit:
        return doc

    # Second pass: preserve cursor + admission core while shedding secondary top-level fields.
    core_set = set(core_keys) | {"truncated", "omittedCount"}
    for key in list(doc.keys()):
        if size_of(doc) <= limit:
            break
        if key not in core_set:
            doc.pop(key, None)
            omitted += 1
            doc["omittedCount"] = omitted
    if size_of(doc) <= limit:
        return doc

    # Third pass: trim optional non-cursor core scalars (age/ttl/timestamps) and shrink admission strings.
    for drop_key in ("collectedAtUtc", "canonicalStateCounts"):
        if size_of(doc) <= limit:
            break
        if drop_key in doc:
            doc.pop(drop_key, None)
            omitted += 1
            doc["omittedCount"] = omitted
    if isinstance(doc.get("admission"), dict) and size_of(doc) > limit:
        adm = doc["admission"]
        doc["admission"] = {
            k: adm.get(k)
            for k in ("mode", "constraint", "effectiveSlots", "action")
            if k in adm
        }
    if size_of(doc) <= limit:
        return doc

    # Last-resort minimal stub still preserves snapshotSeq, stateHash, and bounded admission if possible.
    stub = {
        "ok": bool(doc.get("ok", True)),
        "schema": doc.get("schema", SNAPSHOT_SCHEMA),
        "view": doc.get("view", "summary"),
        "snapshotSeq": doc.get("snapshotSeq"),
        "stateHash": doc.get("stateHash"),
        "truncated": True,
        "reason": "wire_budget_exceeded",
        "capBytes": limit,
    }
    if size_of(stub) <= limit:
        return stub
    return {
        "ok": bool(doc.get("ok", True)),
        "schema": doc.get("schema", SNAPSHOT_SCHEMA),
        "truncated": True,
        "reason": "wire_budget_exceeded",
        "capBytes": limit,
    }
