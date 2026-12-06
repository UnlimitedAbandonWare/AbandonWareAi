"""Shared sanitization, atomic I/O, and safe path utilities for virtual_chat."""
from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]

SECRET_PATTERNS = (
    re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----"),
    re.compile(r"(?i)\b(?:bearer|basic)\s+[A-Za-z0-9._~+/=-]{8,}"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}"),
    re.compile(r"\b(?:sk|pk)_(?:live|test)_[A-Za-z0-9]{8,}"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{12,}"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{20,}"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{16,}"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{16,}"),
    re.compile(r"\bAKIA[0-9A-Z]{16}"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{8,}"),
)

URL_USERINFO_PATTERN = re.compile(r"(?i)(https?://)([^/\s:@?#]+:[^/\s@?#]+@)")

SECRET_KV_PATTERN = re.compile(
    r"(?i)(\b(?:api[_-]?key|access[_-]?token|refresh[_-]?token|client[_-]?secret|"
    r"password|passwd|secret|credential|cookie|set-cookie|authorization)\b"
    r"[\s\"']*[:=][\s\"']*)([^\s\"',;<>}\]]{4,})"
)

SECRET_KEY_NAME = re.compile(
    r"(?i)(?:api[_-]?key|access[_-]?token|refresh[_-]?token|client[_-]?secret|"
    r"password|passwd|secret|credential|cookie|authorization|bearer|private[_-]?key)"
)


def redact_text(value: Any, *, max_len: int | None = None) -> str:
    """Redact secret-like patterns from any text value."""
    text = str(value or "")
    text = URL_USERINFO_PATTERN.sub(r"\1[REDACTED]@", text)
    for pat in SECRET_PATTERNS:
        text = pat.sub("[REDACTED]", text)
    text = SECRET_KV_PATTERN.sub(r"\1[REDACTED]", text)
    if max_len is not None and len(text) > max_len:
        return text[:max_len] + "..."
    return text


def redact_obj(obj: Any) -> Any:
    """Recursively redact dictionary keys and string values."""
    if isinstance(obj, dict):
        cleaned = {}
        for k, v in obj.items():
            key_str = str(k)
            if SECRET_KEY_NAME.search(key_str) and not key_str.lower().endswith(("hash", "configured", "count", "present")):
                cleaned[key_str] = "[REDACTED]" if v not in (None, "", False) else v
            else:
                cleaned[key_str] = redact_obj(v)
        return cleaned
    if isinstance(obj, list):
        return [redact_obj(x) for x in obj]
    if isinstance(obj, str):
        return redact_text(obj)
    return obj


def atomic_write_json(path: Path, data: Any) -> Path:
    """Write JSON atomically via a temporary sibling file with fsync."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    payload = json.dumps(redact_obj(data), ensure_ascii=False, indent=2) + "\n"
    with tmp.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(payload)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)
    return path


def atomic_write_text(path: Path, content: str) -> Path:
    """Write redacted UTF-8 text atomically."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    with tmp.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(redact_text(content))
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)
    return path


def hash12(text: str) -> str:
    """Return 12-hex SHA-256 prefix matching SafeRedactor/chat_session_debug_export."""
    return hashlib.sha256(str(text or "").strip().encode("utf-8")).hexdigest()[:12]


def safe_var_path(rel_or_abs: str | Path, *, root: Path = REPO_ROOT, subdir: str = "var") -> Path:
    """Ensure write targets stay inside <root>/<subdir> without symlink traversal."""
    base = (root / subdir).resolve()
    candidate = Path(rel_or_abs)
    resolved = candidate.resolve() if candidate.is_absolute() else (root / candidate).resolve()
    try:
        resolved.relative_to(base)
    except ValueError as exc:
        raise ValueError(f"path_outside_{subdir}:{resolved}") from exc
    return resolved
