# -*- coding: utf-8 -*-
"""errnorm impl-1: keyword-dictionary normalizer.

Each raw error record is scored against a keyword dictionary — one keyword
list per error_class. The class with the most word-boundary hits wins;
ties resolve by PRECEDENCE order. Zero-score records fall back to shape
rules: explicit null pid -> crash, missing/malformed text -> schema.
"""
from __future__ import annotations

import re

ERROR_CLASSES = ("crash", "zombie", "timeout", "permission", "schema")

PRECEDENCE = ("permission", "timeout", "zombie", "crash")

KEYWORDS = {
    "permission": (
        "denied", "forbidden", "permission", "eacces", "eperm",
        "not permitted", "unauthorized", "winerror 5", "access is",
    ),
    "timeout": (
        "timeout", "timed out", "deadline", "exceeded", "hang",
        "unresponsive", "stalled", "no response", "elapsed",
    ),
    "zombie": (
        "zombie", "orphan", "defunct", "not running",
        "no longer alive", "still bound", "dead-holder",
        "leftover", "stale pid", "reaped",
    ),
    "crash": (
        "exception", "unhandled", "traceback", "crash", "segfault",
        "null pid", "panic", "assert", "abort", "raise", "fatal",
    ),
}

_PID_RE = re.compile(r"\bpid[\s:=#]*([0-9]{1,7})\b", re.IGNORECASE)
_PORT_RE = re.compile(r"\bport[\s:=#]*([0-9]{1,5})\b", re.IGNORECASE)
_UID_RE = re.compile(r"\bS-1-5-[0-9][0-9\-]*\b")

_PATTERNS = {
    klass: tuple(
        re.compile(r"\b" + re.escape(w) + r"\b", re.IGNORECASE) for w in words
    )
    for klass, words in KEYWORDS.items()
}


def int_or_none(value):
    try:
        if value is None or isinstance(value, bool):
            return None
        if isinstance(value, float) and not value.is_integer():
            return None
        return int(value)
    except (TypeError, ValueError):
        return None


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


def classify_text(text):
    """Keyword-dictionary scoring: class with most hits wins (ties -> PRECEDENCE)."""
    if not isinstance(text, str) or not text.strip():
        return None, 0
    best, best_score = None, 0
    for klass in PRECEDENCE:
        score = sum(1 for pat in _PATTERNS[klass] if pat.search(text))
        if score > best_score:
            best, best_score = klass, score
    return best, best_score


def classify_record(rec):
    """Map one raw_errors record to (klass, message)."""
    if not isinstance(rec, dict):
        return "schema", f"raw record is not an object: {type(rec).__name__}"
    text = rec.get("text")
    if text is not None and not isinstance(text, str):
        return "schema", f"raw record text has wrong type: {type(text).__name__}"
    klass, _score = classify_text(text)
    if klass:
        return klass, text.strip()
    if "pid" in rec and rec.get("pid") is None:
        return "crash", "record with explicit null pid; naive indexing raises"
    keys = sorted(rec.keys()) if isinstance(rec, dict) else []
    return "schema", f"unclassifiable raw record keys={keys}"


def normalize_raw_record(rec):
    """Normalize one raw_errors entry into an errors[] record."""
    try:
        klass, message = classify_record(rec)
    except Exception as exc:
        klass, message = "crash", f"classifier raised: {type(exc).__name__}: {exc}"
    if isinstance(rec, dict):
        pid = int_or_none(rec.get("pid"))
        port = int_or_none(rec.get("port"))
        uid = rec.get("uid") if isinstance(rec.get("uid"), str) else None
        text = rec.get("text")
    else:
        pid = port = uid = text = None
    t_pid, t_port, t_uid = extract_ids(text)
    if isinstance(text, str) and text.strip() and not message.startswith(text.strip()[:40]):
        message = f"{message} | {text.strip()}" if message else text.strip()
    return mkerr(
        klass,
        message,
        pid=pid if pid is not None else t_pid,
        port=port if port is not None else t_port,
        uid=uid if uid is not None else t_uid,
    )
