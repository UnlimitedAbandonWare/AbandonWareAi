# -*- coding: utf-8 -*-
"""errnorm impl-4: small normalizer stages chained into one pipeline.

Each stage inspects a raw error record and returns an error_class or None.
The first stage that claims the record wins; a record no stage claims falls
through to `schema` (D2: matching failure -> schema).
"""
from __future__ import annotations

import re

ERROR_CLASSES = ("crash", "zombie", "timeout", "permission", "schema")

_PID_RE = re.compile(r"\bpid[\s:=#]*([0-9]{1,7})\b", re.IGNORECASE)
_PORT_RE = re.compile(r"\bport[\s:=#]*([0-9]{1,5})\b", re.IGNORECASE)
_UID_RE = re.compile(r"\bS-1-5-[0-9][0-9\-]*\b")

_PERM_WORDS = (
    "denied", "winerror 5", "forbidden", "permission", "eacces",
    "eperm", "not permitted", "unauthorized", "access is",
)
_TIMEOUT_WORDS = (
    "timeout", "timed out", "deadline", "exceeded", "hang",
    "unresponsive", "stalled", "no response", "elapsed",
)
_ZOMBIE_WORDS = (
    "zombie", "orphan", "defunct", "not running", "no longer alive",
    "still bound", "dead-holder", "leftover", "stale pid", "reaped",
)
_CRASH_WORDS = (
    "exception", "unhandled", "traceback", "crash", "segfault",
    "null pid", "panic", "assert", "fault", "abort", "raise",
)


def int_or_none(value) -> int | None:
    try:
        if value is None or isinstance(value, bool):
            return None
        if isinstance(value, float) and not value.is_integer():
            return None
        return int(value)
    except (TypeError, ValueError):
        return None


def extract_ids(text) -> tuple:
    pid = port = uid = None
    if isinstance(text, str):
        m = _PID_RE.search(text)
        if m:
            pid = int(m.group(1))
        m = _PORT_RE.search(text)
        if m:
            port = int(m.group(1))
        m = _UID_RE.search(text)
        if m:
            uid = m.group(0)
    return pid, port, uid


def mkerr(klass: str, message: str, pid=None, port=None, uid=None) -> dict:
    if klass not in ERROR_CLASSES:
        raise ValueError(f"unknown error_class {klass!r}")
    return {
        "error_class": klass,
        "message": (message or "")[:400],
        "pid": pid,
        "port": port,
        "uid": uid,
    }


def _has(text, words) -> bool:
    t = text.lower() if isinstance(text, str) else ""
    return any(w in t for w in words)


# --- pipeline stages: (record, ctx) -> error_class | None ---

def stage_shape(rec, ctx):
    """Non-dict records and non-string text fields are malformed."""
    if not isinstance(rec, dict):
        return "schema"
    text = rec.get("text")
    if text is not None and not isinstance(text, str):
        return "schema"
    return None


def stage_denied(rec, ctx):
    pid = int_or_none(rec.get("pid"))
    if pid is not None and pid in ctx.get("denied", ()):
        return "permission"
    if _has(rec.get("text"), _PERM_WORDS):
        return "permission"
    return None


def stage_timeout(rec, ctx):
    if _has(rec.get("text"), _TIMEOUT_WORDS):
        return "timeout"
    return None


def stage_zombie(rec, ctx):
    pid = int_or_none(rec.get("pid"))
    if pid is not None and pid in ctx.get("dead", ()):
        return "zombie"
    if _has(rec.get("text"), _ZOMBIE_WORDS):
        return "zombie"
    return None


def stage_crash(rec, ctx):
    if "pid" in rec and rec.get("pid") is None:
        return "crash"
    if _has(rec.get("text"), _CRASH_WORDS):
        return "crash"
    return None


PIPELINE = (stage_shape, stage_denied, stage_timeout, stage_zombie, stage_crash)


def normalize_raw_record(rec, ctx=None) -> dict:
    """Run the pipeline; unmatched/malformed records become `schema`."""
    ctx = ctx or {}
    klass = None
    if isinstance(rec, dict):
        for stage in PIPELINE:
            klass = stage(rec, ctx)
            if klass:
                break
    else:
        klass = "schema"
    if not klass:
        klass = "schema"

    text = rec.get("text") if isinstance(rec, dict) else None
    pid = int_or_none(rec.get("pid")) if isinstance(rec, dict) else None
    port = int_or_none(rec.get("port")) if isinstance(rec, dict) else None
    uid = rec.get("uid") if isinstance(rec, dict) and isinstance(rec.get("uid"), str) else None
    t_pid, t_port, t_uid = extract_ids(text)

    if isinstance(text, str) and text.strip():
        message = text.strip()
    else:
        message = f"raw error record unclassifiable -> schema ({type(rec).__name__})"
    return mkerr(
        klass,
        message,
        pid=pid if pid is not None else t_pid,
        port=port if port is not None else t_port,
        uid=uid if uid is not None else t_uid,
    )
