# -*- coding: utf-8 -*-
"""errnorm impl-5: weighted-evidence classifier for raw error records.

Each record earns a score per error_class; the argmax wins with a fixed
deterministic tie-break order. Structural defects (non-dict record,
non-string text field, nothing recognizable) push `schema`.
"""
from __future__ import annotations

import re

ERROR_CLASSES = ("crash", "zombie", "timeout", "permission", "schema")
TIE_ORDER = ("permission", "timeout", "zombie", "crash", "schema")

_PID_RE = re.compile(r"\bpid[\s:=#]*([0-9]{1,7})\b", re.IGNORECASE)
_PORT_RE = re.compile(r"\bport[\s:=#]*([0-9]{1,5})\b", re.IGNORECASE)
_UID_RE = re.compile(r"\bS-1-5-[0-9][0-9\-]*\b")

_KEYWORDS = {
    "permission": (
        "denied", "winerror 5", "forbidden", "permission", "eacces",
        "eperm", "not permitted", "unauthorized", "access is",
    ),
    "timeout": (
        "timeout", "timed out", "deadline", "exceeded", "unresponsive",
        "stalled", "no response", "hang", "elapsed",
    ),
    "zombie": (
        "zombie", "orphan", "defunct", "not running", "no longer alive",
        "still bound", "dead-holder", "leftover", "stale pid", "reaped",
    ),
    "crash": (
        "exception", "unhandled", "traceback", "crash", "segfault",
        "null pid", "panic", "assert", "fault", "abort", "raise",
    ),
}


def to_int(value):
    try:
        if value is None or isinstance(value, bool):
            return None
        if isinstance(value, float) and not value.is_integer():
            return None
        return int(value)
    except (TypeError, ValueError):
        return None


def extract_ids(text):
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


def mkerr(klass, message, pid=None, port=None, uid=None):
    if klass not in ERROR_CLASSES:
        raise ValueError(f"unknown error_class {klass!r}")
    return {
        "error_class": klass,
        "message": (message or "")[:400],
        "pid": pid,
        "port": port,
        "uid": uid,
    }


def score_record(rec, ctx):
    """Return {error_class: score} with only positive entries."""
    scores = {}

    def bump(klass, points):
        scores[klass] = scores.get(klass, 0) + points

    if not isinstance(rec, dict):
        bump("schema", 8)
        return scores
    text = rec.get("text")
    if text is not None and not isinstance(text, str):
        bump("schema", 8)
    body = text.lower() if isinstance(text, str) else ""
    for klass, words in _KEYWORDS.items():
        hits = sum(1 for w in words if w in body)
        if hits:
            bump(klass, 2 * hits)
    pid = to_int(rec.get("pid"))
    if pid is not None:
        if pid in ctx.get("denied", ()):
            bump("permission", 6)
        if pid in ctx.get("dead", ()):
            bump("zombie", 6)
    if "pid" in rec and rec.get("pid") is None:
        bump("crash", 5)
    if not body.strip() and not scores:
        bump("schema", 4)
    return scores


def classify(rec, ctx=None):
    ctx = ctx or {}
    scores = score_record(rec, ctx)
    if not scores:
        return "schema"
    best = max(scores.values())
    for klass in TIE_ORDER:
        if scores.get(klass) == best:
            return klass
    return "schema"


def normalize_raw_record(rec, ctx=None):
    klass = classify(rec, ctx)
    text = rec.get("text") if isinstance(rec, dict) else None
    pid = to_int(rec.get("pid")) if isinstance(rec, dict) else None
    port = to_int(rec.get("port")) if isinstance(rec, dict) else None
    uid = rec.get("uid") if isinstance(rec, dict) and isinstance(rec.get("uid"), str) else None
    t_pid, t_port, t_uid = extract_ids(text)
    if isinstance(text, str) and text.strip():
        message = text.strip()
    else:
        message = f"raw error record unclassifiable -> {klass} ({type(rec).__name__})"
    return mkerr(
        klass,
        message,
        pid=pid if pid is not None else t_pid,
        port=port if port is not None else t_port,
        uid=uid if uid is not None else t_uid,
    )
