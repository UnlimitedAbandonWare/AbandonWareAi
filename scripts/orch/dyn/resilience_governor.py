#!/usr/bin/env python3
"""Devin failure taxonomy, RFC 9110 Retry-After + AWS Full Jitter backoff, and circuit breaker."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import json
import os
from pathlib import Path
import random
import re
import sys
import tempfile
import time
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[3]
_SCRIPTS_DIR = _REPO_ROOT / "scripts"
for _p in (str(_REPO_ROOT), str(_SCRIPTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import central_exec_coordinator as coord  # noqa: E402

GOVERNOR_SCHEMA = "awx.orch.circuit-breaker.v1"
DIAGNOSIS_SCHEMA = "awx.orch.failure-diagnosis.v1"
FAILURE_CLASSES: tuple[str, ...] = (
    "RATE_LIMIT",
    "AUTH_ERROR",
    "NETWORK_ERROR",
    "LOCAL_TIMEOUT",
    "DISPATCH_FAILURE",
    "SESSION_INTERRUPTED",
    "CONTEXT_POLLUTION",
    "AMBIGUOUS_DELIVERY",
    "NONE",
)
DEFAULT_RAMP_STAGES: tuple[int, ...] = (2, 4, 8, 10, 14, 18, 20)

_AMBIGUOUS_RE = re.compile(
    r"(?:delivery_unknown|native_dedupe_unconfirmed|awaiting_late_publication|native_start_unobserved)",
    re.I,
)
_BRIDGE_STOP_STATUS_RE = re.compile(r"\bauth_no_retry:\s*(401|403|429)\b", re.I)
_AUTH_RE = re.compile(
    r"(?:(?<!\d)(?:401|403)(?!\d)|auth_?(?:failed|hold|no_retry|limit)|unauthorized|forbidden|"
    r"invalid_api_key|permission_denied)",
    re.I,
)
_RATE_RE = re.compile(
    r"(?:(?<!\d)429(?!\d)|rate[_-]?limit(?:ed|_no_replay)?|usage[_-]?limit|quota|"
    r"account_cooldown_wait|model_cooldown_wait|free_recovery_wait|stop_no_retry|"
    r"too many requests)",
    re.I,
)
_TIMEOUT_RE = re.compile(
    r"(?:timeoutexpired|invoke_timeout|watch_timeout|command_timeout|read_timeout|"
    r"devin_deadline_exceeded|health_timeout|timed[_ -]?out)",
    re.I,
)
_NET_RE = re.compile(
    r"(?:connectionerror|connectionreset|connectionrefused|getaddrinfo|dns|tls|ssl|"
    r"socket|network_error|(?<!\d)(?:502|503|504)(?!\d)|bad gateway|service unavailable)",
    re.I,
)
_POLLUTION_RE = re.compile(
    r"(?:hot_loop_detected|context_overflow|context_pollution|context.length.exceeded|"
    r"context.window.exceeded|prompt.too.long|identical_error_loop|tool_repeat_streak|"
    r"scope_drift|unread_token_burn)",
    re.I,
)
_INTERRUPTED_RE = re.compile(
    r"(?:exited_unverified|pid_gone_no_verdict|interrupted_reboot|live_stall|oom|killed|sigterm)",
    re.I,
)
_DISPATCH_NONRETRY_RE = re.compile(r"(?:work_scope_preimage_changed|lease_scope_conflict)", re.I)
_DISPATCH_RE = re.compile(
    r"(?:catalog_probe_unavailable|sub_registration_owner_exited|registration_id_unconfirmed|"
    r"registration_lookup_unavailable|devin_sub_unavailable|work_scope_preimage_changed|"
    r"lease_scope_conflict|transient_budget|campaign_registration_unavailable|"
    r"free_capacity_wait|cap_headroom|free_pacing_wait|dispatch_in_progress|"
    r"queued_dispatch_in_progress|fallback_exited)",
    re.I,
)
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
    clamped = max(0.0, min(86400.0, float(wait_sec)))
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
    if text.isdigit():
        return _clamp_wait(float(int(text)), now_dt)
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
        for cand in (
            source.get("retryAfterSec"), source.get("retryAfter"), source.get("retry_after"),
            source.get("cooldownUntilUtc"), source.get("dueUtc"), source.get("resetUntilUtc"),
            adm.get("dueUtc"),
        ):
            wait_s, reset_iso = _parse_retry_value(cand, now_dt)
            if wait_s is not None:
                return wait_s, reset_iso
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


def _diag(
    fclass: str, reason: str, action: str, *, retry_devin: bool = False, max_retries: int = 0,
    reconcile_first: bool = False, fallback_to_sol: bool = False, trip_circuit: bool = False,
    circuit_scope: str = "", feeds_window: bool = False, retry_after_sec: float | None = None,
    reset_at_utc: str | None = None, backoff_policy: str = "none", require_dead_release: bool = False,
) -> dict[str, Any]:
    return {
        "schema": DIAGNOSIS_SCHEMA, "failureClass": fclass, "reason": reason, "action": action,
        "retryDevin": retry_devin, "maxRetries": max_retries, "reconcileFirst": reconcile_first,
        "fallbackToSol": fallback_to_sol, "tripCircuit": trip_circuit, "circuitScope": circuit_scope,
        "feedsCircuitWindow": feeds_window, "retryAfterSec": retry_after_sec,
        "resetAtUtc": reset_at_utc, "backoffPolicy": backoff_policy,
        "requireDeadPidAndLeaseRelease": require_dead_release,
    }


def _row_text(row: dict[str, Any]) -> tuple[str, str, str, str, str]:
    state = str(row.get("state") or "").upper()
    stage = str(row.get("stage") or "").upper()
    http_status = str(row.get("httpStatus") or row.get("statusCode") or row.get("http_status") or "").strip()
    http_hint = f"http_{http_status}" if http_status else ""
    reason = str(row.get("reason") or row.get("blockerReason") or row.get("error") or "").strip()
    verdict = str(row.get("verdict") or "").upper()
    combined = " ".join(x for x in (state, stage, http_hint, reason, verdict) if x)
    if http_status not in ("401", "403", "429"):
        bridge_status = _BRIDGE_STOP_STATUS_RE.search(reason)
        if bridge_status:
            http_status = bridge_status.group(1)
    return state, stage, reason or verdict or http_hint, combined, http_status


def classify_failure(
    row: dict[str, Any] | None, *, telemetry: dict[str, Any] | None = None,
    pid_alive: bool | None = None, devin_capacity: dict[str, Any] | None = None,
    now_epoch: float | None = None,
) -> dict[str, Any]:
    """Classify Devin execution/dispatch failure into 8 deterministic classes + NONE."""
    r = dict(row or {})
    t = dict(telemetry or {})
    cap = dict(devin_capacity or {})
    state, stage, reason, combined, http_status = _row_text(r)
    started = bool(r.get("started"))
    alive = pid_alive if pid_alive is not None else t.get("process_alive")
    wait_sec, reset_utc = parse_provider_retry_after(r, now_epoch=now_epoch)
    if wait_sec is None and cap:
        wait_sec, reset_utc = parse_provider_retry_after(cap, now_epoch=now_epoch)

    if state == "DONE" and r.get("accepted") is True:
        return _diag("NONE", "verified_done", "KEEP_ACCEPTED")
    if state in ("DELIVERY_UNKNOWN", "DISPATCHING") or stage in ("SUBMITTING", "UNOBSERVED") or _AMBIGUOUS_RE.search(combined):
        return _diag("AMBIGUOUS_DELIVERY", reason or state or "delivery_unknown", "RECONCILE_FIRST", reconcile_first=True)
    if http_status in ("401", "403") or (http_status != "429" and _AUTH_RE.search(combined)):
        return _diag("AUTH_ERROR", reason or "auth_error", "TRIP_AUTH_FALLBACK_SOL", fallback_to_sol=True, trip_circuit=True, circuit_scope="auth", backoff_policy="no_retry")
    if http_status == "429" or _RATE_RE.search(combined) or str(r.get("verdict") or "").upper() == "RATE_LIMITED":
        scope = "account" if "account" in combined.lower() else ("model" if "model" in combined.lower() else "account")
        return _diag("RATE_LIMIT", reason or "rate_limited", "OPEN_COOLDOWN_FALLBACK_SOL", fallback_to_sol=True, trip_circuit=True, circuit_scope=scope, retry_after_sec=wait_sec, reset_at_utc=reset_utc, backoff_policy="rfc9110_floor_plus_jitter")
    if _TIMEOUT_RE.search(combined):
        return _diag("LOCAL_TIMEOUT", reason or "local_timeout", "RECONCILE_OR_RETRY_BACKOFF", retry_devin=True, max_retries=1, reconcile_first=True, fallback_to_sol=True, feeds_window=True, backoff_policy="aws_full_jitter")
    if _NET_RE.search(combined):
        return _diag("NETWORK_ERROR", reason or "network_error", "RETRY_FULL_JITTER_OR_FALLBACK", retry_devin=True, max_retries=2, fallback_to_sol=True, feeds_window=True, backoff_policy="aws_full_jitter")

    polluted_tel = bool(t.get("hot_loop_detected") or (int(t.get("total_steps") or 0) >= 95 and float(t.get("normalized_cache_pct") or 100.0) < 45.0))
    if _POLLUTION_RE.search(combined) or polluted_tel:
        act = "WAIT_LIVE_EXIT" if alive is True else "COMPACT_RESPAWN_OR_FALLBACK"
        return _diag("CONTEXT_POLLUTION", reason or "context_pollution", act, retry_devin=(alive is not True), max_retries=1, fallback_to_sol=(alive is not True), require_dead_release=True)
    if _INTERRUPTED_RE.search(combined) or (state == "RUNNING" and alive is False):
        return _diag("SESSION_INTERRUPTED", reason or "session_interrupted", "RELEASE_AND_RECOVER", retry_devin=True, max_retries=1, fallback_to_sol=True, feeds_window=True, backoff_policy="aws_full_jitter", require_dead_release=True)

    fb = r.get("fallback") if isinstance(r.get("fallback"), dict) else {}
    fb_prov = str(fb.get("provider") or r.get("fallbackProvider") or "").lower()
    if state == "NEEDS_CONFIRM" and reason.lower() == "fallback_exited" and fb_prov not in ("", "sol"):
        return _diag("DISPATCH_FAILURE", f"fallback_exited:{fb_prov}", "EXECUTE_SOL62_FALLBACK", retry_devin=False, fallback_to_sol=True, feeds_window=False)
    if stage == "REGISTRATION_HOLD" or _DISPATCH_RE.search(combined):
        can_retry = not _DISPATCH_NONRETRY_RE.search(combined)
        return _diag("DISPATCH_FAILURE", reason or "dispatch_failure", "RETRY_OR_FALLBACK_SOL", retry_devin=can_retry, max_retries=1 if can_retry else 0, fallback_to_sol=True, feeds_window=can_retry, backoff_policy="aws_full_jitter" if can_retry else "none")
    if cap and int(cap.get("effectiveModelCap") or 0) == 0 and not started and alive is not True and state in ("", "READY", "PENDING", "FAILED", "BLOCKED"):
        cap_reason = str(cap.get("reason") or "provider_cap_zero")
        if "auth" in cap_reason.lower():
            return _diag("AUTH_ERROR", cap_reason, "TRIP_AUTH_FALLBACK_SOL", fallback_to_sol=True, trip_circuit=True, circuit_scope="auth", backoff_policy="no_retry")
        return _diag("RATE_LIMIT", cap_reason, "OPEN_COOLDOWN_FALLBACK_SOL", fallback_to_sol=True, trip_circuit=True, circuit_scope="account", retry_after_sec=wait_sec, reset_at_utc=reset_utc, backoff_policy="rfc9110_floor_plus_jitter")
    if state in ("FAILED", "BLOCKED", "STOPPED", "EXITED_UNVERIFIED"):
        return _diag("SESSION_INTERRUPTED", reason or state, "RELEASE_AND_RECOVER", retry_devin=True, max_retries=1, fallback_to_sol=True, feeds_window=True, backoff_policy="aws_full_jitter", require_dead_release=True)
    if state in ("RUNNING", "PENDING", "QUEUED"):
        return _diag("NONE", reason or state, "WAIT_IN_FLIGHT")
    return _diag("NONE", reason or state or "healthy", "PROCEED")


def compute_backoff_delay(
    failure_class: str, attempt: int = 0, *, retry_after_sec: float | None = None,
    base_sec: float = 5.0, max_sec: float = 300.0, jitter_pad_sec: float = 30.0,
    rng: random.Random | None = None,
) -> dict[str, Any]:
    """Compute RFC 9110 Retry-After floor + jitter or AWS Full Jitter backoff."""
    r = rng or random
    fc = str(failure_class or "NONE").upper()
    if fc == "AUTH_ERROR":
        return {"retryAllowed": False, "delaySec": None, "policy": "hard_no_retry_auth"}
    if fc == "RATE_LIMIT":
        if retry_after_sec is not None:
            floor = max(1.0, float(retry_after_sec))
        else:
            floor = min(float(max_sec), max(30.0, float(base_sec) * (2 ** min(max(0, attempt), 6))))
        pad = min(float(jitter_pad_sec), max(5.0, floor * 0.15))
        jitter = r.uniform(0.0, pad)
        total = round(floor + jitter, 3)
        return {
            "retryAllowed": False, "delaySec": total, "cooldownWaitSec": total,
            "providerFloorSec": round(floor, 3), "jitterSec": round(jitter, 3),
            "policy": "rfc9110_floor_plus_jitter",
        }
    cap = min(float(max_sec), float(base_sec) * (2 ** min(max(0, int(attempt)), 8)))
    lo = min(1.0, cap)
    delay = round(r.uniform(lo, max(lo, cap)), 3)
    return {"retryAllowed": True, "delaySec": delay, "ceilingSec": round(cap, 3), "policy": "aws_full_jitter"}


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass


class DevinCircuitBreaker:
    """Persistent CLOSED / OPEN / HALF_OPEN circuit breaker with gradual ramp 2..20."""

    def __init__(
        self, store_dir: Path | str, *, devin_min: int = 10, devin_max: int = 20,
        ramp_stages: tuple[int, ...] = DEFAULT_RAMP_STAGES, failure_threshold: int = 3,
        failure_window_sec: float = 300.0, min_clean_per_stage: int = 2,
        stage_dwell_sec: float = 60.0, half_open_success_target: int = 1,
    ) -> None:
        self.store_dir = Path(store_dir)
        self.state_path = self.store_dir / "devin-circuit-breaker.json"
        self._lock_store = coord.Store(self.store_dir / ".resilience-lock")
        self.devin_min = max(1, int(devin_min))
        self.devin_max = max(self.devin_min, min(20, int(devin_max)))
        self.ramp_stages = tuple(s for s in ramp_stages if 1 <= s <= self.devin_max) or (2, self.devin_max)
        self.failure_threshold = max(1, int(failure_threshold))
        self.failure_window_sec = max(10.0, float(failure_window_sec))
        self.min_clean_per_stage = max(1, int(min_clean_per_stage))
        self.stage_dwell_sec = max(0.0, float(stage_dwell_sec))
        self.half_open_success_target = max(1, int(half_open_success_target))

    def _default_state(self, now_ts: float) -> dict[str, Any]:
        return {
            "schema": GOVERNOR_SCHEMA, "state": "CLOSED", "authHold": False,
            "openReason": "", "openUntilEpoch": None, "resetAtUtc": None,
            "consecutiveFailures": 0, "failureEpochs": [], "failureHistory": [],
            "halfOpenProbeInFlight": False, "halfOpenProbeWorker": "", "halfOpenSuccesses": 0,
            "rampStage": self.devin_max, "stageCleanCount": 0, "stageEnteredEpoch": now_ts,
            "updatedAtUtc": datetime.fromtimestamp(now_ts, tz=timezone.utc).isoformat(),
        }

    def _load_unlocked(self, now_ts: float) -> dict[str, Any]:
        if not self.state_path.is_file():
            return self._default_state(now_ts)
        try:
            doc = json.loads(self.state_path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            return self._default_state(now_ts)
        if not isinstance(doc, dict) or doc.get("schema") != GOVERNOR_SCHEMA:
            return self._default_state(now_ts)
        return {**self._default_state(now_ts), **doc}

    def load(self, *, now_epoch: float | None = None) -> dict[str, Any]:
        now_ts = float(now_epoch) if now_epoch is not None else time.time()
        with self._lock_store.mutex():
            return self._load_unlocked(now_ts)

    def save(self, state: dict[str, Any]) -> dict[str, Any]:
        with self._lock_store.mutex():
            _atomic_write_json(self.state_path, state)
        return state

    def record_failure(
        self, diagnosis: dict[str, Any], *, worker: str = "",
        now_epoch: float | None = None, rng: random.Random | None = None,
    ) -> dict[str, Any]:
        now_ts = float(now_epoch) if now_epoch is not None else time.time()
        fc = str(diagnosis.get("failureClass") or "NONE").upper()
        with self._lock_store.mutex():
            st = self._load_unlocked(now_ts)
            if fc == "NONE" or fc == "AMBIGUOUS_DELIVERY":
                return st
            st["halfOpenProbeInFlight"] = False
            st["halfOpenProbeWorker"] = ""
            st["halfOpenSuccesses"] = 0
            st["stageCleanCount"] = 0
            hist = list(st.get("failureHistory") or [])[-19:]
            hist.append({"class": fc, "reason": str(diagnosis.get("reason") or "")[:120], "worker": worker, "atEpoch": round(now_ts, 3)})
            st["failureHistory"] = hist
            if fc == "AUTH_ERROR":
                st.update(state="OPEN", authHold=True, openReason="auth_error", openUntilEpoch=None, rampStage=self.ramp_stages[0])
            elif fc == "RATE_LIMIT":
                bo = compute_backoff_delay("RATE_LIMIT", len(hist), retry_after_sec=diagnosis.get("retryAfterSec"), rng=rng)
                until = now_ts + float(bo["cooldownWaitSec"])
                prev = float(st.get("openUntilEpoch") or 0.0)
                st.update(state="OPEN", authHold=False, openReason="rate_limit", openUntilEpoch=round(max(prev, until), 3), resetAtUtc=diagnosis.get("resetAtUtc") or datetime.fromtimestamp(max(prev, until), tz=timezone.utc).isoformat(), rampStage=self.ramp_stages[0])
            elif diagnosis.get("feedsCircuitWindow"):
                epochs = [float(x) for x in (st.get("failureEpochs") or []) if now_ts - float(x) <= self.failure_window_sec]
                epochs.append(now_ts)
                st["failureEpochs"] = epochs
                st["consecutiveFailures"] = int(st.get("consecutiveFailures") or 0) + 1
                if st["state"] == "HALF_OPEN" or st["consecutiveFailures"] >= self.failure_threshold or len(epochs) >= self.failure_threshold:
                    bo = compute_backoff_delay(fc, max(0, len(epochs) - 1), base_sec=15.0, max_sec=180.0, rng=rng)
                    until = now_ts + float(bo["delaySec"] or 30.0)
                    st.update(state="OPEN", openReason=fc.lower(), openUntilEpoch=round(until, 3), rampStage=max(self.ramp_stages[0], int(st.get("rampStage") or self.devin_min) // 2))
            st["updatedAtUtc"] = datetime.fromtimestamp(now_ts, tz=timezone.utc).isoformat()
            _atomic_write_json(self.state_path, st)
            return st

    def record_success(self, *, worker: str = "", now_epoch: float | None = None) -> dict[str, Any]:
        now_ts = float(now_epoch) if now_epoch is not None else time.time()
        with self._lock_store.mutex():
            st = self._load_unlocked(now_ts)
            open_until = st.get("openUntilEpoch")
            probe_w = str(st.get("halfOpenProbeWorker") or "")
            if st.get("authHold") or (st["state"] == "OPEN" and open_until is not None and now_ts < float(open_until)):
                pass
            elif st["state"] == "OPEN" and not st.get("halfOpenProbeInFlight"):
                st["state"] = "HALF_OPEN"
            elif st["state"] == "HALF_OPEN":
                if not (probe_w and worker and worker != probe_w):
                    st.update(consecutiveFailures=0, failureEpochs=[], halfOpenProbeInFlight=False, halfOpenProbeWorker="")
                    succ = int(st.get("halfOpenSuccesses") or 0) + 1
                    st["halfOpenSuccesses"] = succ
                    if succ >= self.half_open_success_target:
                        st.update(state="CLOSED", openReason="", openUntilEpoch=None, resetAtUtc=None, rampStage=self.ramp_stages[0], stageCleanCount=1, stageEnteredEpoch=now_ts)
            else:
                st.update(consecutiveFailures=0, failureEpochs=[], stageCleanCount=int(st.get("stageCleanCount") or 0) + 1)
                cur_stage = int(st.get("rampStage") or self.devin_max)
                if st["stageCleanCount"] >= self.min_clean_per_stage and (now_ts - float(st.get("stageEnteredEpoch") or 0.0)) >= self.stage_dwell_sec:
                    if higher := [s for s in self.ramp_stages if s > cur_stage]:
                        st.update(rampStage=higher[0], stageCleanCount=0, stageEnteredEpoch=now_ts)
            st["updatedAtUtc"] = datetime.fromtimestamp(now_ts, tz=timezone.utc).isoformat()
            _atomic_write_json(self.state_path, st)
            return st

    def mark_probe_dispatched(self, worker: str, *, now_epoch: float | None = None) -> bool:
        now_ts = float(now_epoch) if now_epoch is not None else time.time()
        with self._lock_store.mutex():
            st = self._load_unlocked(now_ts)
            if st["state"] == "OPEN" and not st.get("authHold") and st.get("openUntilEpoch") is not None and now_ts >= float(st["openUntilEpoch"]):
                st["state"] = "HALF_OPEN"
            if st["state"] != "HALF_OPEN" or st.get("halfOpenProbeInFlight"):
                return False
            st["halfOpenProbeInFlight"] = True
            st["halfOpenProbeWorker"] = worker
            st["updatedAtUtc"] = datetime.fromtimestamp(now_ts, tz=timezone.utc).isoformat()
            _atomic_write_json(self.state_path, st)
            return True

    def release_unstarted_probe(self, worker: str) -> None:
        """Return a reservation after the coordinator confirms it never called Devin."""
        now_ts = time.time()
        with self._lock_store.mutex():
            st = self._load_unlocked(now_ts)
            if (st["state"] == "HALF_OPEN" and st.get("halfOpenProbeInFlight")
                    and st.get("halfOpenProbeWorker") == worker):
                st.update(halfOpenProbeInFlight=False, halfOpenProbeWorker="",
                          updatedAtUtc=datetime.fromtimestamp(now_ts, tz=timezone.utc).isoformat())
                _atomic_write_json(self.state_path, st)

    def evaluate(
        self, *, now_epoch: float | None = None, live_capacity: dict[str, Any] | None = None,
        host_resources: dict[str, Any] | None = None, rng: random.Random | None = None,
    ) -> dict[str, Any]:
        """Evaluate current circuit state, dynamic admitCap, and launch/retry intervals."""
        now_ts = float(now_epoch) if now_epoch is not None else time.time()
        r = rng or random
        cap_doc = dict(live_capacity or {})
        host = dict(host_resources or {})
        with self._lock_store.mutex():
            st = self._load_unlocked(now_ts)
            ext_cap = cap_doc.get("effectiveModelCap")
            ext_reason = str(cap_doc.get("reason") or "")
            if st["state"] == "OPEN" and not st.get("authHold"):
                until = st.get("openUntilEpoch")
                if until is not None and now_ts >= float(until) and (ext_cap is None or int(ext_cap) > 0):
                    st.update(state="HALF_OPEN", halfOpenProbeInFlight=False, halfOpenSuccesses=0)
                    _atomic_write_json(self.state_path, st)
            elif ext_cap is not None and int(ext_cap) == 0 and st["state"] == "CLOSED":
                wait_s, reset_iso = parse_provider_retry_after(cap_doc, now_epoch=now_ts)
                st.update(state="OPEN", authHold=("auth" in ext_reason.lower()), openReason=ext_reason or "provider_cap_zero", openUntilEpoch=(None if "auth" in ext_reason.lower() else round(now_ts + float(wait_s or 60.0), 3)), resetAtUtc=reset_iso, rampStage=self.ramp_stages[0])
                _atomic_write_json(self.state_path, st)

        live_limit = self.devin_max if ext_cap is None else max(0, min(self.devin_max, int(ext_cap)))
        cpu = host.get("cpuPercent")
        ram = host.get("freeRamGB")
        ram_slots = self.devin_max if ram is None else max(0, int(float(ram) // 4.0))
        if st["state"] == "OPEN" or st.get("authHold") or live_limit == 0:
            admit = 0
            interval = 0.0
        elif st["state"] == "HALF_OPEN":
            host_overloaded = (
                (ram is not None and float(ram) < 4.0)
                or (cpu is not None and float(cpu) >= 90.0)
                or (host.get("diskBusyPercent") is not None and float(host["diskBusyPercent"]) >= 92.0)
            )
            admit = 0 if (st.get("halfOpenProbeInFlight") or host_overloaded) else 1
            interval = 0.0 if host_overloaded else round(10.0 + r.uniform(0.0, 5.0), 3)
        else:
            raw_cap = min(int(st.get("rampStage") or self.devin_max), live_limit, ram_slots)
            if cpu is not None and float(cpu) >= 87.0:
                raw_cap = 0
            elif cpu is not None and float(cpu) >= 75.0:
                raw_cap = max(1, raw_cap // 2) if raw_cap > 0 else 0
            admit = max(0, min(self.devin_max, raw_cap))
            base_gap = 3.5 if admit >= self.devin_min else 10.0
            interval = round(base_gap + r.uniform(0.0, 3.0 if admit >= self.devin_min else 8.0), 3)

        rem = max(0.0, float(st["openUntilEpoch"]) - now_ts) if st.get("openUntilEpoch") is not None else None
        return {
        "schema": GOVERNOR_SCHEMA, "circuitState": st["state"], "authHold": bool(st.get("authHold")),
        "openReason": st.get("openReason") or "", "cooldownRemainingSec": round(rem, 3) if rem is not None else None,
        "resetAtUtc": st.get("resetAtUtc"), "rampStage": int(st.get("rampStage") or self.devin_max),
        "devinRange": [self.devin_min, self.devin_max], "admitCap": admit,
        "probeAllowed": st["state"] == "HALF_OPEN" and not st.get("halfOpenProbeInFlight"),
        "launchIntervalSec": interval, "retryIntervalSec": round(15.0 + r.uniform(0.0, 10.0), 3),
    }
