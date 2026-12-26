"""Normalize Devin dispatch receipts and provider deadlines without forwarding raw headers."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import re
import time
from typing import Any

_BRIDGE_STOP_STATUS_RE = re.compile(r"\b(?:auth_no_retry:\s*|provider_http_)(401|403|429)\b", re.I)
_RETRY_HEADER_RE = re.compile(r"(?im)\bRetry-After\s*:\s*([^\r\n]+)")
_REL_RESET_RE = re.compile(r"(?i)\breset\s+in\s+(\d{1,5})\s*(second|minute|hour)s?\b")
_ABS_UTC_RE = re.compile(r"(?i)\(at\s+([01]?\d|2[0-3]):([0-5]\d)\s*UTC\)")


def _parse_iso_utc(raw: Any) -> datetime | None:
    text = str(raw or "").strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    return dt.astimezone(timezone.utc) if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def _clamp_wait(wait_sec: float, now_dt: datetime) -> tuple[float, str]:
    # Leave room for jitter even at the largest representable UTC deadline.
    horizon = (datetime(9999, 1, 1, tzinfo=timezone.utc) - now_dt).total_seconds()
    clamped = max(0.0, min(horizon, float(wait_sec)))
    reset_dt = now_dt + timedelta(seconds=clamped)
    return round(clamped, 3), reset_dt.isoformat()


def _parse_retry_value(raw: Any, now_dt: datetime) -> tuple[float | None, str | None]:
    if raw is None or isinstance(raw, bool):
        return None, None
    if isinstance(raw, (int, float)):
        return _clamp_wait(float(raw), now_dt)
    text = str(raw).strip()
    if not text:
        return None, None
    if text.isascii() and text.isdigit():
        return _clamp_wait(float(text), now_dt)
    iso = _parse_iso_utc(text)
    if iso is not None:
        return _clamp_wait((iso - now_dt).total_seconds(), now_dt)
    try:
        http_dt = parsedate_to_datetime(text)
        if http_dt.tzinfo is None:
            http_dt = http_dt.replace(tzinfo=timezone.utc)
        return _clamp_wait((http_dt.astimezone(timezone.utc) - now_dt).total_seconds(), now_dt)
    except (TypeError, ValueError, IndexError):
        return None, None


def parse_provider_retry_after(source: Any, *, now_epoch: float | None = None) -> tuple[float | None, str | None]:
    """Parse structured keys, RFC 9110 Retry-After, or text reset hints into (wait_sec, reset_utc_iso)."""
    now_ts = float(now_epoch) if now_epoch is not None else time.time()
    now_dt = datetime.fromtimestamp(now_ts, tz=timezone.utc)
    if isinstance(source, dict):
        adm = source.get("admission") if isinstance(source.get("admission"), dict) else {}
        headers = source.get("headers")
        header = next((v for k, v in headers.items() if str(k).lower() == "retry-after"), None) if isinstance(headers, dict) else None
        waits = []
        for cand in (
            header, source.get("Retry-After"), source.get("retry-after"),
            source.get("retryAfterSec"), source.get("retryAfter"), source.get("retry_after"),
            source.get("cooldownUntilUtc"), source.get("dueUtc"), source.get("resetUntilUtc"),
            source.get("nextEligibleAtUtc"), source.get("until"), adm.get("dueUtc"),
        ):
            wait_s, reset_iso = _parse_retry_value(cand, now_dt)
            if wait_s is not None:
                waits.append((wait_s, reset_iso))
        if waits:
            return max(waits)
        text = " ".join(str(source.get(k) or "") for k in ("reason", "verdict", "message", "error"))
    else:
        text = str(source or "")
    if not text.strip():
        return None, None
    hdr = _RETRY_HEADER_RE.search(text)
    if hdr:
        wait_s, reset_iso = _parse_retry_value(hdr.group(1), now_dt)
        if wait_s is not None:
            return wait_s, reset_iso
    rel = _REL_RESET_RE.search(text)
    if rel:
        mult = {"second": 1, "minute": 60, "hour": 3600}[rel.group(2).lower()]
        return _clamp_wait(int(rel.group(1)) * mult, now_dt)
    abs_m = _ABS_UTC_RE.search(text)
    if abs_m:
        cand = now_dt.replace(hour=int(abs_m.group(1)), minute=int(abs_m.group(2)), second=0, microsecond=0)
        if cand < now_dt - timedelta(minutes=5):
            cand += timedelta(days=1)
        return _clamp_wait((cand - now_dt).total_seconds(), now_dt)
    return None, None


def provider_fields(row: dict[str, Any], *, now_epoch: float | None = None) -> dict[str, Any]:
    """Project only dispatch status and parsed deadlines, never raw headers or receipt bodies."""
    receipt = row.get("dispatchReceipt")
    sources = (row, receipt) if isinstance(receipt, dict) else (row,)
    out = {}
    now = time.time() if now_epoch is None else now_epoch
    for source in sources:
        for key in ("httpStatus", "statusCode", "http_status"):
            code = str(source.get(key, "")).strip()
            if re.fullmatch(r"[1-5][0-9]{2}", code):
                out.setdefault("httpStatus", int(code))
        wait, reset = parse_provider_retry_after(source, now_epoch=now)
        if wait is not None and wait > out.get("retryAfterSec", -1):
            out.update(retryAfterSec=wait, cooldownUntilUtc=reset)
    if "httpStatus" not in out:
        for source in sources:
            match = _BRIDGE_STOP_STATUS_RE.search(str(source.get("reason") or ""))
            if match:
                out["httpStatus"] = int(match.group(1))
                break
    return out
