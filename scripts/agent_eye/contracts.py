#!/usr/bin/env python3
"""Shared process-instance identity contracts and command-line redaction helpers."""
from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any, Mapping

EPOCH_AS_FILETIME = 116444736000000000
FILETIME_TICKS_PER_SEC = 10_000_000
FILETIME_TICKS_PER_MS = 10_000

PROCESS_STATUS_ALIVE = "alive"
PROCESS_STATUS_EXITED = "exited"
PROCESS_STATUS_ACCESS_DENIED_ALIVE = "access_denied_alive"
PROCESS_STATUS_UNKNOWN = "unknown"
VERIFY_STATUS_ALIVE_VERIFIED = "alive_verified"
VERIFY_STATUS_ALIVE_UNBOUND = "alive_unbound_start"
VERIFY_STATUS_PID_REUSED = "pid_reused"

_SECRET_KV_RE = re.compile(
    r"(?i)\b(api[_-]?key|token|secret|password|passwd|client[_-]?secret|"
    r"access[_-]?token|authorization|bearer)\b(\s*[:=]\s*|\s+)([^\s\"',;]+)"
)
_BEARER_RE = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._\-+/=]{8,}")
_RAW_TOKEN_RE = re.compile(
    r"\b(?:sk-[A-Za-z0-9_-]{10,}|ghp_[A-Za-z0-9]{20,}|xox[bp]-[A-Za-z0-9-]{10,}|AKIA[0-9A-Z]{16})\b"
)
_URL_CRED_RE = re.compile(r"(https?://)[^\s/@:]+:[^\s/@]+@", re.I)
_CLASSPATH_RE = re.compile(r"(-cp|-classpath)\s+\S+", re.I)


def epoch_sec_to_epoch_ms(epoch_sec: float | int | None) -> int | None:
    """Convert Unix epoch seconds to integer epoch milliseconds."""
    if epoch_sec is None:
        return None
    try:
        value = float(epoch_sec)
    except (TypeError, ValueError):
        return None
    if value <= 0:
        return None
    return int(round(value * 1000.0))


def epoch_sec_to_filetime_ticks(epoch_sec: float | int | None) -> int | None:
    """Convert Unix epoch seconds to Windows FILETIME ticks."""
    if epoch_sec is None:
        return None
    try:
        value = float(epoch_sec)
    except (TypeError, ValueError):
        return None
    if value <= 0:
        return None
    return int(round(value * FILETIME_TICKS_PER_SEC)) + EPOCH_AS_FILETIME


def filetime_ticks_to_epoch_ms(ticks: int | None) -> int | None:
    """Convert Windows FILETIME ticks to Unix epoch milliseconds."""
    if ticks is None:
        return None
    try:
        value = int(ticks)
    except (TypeError, ValueError):
        return None
    if value <= EPOCH_AS_FILETIME:
        return None
    return int((value - EPOCH_AS_FILETIME) // FILETIME_TICKS_PER_MS)


@dataclass(frozen=True, slots=True)
class ProcessInstanceKey:
    """Exact local process identity: numeric PID plus process creation time in epoch ms."""

    pid: int
    create_time_ms: int

    def __post_init__(self) -> None:
        try:
            pid = int(self.pid)
            create_time_ms = int(self.create_time_ms)
        except (TypeError, ValueError) as exc:
            raise ValueError("pid and create_time_ms must be integers") from exc
        if pid <= 0:
            raise ValueError("pid must be positive")
        if create_time_ms <= 0:
            raise ValueError("create_time_ms must be positive")
        object.__setattr__(self, "pid", pid)
        object.__setattr__(self, "create_time_ms", create_time_ms)

    @classmethod
    def from_epoch_sec(cls, pid: int, create_time_sec: float | int) -> "ProcessInstanceKey":
        """Build a key from a Unix epoch-seconds creation time."""
        create_time_ms = epoch_sec_to_epoch_ms(create_time_sec)
        if create_time_ms is None:
            raise ValueError("create_time_sec must be positive")
        return cls(pid=pid, create_time_ms=create_time_ms)

    @classmethod
    def from_filetime_ticks(cls, pid: int, ticks: int) -> "ProcessInstanceKey":
        """Build a key from Windows FILETIME creation ticks."""
        create_time_ms = filetime_ticks_to_epoch_ms(ticks)
        if create_time_ms is None:
            raise ValueError("ticks must be after the Unix epoch")
        return cls(pid=pid, create_time_ms=create_time_ms)

    @classmethod
    def from_mapping(cls, row: Mapping[str, Any]) -> "ProcessInstanceKey":
        """Build a key from snake_case or existing camelCase process rows."""
        pid = row.get("pid")
        for name in ("create_time_ms", "createTimeMs"):
            if row.get(name) is not None:
                return cls(pid=pid, create_time_ms=row[name])
        for name in ("start_ticks", "startTicks", "filetime_ticks", "filetimeTicks"):
            if row.get(name) is not None:
                return cls.from_filetime_ticks(int(pid), int(row[name]))
        for name in ("create_time_sec", "createTimeSec"):
            if row.get(name) is not None:
                return cls.from_epoch_sec(int(pid), float(row[name]))
        raise ValueError("mapping has no supported process creation time")

    @classmethod
    def parse(cls, text: str) -> "ProcessInstanceKey":
        """Parse 'pid:create_time_ms' or 'pid@create_time_ms'."""
        raw = str(text or "").strip()
        sep = ":" if ":" in raw else "@"
        left, sep_found, right = raw.partition(sep)
        if not sep_found:
            raise ValueError("expected pid:create_time_ms")
        return cls(pid=int(left), create_time_ms=int(right))

    @property
    def create_time_sec(self) -> float:
        """Creation time as Unix epoch seconds."""
        return self.create_time_ms / 1000.0

    @property
    def filetime_ticks(self) -> int:
        """Creation time as Windows FILETIME ticks."""
        return EPOCH_AS_FILETIME + (self.create_time_ms * FILETIME_TICKS_PER_MS)

    def as_dict(self) -> dict[str, int | float]:
        """Return both snake_case and compatibility camelCase fields."""
        return {
            "pid": self.pid,
            "create_time_ms": self.create_time_ms,
            "createTimeMs": self.create_time_ms,
            "create_time_sec": self.create_time_sec,
            "createTimeSec": self.create_time_sec,
        }

    def identity_tuple(self) -> tuple[int, int]:
        """Return the canonical comparison tuple."""
        return (self.pid, self.create_time_ms)

    def matches(self, other: "ProcessInstanceKey", *, tolerance_ms: int = 0) -> bool:
        """Compare PID and creation time; exact by default to detect PID reuse."""
        if not isinstance(other, ProcessInstanceKey):
            return False
        if self.pid != other.pid:
            return False
        return abs(self.create_time_ms - other.create_time_ms) <= max(0, int(tolerance_ms))

    def __str__(self) -> str:
        return f"{self.pid}:{self.create_time_ms}"


def redact_cmdline(value: Any, max_len: int = 240) -> str:
    """Redact common credential forms from a command line or argv sequence."""
    if value is None:
        return ""
    if isinstance(value, (list, tuple)):
        raw = " ".join(str(item) for item in value)
    elif isinstance(value, bytes):
        raw = value.decode("utf-8", errors="replace")
    else:
        raw = str(value)
    if not raw:
        return ""
    masked = _URL_CRED_RE.sub(r"\1***:***@", raw)
    masked = _BEARER_RE.sub("Bearer ***", masked)
    masked = _SECRET_KV_RE.sub(r"\1\2***", masked)
    masked = _RAW_TOKEN_RE.sub("***", masked)
    masked = _CLASSPATH_RE.sub(r"\1 [classpath]", masked)
    limit = max(1, int(max_len))
    return masked[:limit] + ("..." if len(masked) > limit else "")
