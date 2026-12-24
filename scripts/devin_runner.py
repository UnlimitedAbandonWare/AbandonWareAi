#!/usr/bin/env python3
"""devin_runner.py — Antigravity-optimized Devin runner, dispatcher, and monitor.

Provides a fast, compact, stdlib-only interface for Antigravity (agy), Grok,
and Codex to manage Devin tasks without massive context dumps or complex PowerShell scripts.

Actions:
  status     Compact system and fleet status (< 25 lines): active runs, free slots,
             RAM, queue count, and dead-lock warnings.
  preflight  Validates SWE-2 task-fit lint, write scope, lease/overlap, and channel deduplication.
  dispatch   Runs preflight then dispatches brief via devin_dispatch.ps1 (-DryRun supported).
  monitor    Monitors an active or recent run to read verdict, channel output, and evidence.
  queue      Inspects open tasks in data/agent-queue/devin.md and pending Downloads briefs.
  reap       Identifies and safely archives dead locks whose processes no longer exist.
"""
from __future__ import annotations

import argparse
import ctypes
import datetime as dt
import glob
import hashlib
import io
import json
import os
from pathlib import Path
import random
import re
import subprocess
import sys
import tempfile
import time
from typing import Any, Dict, List, Optional, Tuple

# Force UTF-8 standard streams on Windows
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, OSError):
    pass

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

try:
    from scripts.devin_free_model_policy import managed_model_id
except ImportError:
    from devin_free_model_policy import managed_model_id

# Owned Windows process helpers (scripts/owned_windows_process.py): hidden
# subprocess flags + traced capture so spawned helpers never pop a console
# window and their stdout/stderr/exitCode/error land in a trace. Fail-soft.
try:
    from scripts import owned_windows_process as _owp
except Exception:
    try:
        import owned_windows_process as _owp
    except Exception:
        _owp = None

SCHEMA = "demo1.devin-runner.v1"
DEFAULT_DISPATCH_DIR = Path(r"C:\Users\nninn\grokbot-tools\devin-dispatch")
DEFAULT_DISPATCH_PS1 = DEFAULT_DISPATCH_DIR / "devin_dispatch.ps1"
DEFAULT_SUB_CLI = Path.home() / "grokbot-tools/devin-sub/devin_sub.py"
DEFAULT_LOCKS_DIR = DEFAULT_DISPATCH_DIR / "locks"
DEFAULT_RUNS_DIR = DEFAULT_DISPATCH_DIR / "runs"
DEFAULT_CONFIG = DEFAULT_DISPATCH_DIR / "dispatch.config.json"
DEFAULT_CHANNEL = Path(r"C:\Users\nninn\Downloads\GROK_DOT_CHANNEL.md")
DEFAULT_QUEUE_FILE = Path("data/agent-queue/devin.md")
DEFAULT_DOWNLOADS = Path(r"C:\Users\nninn\Downloads")

# Minimum contention-retry budget for dispatcher submits. cmd_dispatch exposes
# --wait-busy (default 15, explicit 0 = fail fast); cmd_auto applies this floor
# so wait_slot=0 still rides out a competing sweep instead of losing the run.
DISPATCH_CONTEND_WAIT_FLOOR_SEC = 15.0

# Managed runs carry an explicit model flag so a changed dispatcher default
# cannot silently downgrade the lane. The value is resolved from the shared
# Free-model policy at use time; the constant remains a compatibility snapshot
# for callers that introspect the runner module.
PINNED_DEVIN_MODEL = managed_model_id()
LEGACY_DEVIN_MODELS = ("swe-2-max", "swe-2-flash-max")


def active_devin_model() -> str:
    """Return the current managed Devin model from dispatch.config.json policy."""
    return managed_model_id()


# Unlimited-plan premise: output-depth floor for in-brief token caps. Caps at
# or above this are saturation-compatible; below it they starve the run.
MIN_SATURATION_OUTPUT_TOKENS = 8192

_FOREIGN_MODEL_RE = re.compile(
    r"(?:--model|-Model|model\s*[:：])\s*[`'\"]?([A-Za-z0-9._-]+)", re.I)
_TOKEN_THRIFT_RE = re.compile(
    r"토큰\s*(?:절약|아끼|최소)|save\s+tokens?|minimi[sz]e\s+tokens?|"
    r"short\s+thinking|minimal\s+thinking|low[-\s]?effort", re.I)
_TOKEN_CAP_RE = re.compile(
    r"(?:max[_\s-]?tokens?|output[_\s-]?tokens?|최대\s*토큰)\s*[:=：]?\s*([0-9][0-9,]{2,})",
    re.I)


def model_token_guard(text: str, pinned_model: Optional[str] = None,
                      min_output_tokens: int = MIN_SATURATION_OUTPUT_TOKENS) -> List[str]:
    """Scan brief text for directives that fight the managed-model + max-token policy.

    Returns sorted findings (empty = clean). Non-blocking: the runner already
    force-passes -Model, so an in-brief model request is neutralized at
    dispatch - the finding exists so the conflict is visible in preflight
    output instead of silently ignored."""
    text = text or ""
    pinned = str(pinned_model or active_devin_model()).strip()
    findings: List[str] = []
    for m in _FOREIGN_MODEL_RE.finditer(text):
        cand = m.group(1).strip().lower()
        if cand and cand != pinned.lower():
            findings.append(f"model-override-requested:{m.group(1)} (pinned={pinned})")
    if _TOKEN_THRIFT_RE.search(text):
        findings.append("token-thrift-directive (max-token policy: full-depth inference, no token saving)")
    for m in _TOKEN_CAP_RE.finditer(text):
        n = int(m.group(1).replace(",", ""))
        if 0 < n < min_output_tokens:
            findings.append(f"token-cap-below-saturation:{n} (min={min_output_tokens})")
    return sorted(set(findings))


# Windows ctypes structures for fast, non-spawning memory and PID checks
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
STILL_ACTIVE = 259


def _warn(reason: str, error: Exception) -> None:
    """Keep stage/type diagnostics without exposing exception payloads."""
    print(f"[RUNNER WARN] reason={reason} errorType={type(error).__name__}", file=sys.stderr)


def _dispatch_receipt(proc: subprocess.CompletedProcess) -> Tuple[Optional[Dict[str, Any]], str]:
    """Require process success and an explicit dispatcher receipt, including dry runs."""
    if proc.returncode != 0:
        return None, "dispatcher-process-failed"
    parsed = None
    stdout = proc.stdout.strip()
    # Accept both whole pretty JSON and a final JSON object after progress lines.
    for candidate in [stdout, *stdout.splitlines()]:
        try:
            obj = json.loads(candidate)
        except (ValueError, TypeError):
            continue  # Progress text is not a dispatcher receipt.
        if isinstance(obj, dict):
            parsed = obj
    if parsed is None:
        return None, "dispatcher-result-missing"
    if type(parsed.get("ok")) is not bool or type(parsed.get("dryRun", False)) is not bool:
        return None, "dispatcher-result-invalid"
    if not parsed["ok"]:
        reason = parsed.get("reason")
        return None, reason if isinstance(reason, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,80}", reason) else "dispatcher-rejected"
    if parsed.get("queued") is True and parsed.get("subRunId") and parsed.get("started") is False:
        return parsed, ""
    if not parsed.get("dryRun") and (not isinstance(parsed.get("runDir"), str) or not parsed["runDir"].strip()):
        return None, "dispatcher-run-dir-missing"
    return parsed, ""


# Receipt reasons that mean "a competing sweep won the lock", not a real failure.
CONTENTION_REASON_RE = re.compile(r"in_progress|already_running|singleton|busy|lock", re.I)


def _rejection_reason(stdout: str) -> Optional[str]:
    """Pull a dispatcher 'ok:false' rejection reason out of raw stdout.

    _dispatch_receipt short-circuits on nonzero exit before parsing, so a
    rejection receipt printed by a dispatcher that then died nonzero would be
    misread as 'dispatcher-process-failed' and never retried. This recovers the
    reason so contention-class rejections still get their backoff retries."""
    for candidate in [stdout or "", *(stdout or "").splitlines()]:
        try:
            obj = json.loads(candidate)
        except (ValueError, TypeError):
            continue
        if isinstance(obj, dict) and obj.get("ok") is False and isinstance(obj.get("reason"), str):
            return obj["reason"]
    return None


def _hidden_run_kwargs() -> Dict[str, Any]:
    """subprocess kwargs that keep spawned helpers off the console window."""
    if _owp is not None:
        try:
            return _owp.headless_popen_kwargs(False)
        except Exception:
            pass
    if os.name == "nt":
        return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)}
    return {}


def _run_dispatch_capture(cmd: List[str]) -> subprocess.CompletedProcess:
    """Spawn the dispatcher hidden and capture stdout/stderr/exitCode + error trace.

    With owned_windows_process available, the run goes through
    run_headless_traced: CREATE_NO_WINDOW spawn, per-run stdout/stderr logs and
    one NDJSON trace row (exitCode, errorMessage, failureSignature) under
    runs/_traces/. A traced failure after spawn is reported, never re-run (a
    blind retry could double-submit); without the helper it falls back to a
    plain hidden subprocess.run."""
    if _owp is not None:
        try:
            log_dir = DEFAULT_RUNS_DIR / "_traces"
            log_dir.mkdir(parents=True, exist_ok=True)
            traced = _owp.run_headless_traced(
                cmd, timeout=None, log_dir=log_dir,
                alert_on_error=False, suppress_ui=True)
            rc = traced.get("exitCode")
            return subprocess.CompletedProcess(
                cmd, 1 if rc is None else rc,
                traced.get("stdout") or "", traced.get("stderr") or "")
        except Exception as failure:
            _warn("dispatch-traced-run-failed", failure)
            return subprocess.CompletedProcess(
                cmd, 1, "", f"traced-run-failed:{type(failure).__name__}")
    return subprocess.run(cmd, capture_output=True, text=True, check=False,
                          **_hidden_run_kwargs())


def _submit_dispatch(cmd: List[str], contend_wait_sec: float = 0.0,
                     sleep_fn: Any = time.sleep) -> Tuple[subprocess.CompletedProcess, Optional[Dict[str, Any]], str, int]:
    """Run the dispatcher, retrying contention-class rejections with backoff.

    The singleton/capacity gates are advisory: between our free observation and the
    dispatcher's own admission+CreateNew, a competing sweep can win the lock, so a
    one-shot submit loses runs that would succeed seconds later. Non-contention
    failures return immediately. `attempts` counts re-submits (0 = first try)."""
    arguments_for_sub = list(cmd)
    # Existing callers keep their launch options; only Sub may invoke the native dispatcher.
    if "-Brief" in cmd:
        brief = cmd[cmd.index("-Brief") + 1]
        mode = cmd[cmd.index("-Mode") + 1] if "-Mode" in cmd else "inherit"
        model = cmd[cmd.index("-Model") + 1] if "-Model" in cmd else active_devin_model()
        cmd = [sys.executable, "-B", str(DEFAULT_SUB_CLI), "submit-brief", brief, "--mode", mode]
        cmd.extend(["--model", model])
        if "-DryRun" in arguments_for_sub:
            cmd.append("--dry-run")
    deadline = time.monotonic() + max(0.0, contend_wait_sec)
    delays = backoff_delays(64, base=0.5, cap=8.0)
    attempts = 0
    while True:
        proc = _run_dispatch_capture(cmd)
        parsed, reason = _dispatch_receipt(proc)
        if parsed is None and proc.returncode != 0:
            alt = _rejection_reason(proc.stdout)
            if alt:
                reason = alt
        if parsed is not None or not CONTENTION_REASON_RE.search(reason or ""):
            return proc, parsed, reason, attempts
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return proc, parsed, reason, attempts
        d = min(delays[min(attempts, len(delays) - 1)], remaining)
        if d > 0:
            sleep_fn(d)
        attempts += 1


class MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ("dwLength", ctypes.c_ulong),
        ("dwMemoryLoad", ctypes.c_ulong),
        ("ullTotalPhys", ctypes.c_ulonglong),
        ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong),
        ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong),
        ("ullAvailVirtual", ctypes.c_ulonglong),
        ("sullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


def get_free_ram_gb() -> float:
    """Returns available physical RAM in GB using Windows API."""
    try:
        stat = MEMORYSTATUSEX()
        stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
            return round(stat.ullAvailPhys / (1024**3), 2)
    except Exception as e:
        _warn("memory-observation-failed", e)
    return -1.0


def is_pid_alive(pid: Optional[int]) -> bool:
    """Checks if a Windows process PID is currently alive without spawning a process."""
    if not pid or pid <= 0:
        return False
    try:
        h = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not h:
            return False
        ec = ctypes.c_ulong()
        ret = ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(ec))
        ctypes.windll.kernel32.CloseHandle(h)
        return bool(ret and ec.value == STILL_ACTIVE)
    except Exception as e:
        _warn("pid-observation-failed", e)
        return False


class _FILETIME(ctypes.Structure):
    _fields_ = [("dwLowDateTime", ctypes.c_ulong), ("dwHighDateTime", ctypes.c_ulong)]


def pid_start_time(pid: Optional[int]) -> Optional[dt.datetime]:
    """Process creation time (UTC) via GetProcessTimes; None when unavailable."""
    if not pid or pid <= 0:
        return None
    try:
        h = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not h:
            return None
        try:
            created, exited, kernel, user = _FILETIME(), _FILETIME(), _FILETIME(), _FILETIME()
            ok = ctypes.windll.kernel32.GetProcessTimes(
                h, ctypes.byref(created), ctypes.byref(exited), ctypes.byref(kernel), ctypes.byref(user))
            if not ok:
                return None
            ticks = (created.dwHighDateTime << 32) | created.dwLowDateTime
            epoch = dt.datetime(1601, 1, 1, tzinfo=dt.timezone.utc)
            return epoch + dt.timedelta(microseconds=ticks // 10)
        finally:
            ctypes.windll.kernel32.CloseHandle(h)
    except Exception as e:
        _warn("pid-start-time-failed", e)
        return None


def _pid_is_recycled(pid: Optional[int], started_at: Any) -> bool:
    """True when the process now bearing `pid` started after the lock's marker.

    Mirrors devin_dispatch.ps1 stale detection (dedupe-261101d R2): a dead
    dispatcher's pid can be recycled by an unrelated newer process, so a live
    pid alone cannot prove the lock is still held."""
    if not started_at:
        return False
    try:
        lock_t0 = dt.datetime.fromisoformat(str(started_at).replace("Z", "+00:00"))
        if lock_t0.tzinfo is None:
            lock_t0 = lock_t0.replace(tzinfo=dt.timezone.utc)
    except Exception:
        return False
    proc_t0 = pid_start_time(pid)
    return bool(proc_t0 and proc_t0 > lock_t0)


def _file_held_exclusive(path: Path) -> bool:
    """True when another process holds the file open without sharing.

    Mirrors the ps1 probe [IO.File]::Open(Open, ReadWrite, None): a live writer
    keeps the singleton open FileShare::None, so any open attempt fails; a file
    that opens cleanly has no exclusive holder."""
    try:
        fd = os.open(str(path), os.O_RDONLY)
    except PermissionError:
        return True
    except OSError:
        return False
    else:
        os.close(fd)
        return False


def get_concurrency_config() -> Tuple[int, int]:
    """Reads concurrency and RAM policy, applying the dispatcher's configured hard ceiling."""
    max_c = 20
    min_ram = 4
    hard_cap = 20
    cfg: Dict[str, Any] = {}
    if DEFAULT_CONFIG.is_file():
        try:
            loaded = json.loads(DEFAULT_CONFIG.read_text(encoding="utf-8-sig", errors="ignore"))
            if isinstance(loaded, dict):
                cfg = loaded
        except Exception as e:
            _warn("concurrency-config-read-failed", e)

    def _positive_int(value: Any) -> Optional[int]:
        try:
            number = int(value)
        except (TypeError, ValueError):
            return None
        return number if number > 0 else None

    max_c = _positive_int(cfg.get("maxConcurrent")) or max_c
    min_ram = _positive_int(cfg.get("minFreeRamGB")) or min_ram
    hard_cap = _positive_int(cfg.get("hardCapAbsolute")) or hard_cap
    env_c = os.environ.get("DEVIN_MAX_CONCURRENT")
    if env_c and env_c.isdigit():
        max_c = int(env_c)
    return max(1, min(max_c, hard_cap)), min_ram


def parse_lock_file(path: Path) -> Optional[Dict[str, Any]]:
    """Loads a lock file safely."""
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig", errors="ignore"))
        data["_lock_file"] = str(path)
        return data
    except Exception as e:
        _warn("lock-read-failed", e)
        return None


def get_active_locks() -> List[Dict[str, Any]]:
    """Scans locks directory for valid lock objects."""
    if not DEFAULT_LOCKS_DIR.is_dir():
        return []
    res = []
    for f in DEFAULT_LOCKS_DIR.glob("*.json"):
        if f.name.startswith("_"):
            continue
        obj = parse_lock_file(f)
        if obj:
            res.append(obj)
    return res


# --- Conflict resilience: shared lock classification + backoff primitives ---
LOCK_STALE_MINUTES = 5.0  # same grace window cmd_reap/cmd_status already use
DEAD_HELD_MIN_AGE_MINUTES = 60.0  # held reservations only reapable as dead well past launch grace


def backoff_delays(retries: int, base: float = 0.5, cap: float = 8.0, jitter: float = 0.5,
                   rand: Optional[Any] = None) -> List[float]:
    """Exponential backoff schedule with +/-jitter fraction, hard-capped at `cap` seconds."""
    rng = rand or random.uniform
    lo, hi = max(0.0, 1.0 - jitter), 1.0 + jitter
    return [round(min(cap, base * (2.0 ** i) * rng(lo, hi)), 3) for i in range(max(0, retries))]


def lock_observed_pid(lk: Dict[str, Any]) -> Optional[int]:
    """Best-known live PID for a run lock: run.json first (launcher may differ), then lock pid."""
    pid = lk.get("pid")
    run_dir = lk.get("runDir")
    if run_dir and os.path.isdir(run_dir):
        rj = Path(run_dir) / "runner-output" / "run.json"
        if rj.is_file():
            try:
                rd = json.loads(rj.read_text(encoding="utf-8-sig", errors="ignore"))
                return rd.get("pid") or rd.get("launchObservation", {}).get("pid") or pid
            except Exception as e:
                _warn("lock-run-receipt-read-failed", e)
    return pid


def lock_age_minutes(lk: Dict[str, Any], now: Optional[dt.datetime] = None) -> float:
    """Lock age in minutes; inf when startedAt is missing/unparseable."""
    started_at = lk.get("startedAt")
    if not started_at:
        return float("inf")
    try:
        t0 = dt.datetime.fromisoformat(str(started_at).replace("Z", "+00:00"))
        now = now or dt.datetime.now(dt.timezone.utc)
        return (now - t0).total_seconds() / 60.0
    except Exception as e:
        _warn("lock-age-invalid", e)
        return float("inf")


def classify_lock(lk: Dict[str, Any], alive_check: Any = is_pid_alive,
                  now: Optional[dt.datetime] = None,
                  stale_min: float = LOCK_STALE_MINUTES) -> str:
    """Classify a run lock as live, held by its dispatcher, fresh, or reapable."""
    # Only the dispatcher can consume a bound receipt under the reservation's
    # exclusive handle. PID state or a terminal summary cannot authorize a move.
    if lk.get("receiptContract") == "run_verified_command.v2" or lk.get("generation"):
        return "live" if alive_check(lock_observed_pid(lk)) else "held"
    # Check if run has already completed or been interrupted
    runner_comp = lk.get("runnerCompletion") or {}
    if runner_comp.get("status") in ("interrupted", "stopped", "timed_out", "cancelled") or runner_comp.get("stopAttempt"):
        return "held"
    if runner_comp.get("status") in ("passed", "failed", "completed") or runner_comp.get("processExit", {}).get("confirmed"):
        return "stale"
    run_dir = lk.get("runDir")
    if run_dir and os.path.isdir(run_dir):
        rj = Path(run_dir) / "runner-output" / "run.json"
        if rj.is_file():
            try:
                rd = json.loads(rj.read_text(encoding="utf-8-sig", errors="ignore"))
                if (rd.get("status") in ("interrupted", "stopped", "timed_out", "cancelled")
                        or rd.get("stopAttempt") or rd.get("interruptionReason")):
                    return "held"
                if rd.get("status") in ("passed", "failed", "completed") or rd.get("processExit", {}).get("confirmed"):
                    return "stale"
            except Exception:
                pass
    if alive_check(lock_observed_pid(lk)):
        return "live"
    return "fresh" if lock_age_minutes(lk, now) < stale_min else "stale"


def lock_report_item(lk: Dict[str, Any], now: Optional[dt.datetime] = None,
                     alive_check: Any = None) -> Dict[str, Any]:
    """Shared per-lock report row for cmd_status and cmd_reap.

    Both commands must classify and describe the same lock identically so the
    dead-lock count status warns about is exactly the set reap archives. `cls`
    is the classify_lock bucket: live/fresh = still active or inside the launch
    grace window, stale = verified dead and reapable, held = dispatcher-owned
    reservation or interrupted receipt that only the dispatcher (or a verified
    --dead-held pass) may release."""
    now = now or dt.datetime.now(dt.timezone.utc)
    alive_check = alive_check or is_pid_alive
    pid = lk.get("pid")
    run_dir = lk.get("runDir")
    started_at = lk.get("startedAt", "")
    brief = lk.get("brief", "")

    status = "unknown"
    observed_pid = pid
    if run_dir and os.path.isdir(run_dir):
        rj = Path(run_dir) / "runner-output" / "run.json"
        if rj.is_file():
            try:
                rd = json.loads(rj.read_text(encoding="utf-8-sig", errors="ignore"))
                status = rd.get("status", "unknown")
                observed_pid = rd.get("pid") or rd.get("launchObservation", {}).get("pid") or pid
            except Exception as e:
                _warn("lock-report-run-receipt-read-failed", e)

    dur_min = 0.0
    if started_at:
        try:
            t0 = dt.datetime.fromisoformat(str(started_at).replace("Z", "+00:00"))
            dur_min = round((now - t0).total_seconds() / 60.0, 1)
        except Exception as e:
            _warn("lock-report-start-time-invalid", e)

    lock_path = Path(lk["_lock_file"])
    return {
        "path": str(lock_path),
        "lock": lock_path.name,
        "brief": Path(brief).name if brief else "unknown",
        "pid": observed_pid,
        "alive": alive_check(observed_pid),
        "status": status,
        "terminal": status in ("interrupted", "passed", "failed", "timed_out", "completed", "cancelled")
                    or bool(lk.get("runnerCompletion", {}).get("processExit", {}).get("confirmed")),
        "dur_min": dur_min,
        "age_min": dur_min,
        "files": lk.get("files", []),
        "run_dir": run_dir,
        "record": lk,
        "cls": classify_lock(lk, alive_check=alive_check, now=now),
    }


def singleton_gate(locks_dir: Optional[Path] = None, alive_check: Any = is_pid_alive) -> Tuple[bool, Dict[str, Any]]:
    """Single pass over the _dispatch.singleton.lock.

    The ps1 dispatcher holds it open FileShare::None for a whole sweep, so a
    sharing-violation on read means a live holder ('held_locked'), while a
    readable file with a dead/blank pid is reapable ('reaped')."""
    lock_path = Path(locks_dir or DEFAULT_LOCKS_DIR) / "_dispatch.singleton.lock"
    try:
        raw = lock_path.read_text(encoding="utf-8-sig", errors="ignore")
    except FileNotFoundError:
        return True, {"state": "free"}
    except PermissionError:
        return False, {"state": "held_locked"}
    except OSError as e:
        return False, {"state": "held_locked", "error": str(e)}
    try:
        data = json.loads(raw)
        pid = data.get("pid") if isinstance(data, dict) else None
    except Exception as e:
        return False, {"state": "invalid_lock", "errorType": type(e).__name__}
    if pid and alive_check(pid):
        if not _pid_is_recycled(pid, data.get("startedAt")):
            return False, {"state": "held", "pid": pid}
        reason = "recycled-pid"
    elif pid:
        reason = "dead-pid"
    else:
        reason = "blank-pid"
    try:
        raw2 = lock_path.read_text(encoding="utf-8-sig", errors="ignore")
    except OSError:
        return False, {"state": "held_locked", "pid": pid}
    if raw2 != raw:
        return False, {"state": "held_locked", "pid": pid}  # peer recreated the lock between read and reap
    try:
        lock_path.unlink(missing_ok=True)
        return True, {"state": "reaped", "pid": pid, "reason": reason}
    except FileNotFoundError:
        return True, {"state": "free"}
    except PermissionError:
        return False, {"state": "held_locked", "pid": pid}
    except OSError as e:
        return False, {"state": "reap_failed", "pid": pid, "error": str(e)}


def _bounded_wait(wait_sec: float, probe: Any, base: float, cap: float,
                  sleep_fn: Any = time.sleep) -> Tuple[bool, Dict[str, Any]]:
    """Retry `probe()` (returns (ok, info)) with exponential backoff until wait_sec expires."""
    deadline = time.monotonic() + max(0.0, wait_sec)
    delays = backoff_delays(64, base=base, cap=cap)
    attempts, waited = 0, 0.0
    while True:
        ok, info = probe()
        if ok:
            return True, {"attempts": attempts, "waited_sec": round(waited, 2), **info}
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False, {"attempts": attempts, "waited_sec": round(waited, 2), **info}
        d = min(delays[min(attempts, len(delays) - 1)], remaining)
        if d > 0:
            sleep_fn(d)
            waited += d
        attempts += 1


def wait_for_singleton(wait_sec: float = 0.0, locks_dir: Optional[Path] = None,
                       alive_check: Any = is_pid_alive, sleep_fn: Any = time.sleep) -> Tuple[bool, Dict[str, Any]]:
    """Wait for the dispatch singleton to clear or a stale one to be reaped."""
    return _bounded_wait(wait_sec, lambda: singleton_gate(locks_dir, alive_check), 0.5, 8.0, sleep_fn)


def capacity_snapshot(alive_check: Any = is_pid_alive) -> Dict[str, Any]:
    """One-shot fleet capacity reading used by auto's admission check."""
    max_c, min_ram = get_concurrency_config()
    free_ram = get_free_ram_gb()
    locks = get_active_locks()
    active = sum(1 for lk in locks if classify_lock(lk, alive_check=alive_check) in ("live", "fresh"))
    ram_ok = free_ram <= 0 or free_ram >= min_ram  # unknown RAM (-1) never blocks
    ok = ram_ok and active < max_c
    reason = "ok" if ok else ("low_ram" if not ram_ok else "slots_full")
    return {"ok": ok, "reason": reason, "active": active, "maxConcurrent": max_c,
            "freeRamGB": free_ram, "minFreeRamGB": min_ram}


def wait_for_capacity(wait_sec: float = 0.0, alive_check: Any = is_pid_alive,
                      sleep_fn: Any = time.sleep) -> Tuple[bool, Dict[str, Any]]:
    """Poll fleet capacity with backoff until a slot + RAM free up or wait_sec expires."""
    def probe() -> Tuple[bool, Dict[str, Any]]:
        snap = capacity_snapshot(alive_check)
        return snap["ok"], snap
    return _bounded_wait(wait_sec, probe, 1.0, 15.0, sleep_fn)


def extract_brief_files(text: str) -> List[str]:
    """Extracts target write files from brief text."""
    paths = None
    try:
        out_s, err_s = sys.stdout, sys.stderr
        try:
            from scripts.orch.intent import intent
            paths = intent.brief_paths(text)
        finally:
            # The lazy intent->plan->common->coop_verify import chain swaps
            # sys.stdout/sys.stderr with fresh CP949 TextIOWrappers at import
            # time. Those wrappers own the shared buffer, so flush their
            # output, detach them from the buffer (otherwise their destructor
            # closes it and every later write raises "closed file"), then
            # restore the caller's stream objects.
            for stream, orig in ((sys.stdout, out_s), (sys.stderr, err_s)):
                if stream is orig or stream is None:
                    continue
                try:
                    stream.flush()
                except Exception:
                    pass
                try:
                    if isinstance(stream, io.TextIOWrapper):
                        stream.detach()
                except Exception:
                    pass
            sys.stdout, sys.stderr = out_s, err_s
        if paths:
            return sorted(list(set(paths)))
    except Exception as e:
        _warn("brief-scope-parser-failed", e)
    # Fallback regex extraction for lines like '수정 허용: ...' or 'files: ...'
    files: List[str] = []
    allow_re = re.compile(r"(?:수정\s*허용|변경\s*허용|allowed\s*files|files)\s*[:：]\s*([^\n]+)", re.I)
    m = allow_re.search(text)
    if m:
        raw_items = m.group(1).split(",")
        for item in raw_items:
            clean = item.strip().strip("`'\"")
            if clean and not clean.startswith("-"):
                files.append(clean.replace("\\", "/"))
    return sorted(list(set(files)))


def check_channel_dedup(brief_name: str, brief_hash: str) -> Optional[str]:
    """Checks if the brief already has a DONE or CHANNEL_DONE line in GROK_DOT_CHANNEL.md."""
    if not DEFAULT_CHANNEL.is_file():
        return None
    stem = Path(brief_name).stem
    # Match both exact stem and core stem (without date or PASTE_DEVIN prefix)
    core = re.sub(r"^PASTE_(?:DEVIN|CODEX|GROK|AGY)_", "", stem, flags=re.I)
    core = re.sub(r"_\d{8}$", "", core)

    try:
        # Read up to 8MB from channel
        with open(DEFAULT_CHANNEL, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            seek_pos = max(0, size - 8 * 1024 * 1024)
            f.seek(seek_pos)
            tail = f.read().decode("utf-8-sig", errors="replace")

        for line in tail.splitlines():
            if "| DONE |" in line or "| CHANNEL_DONE |" in line:
                if stem in line or (len(core) >= 8 and core in line):
                    return line.strip()
    except Exception as e:
        _warn("channel-dedup-read-failed", e)
    return None


def cmd_status(args: argparse.Namespace) -> int:
    """Prints a fast, compact overview of Devin's current execution status."""
    free_ram = get_free_ram_gb()
    max_c, min_ram = get_concurrency_config()
    locks = get_active_locks()

    alive_runs = []
    dead_locks = []
    held_locks = []
    now = dt.datetime.now(dt.timezone.utc)

    for lk in locks:
        item = lock_report_item(lk, now)
        if item["cls"] in ("live", "fresh"):
            alive_runs.append(item)
        elif item["cls"] == "held":
            held_locks.append(item)
        else:  # "stale": verified dead, exactly the set cmd_reap archives
            dead_locks.append(item)

    # Queue info
    queue_open = 0
    if DEFAULT_QUEUE_FILE.is_file():
        try:
            lines = DEFAULT_QUEUE_FILE.read_text(encoding="utf-8-sig", errors="ignore").splitlines()
            queue_open = sum(1 for l in lines if l.strip().startswith("- [ ]"))
        except Exception as e:
            _warn("status-queue-read-failed", e)

    pending_briefs = []
    if DEFAULT_DOWNLOADS.is_dir():
        pending_briefs = list(DEFAULT_DOWNLOADS.glob("PASTE_DEVIN_*.txt"))

    out_data = {
        "activeRuns": len(alive_runs),
        "deadLocks": len(dead_locks),
        "maxConcurrent": max_c,
        "freeSlots": max(0, max_c - len(alive_runs)),
        "freeRamGB": free_ram,
        "minFreeRamGB": min_ram,
        "queueOpenCount": queue_open,
        "downloadsBriefCount": len(pending_briefs),
        "runs": alive_runs,
        "stale": dead_locks,
        "heldLocks": len(held_locks),
        "held": held_locks,
    }

    if getattr(args, "json", False):
        print(json.dumps(out_data, indent=2, ensure_ascii=False))
        return 0

    print("=== Devin Fleet Status (demo-1 / Antigravity) ===")
    print(f"Active Runs: {len(alive_runs)} / {max_c} (Free slots: {max(0, max_c - len(alive_runs))}) | Free RAM: {free_ram} GB (min: {min_ram} GB)")
    print(f"Work Queue: {queue_open} open items in devin.md | {len(pending_briefs)} briefs in Downloads")

    if alive_runs:
        print("\n[Active Runs]")
        for r in alive_runs:
            print(f"  - PID {r['pid']} | {r['brief']} ({r['dur_min']}m elapsed, status={r['status']})")
            if r['files']:
                flist = ", ".join(r['files'][:3]) + ("..." if len(r['files']) > 3 else "")
                print(f"    files: {flist}")
    else:
        print("\n[Active Runs] (None currently running)")

    if dead_locks:
        print(f"\n[Warning] {len(dead_locks)} dead/stale lock(s) detected (Run 'python -B scripts/devin_runner.py reap' to clear):")
        for d in dead_locks[:3]:
            print(f"  - Lock {d['lock']} (PID {d['pid']}, {d['brief']}, elapsed {d['dur_min']}m)")

    if held_locks:
        print(f"\n[Held] {len(held_locks)} dispatcher-held lock(s) (reservations or interrupted receipts; "
              f"not auto-reaped - verified-dead owners: 'python -B scripts/devin_runner.py reap --dead-held'):")
        for h in held_locks[:3]:
            print(f"  - Lock {h['lock']} (PID {h['pid']}, {h['brief']}, elapsed {h['dur_min']}m)")

    return 0


def cmd_preflight(args: argparse.Namespace) -> int:
    """Preflights a Devin brief for SWE-2 fit, write scopes, and conflicts."""
    brief_path = Path(args.brief).resolve()
    if not brief_path.is_file():
        print(f"[PREFLIGHT FAIL] Brief file not found: {brief_path}")
        return 1

    text = brief_path.read_text(encoding="utf-8-sig", errors="replace")
    sha = hashlib.sha256(brief_path.read_bytes()).hexdigest()

    # 1. Check channel deduplication
    prior_done = check_channel_dedup(brief_path.name, sha)
    if prior_done and not getattr(args, "again", False):
        print(f"[PREFLIGHT BLOCKED] Brief is already marked DONE in channel:")
        print(f"  Evidence: {prior_done}")
        print("  (Use --again if you explicitly want to re-run an already-done brief)")
        return 3

    # 2. SWE-2 Task Fit Lint
    lint_res = None
    try:
        from scripts import devin_brief_lint
        lint_res = devin_brief_lint.lint_path(brief_path)
    except Exception as e:
        lint_res = {"fit": "UNKNOWN", "missing": [], "suggestions": [f"reason=lint-failed errorType={type(e).__name__}"]}

    # 3. Extract write scope files
    files = extract_brief_files(text)

    # 3b. Managed-model pin + max-token guard. Dispatch force-passes
    # -Model; conflicts inside the brief are surfaced as warnings.
    guard_findings = model_token_guard(text)

    # 4. Check overlap. The dispatcher owns reservation reconciliation.
    active_locks = get_active_locks()
    overlap_hits = []
    legacy_stale = []
    for lk in active_locks:
        klass = classify_lock(lk)
        if klass == "stale":
            legacy_stale.append(Path(lk["_lock_file"]).name)
            continue
        if klass == "fresh":
            continue  # dead pid inside the grace window: legacy non-blocking skip
        lk_files = [f.replace("\\", "/").lower() for f in lk.get("files", [])]
        for f in files:
            f_norm = f.replace("\\", "/").lower()
            if f_norm in lk_files:
                overlap_hits.append((f, lk.get("brief", "peer")))

    # Output verdict
    status = "GO"
    reasons = []

    if not lint_res or lint_res.get("fit") == "UNKNOWN":
        status = "BLOCKED_LINT"
        reasons.append("reason=lint-failed: SWE-2 fit could not be evaluated.")
    elif lint_res.get("fit") == "SPLIT":
        status = "WARN_SPLIT"
        reasons.append("Brief is flagged SPLIT by SWE-2 linter (missing sections or too broad).")
    elif lint_res and lint_res.get("fit") == "HANDOFF":
        status = "BLOCKED_FIT"
        reasons.append("Brief is flagged HANDOFF by SWE-2 linter (must be split or refined).")

    if overlap_hits:
        status = "BLOCKED_OVERLAP"
        for f, peer in overlap_hits:
            reasons.append(f"File '{f}' overlaps with active run '{Path(peer).name}'")

    print(f"=== Devin Brief Preflight: {brief_path.name} ===")
    print(f"Verdict: {status}")
    print(f"Model Pin: {active_devin_model()} (forced at dispatch)")
    print(f"Target Files ({len(files)}): {', '.join(files) if files else '(Read-only / Unspecified)'}")
    if legacy_stale:
        print(f"[DISPATCHER RECONCILIATION] Stale legacy reservations: {', '.join(legacy_stale)}")

    if lint_res:
        print(f"SWE-2 Fit: {lint_res.get('fit')} (Steps: {lint_res.get('stepCount', 0)})")
        if lint_res.get("missing"):
            print(f"Missing items: {', '.join(lint_res.get('missing', []))}")
        if lint_res.get("suggestions"):
            print("Suggestions:")
            for s in lint_res.get("suggestions", [])[:3]:
                print(f"  - {s}")

    for f in guard_findings:
        print(f"  ! model-token-guard: {f}")

    if reasons:
        print("\nBlockers / Warnings:")
        for r in reasons:
            print(f"  ! {r}")

    if status.startswith("BLOCKED"):
        return 3
    return 0


def cmd_dispatch(args: argparse.Namespace) -> int:
    """Register a Devin brief with Sub after preflight validation."""
    brief_path = Path(args.brief).resolve()
    if not brief_path.is_file():
        print(f"[DISPATCH FAIL] Brief file not found: {brief_path}")
        return 1

    # Run preflight first unless --force is specified
    if not getattr(args, "force", False):
        pf_args = argparse.Namespace(brief=str(brief_path), again=getattr(args, "again", False))
        rc = cmd_preflight(pf_args)
        if rc != 0 and rc != 2:
            print("\n[DISPATCH ABORTED] Preflight failed. Fix issues above or run with --force.")
            return rc

    if not DEFAULT_DISPATCH_PS1.is_file():
        print(f"[DISPATCH FAIL] devin_dispatch.ps1 not found at: {DEFAULT_DISPATCH_PS1}")
        return 1

    cmd = [
        "powershell",
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        str(DEFAULT_DISPATCH_PS1),
        "-Brief",
        str(brief_path),
        "-Model",
        active_devin_model(),
    ]

    if getattr(args, "dry_run", False):
        cmd.append("-DryRun")
    mode = getattr(args, "mode", None)
    if mode and mode not in ("inherit", "auto"):
        cmd.extend(["-Mode", mode])

    print(f"\n[DISPATCHING] Spawning Devin dispatcher for: {brief_path.name}...")
    try:
        wait_busy = max(0.0, float(getattr(args, "wait_busy", DISPATCH_CONTEND_WAIT_FLOOR_SEC) or 0.0))
        proc, parsed, reason, attempts = _submit_dispatch(cmd, wait_busy)
        stdout = proc.stdout.strip()
        stderr = proc.stderr.strip()
        if attempts:
            print(f"[DISPATCH] Contention cleared after {attempts} backoff re-submit(s).")

        if parsed is None:
            print(f"[DISPATCH REJECTED] reason={reason} exitCode={proc.returncode}")
            return proc.returncode or 3
        print("[SUB REUSED]" if parsed.get("deduped") else "[SUB QUEUED]" if parsed.get("queued") else "[DISPATCH SUCCESS]")
        print(json.dumps(parsed, ensure_ascii=False))
        print(f"  Run Directory: {parsed.get('runDir')}")
        print(f"  Hash: {parsed.get('hash')}")
        if parsed.get("dryRun"):
            print("  Mode: DRY RUN (no process spawned)")
        else:
            print(f"  Lock File: {parsed.get('runLock')}")
    except Exception as e:
        print(f"[DISPATCH EXCEPTION] reason=dispatcher-spawn-failed errorType={type(e).__name__}")
        return 1

    if not parsed.get("dryRun"):
        run_id = parsed.get("subRunId")
        if getattr(args, "wait", 0):
            return cmd_result(argparse.Namespace(run_id=run_id, wait=args.wait))
        if run_id:
            print(f"  Result: python -B scripts/devin_runner.py result {run_id}")
    return 0


def _row_view(run_id: str, row: dict) -> dict:
    """Project one batch_status row into the observed result view."""
    state = row["state"]
    if (any(key in row and type(row[key]) is not bool for key in ("terminal", "accepted", "returned"))
            or not isinstance(row.get("acceptanceStatus", ""), str)
            or (state == "DONE" and not all(k in row for k in ("terminal", "returned", "accepted")))):
        return _unavailable_view(run_id, "malformed-sub-result")
    returned = row.get("returned") is True
    terminal = row.get("terminal") is True
    acceptance = row.get("acceptanceStatus", "UNKNOWN")
    accepted = (state == "DONE" and terminal and returned and acceptance == "PASS"
                and row.get("accepted") is True)
    if not terminal or (acceptance == "PASS" and not accepted):
        acceptance = "UNKNOWN"
    reason = row.get("reason")
    reason_code = reason.partition(":")[0].strip() if isinstance(reason, str) else ""
    if not reason_code and not accepted and terminal:
        reason_code = "receipt-unconfirmed" if acceptance != "FAIL" else "acceptance-failed"
    return {"run_id": run_id, "state": state, "started": row.get("started") is True,
            "nativeAcceptance": {key: row.get(key) for key in ("accepted", "acceptanceStatus", "returned")},
            "terminal": terminal, "returned": returned, "accepted": accepted,
            "acceptanceStatus": acceptance, "modelSeen": row.get("modelSeen") or "",
            "result_dir": row.get("result_dir") if returned else None,
            "reason": reason_code if re.fullmatch(r"[A-Za-z0-9_-]{1,80}", reason_code) else ""}


def _unavailable_view(run_id: str, reason: str) -> dict:
    return {"run_id": run_id, "state": "UNKNOWN", "accepted": False, "reason": reason}


def read_sub_results(run_ids, timeout: float) -> list:
    """Read N exact Sub registrations through ONE `status --run-id ...` batch call.

    devin_sub's status accepts repeated --run-id and answers with
    {"ok": True, "runs": [...]}; previously every result read spawned its own
    devin_sub process (~0.3-0.6s each plus its JSON parse)."""
    if __package__:
        from .devin_offload_cli import RUN_ID_RE
    else:
        from devin_offload_cli import RUN_ID_RE
    ids = list(run_ids)
    valid = dict.fromkeys(rid for rid in ids if isinstance(rid, str) and RUN_ID_RE.fullmatch(rid))
    views = {}
    if valid:
        command = [sys.executable, "-B", str(DEFAULT_SUB_CLI), "status"]
        for rid in valid:
            command += ["--run-id", rid]
        rows, ok_receipt = None, False
        try:
            observed = subprocess.run(command, capture_output=True, encoding="utf-8",
                                      errors="replace", timeout=timeout, check=False,
                                      **_hidden_run_kwargs())
            receipt = json.loads(observed.stdout)
            rows = receipt.get("runs") if isinstance(receipt, dict) else None
            ok_receipt = isinstance(rows, list) and (
                (observed.returncode == 0 and receipt.get("ok") is True)
                or (observed.returncode == 1 and receipt.get("ok") is False))
        except (OSError, ValueError, subprocess.TimeoutExpired):
            pass
        matches = {rid: [] for rid in valid}
        for row in rows if ok_receipt else ():
            key = row.get("run_id") if isinstance(row, dict) else None
            if isinstance(key, str) and key in matches:
                matches[key].append(row)
        for rid, found in matches.items():
            if len(found) == 1 and isinstance(found[0].get("state"), str) and found[0]["state"].strip():
                views[rid] = _row_view(rid, found[0])
            else:
                reason = "duplicate-sub-result" if len(found) > 1 else "sub-result-unavailable"
                views[rid] = _unavailable_view(rid, reason)
        # batch_status returns ok=false for a partial registration lookup only.
        if ok_receipt and not receipt["ok"] and all(row["state"] != "UNKNOWN" for row in views.values()):
            views = {rid: _unavailable_view(rid, "contradictory-batch-status") for rid in valid}
    return [views[rid] if isinstance(rid, str) and rid in views
            else _unavailable_view(rid if isinstance(rid, str) else "", "invalid-sub-run-id") for rid in ids]


def read_sub_result(run_id: str, timeout: float) -> dict:
    """Read one exact Sub registration through its passive batch interface."""
    return read_sub_results([run_id], timeout)[0]


def cmd_result(args: argparse.Namespace) -> int:
    """Print the observed result(s) without resubmitting or modifying the run(s)."""
    ids = args.run_id if isinstance(args.run_id, list) else [args.run_id]
    deadline = time.monotonic() + args.wait
    timeout = min(15, args.wait) if args.wait else 15
    attempt = 0
    while True:
        views = read_sub_results(ids, timeout)
        waiting = any(not v.get("terminal") and v["state"] in {"PENDING", "DISPATCHING", "RUNNING"}
                      for v in views)
        remaining = deadline - time.monotonic()
        if not waiting or remaining <= 0:
            break
        # Adaptive: early polls catch fast finishes cheaply; long waits back
        # off toward a 5s ceiling instead of re-polling at the floor forever.
        delay = min(5.0, 1.0 * (1.6 ** attempt), max(0.0, remaining))
        if delay > 0:
            time.sleep(delay)
        attempt += 1
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        timeout = min(15, remaining)
    if len(views) == 1:
        print(json.dumps(views[0], ensure_ascii=False))
    else:
        print(json.dumps({"runs": views}, ensure_ascii=False))
    if all(v["accepted"] for v in views):
        return 0
    return 8 if waiting else 1


def _monitor_row(run_dir: Path) -> str:
    """One-line batch status: name | status | verdict | exit | elapsed."""
    status, exit_code, verdict, elapsed = "unknown", "-", "-", "-"
    rj_file = run_dir / "runner-output" / "run.json"
    if rj_file.is_file():
        try:
            rj = json.loads(rj_file.read_text(encoding="utf-8-sig", errors="ignore"))
            status = rj.get("status", "unknown")
            if rj.get("exitCode") is not None:
                exit_code = str(rj.get("exitCode"))
        except Exception:
            pass
    v_file = run_dir / "verdict.txt"
    if v_file.is_file():
        try:
            parts = v_file.read_text(encoding="utf-8-sig", errors="ignore").split()
            if parts:
                verdict = parts[0]
        except Exception:
            pass
    m = re.match(r"^(?:dispatch-)?(\d{8})-(\d{6})_", run_dir.name)
    if m:
        try:
            t0 = dt.datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M%S")
            elapsed = f"{int((dt.datetime.now() - t0).total_seconds() // 60)}m"
        except Exception:
            pass
    return f"{run_dir.name} | status={status} | verdict={verdict} | exit={exit_code} | elapsed={elapsed}"


def cmd_monitor(args: argparse.Namespace) -> int:
    """Monitors an active or completed Devin run and reads channel/verdict lines."""
    if getattr(args, "last", 0):
        rows = sorted((r for r in DEFAULT_RUNS_DIR.glob("*")
                       if r.is_dir() and not r.name.startswith("_")),
                      key=lambda p: p.stat().st_mtime, reverse=True)[: args.last]
        if not rows:
            print("[MONITOR] No run directories found.")
            return 1
        print(f"=== Last {len(rows)} run(s) ===")
        for r in rows:
            print("  " + _monitor_row(r))
        return 0

    target = args.target
    run_dir: Optional[Path] = None

    if target:
        t_path = Path(target)
        if t_path.is_dir() and "runs" in str(t_path):
            run_dir = t_path
        elif t_path.is_file():
            # Find runDir from locks or runs matching brief name
            stem = t_path.stem
            for r in DEFAULT_RUNS_DIR.glob(f"*_{stem}_*"):
                if r.is_dir():
                    run_dir = r
                    break
        if not run_dir:
            # Match by substring in run directory name, or PID / brief keyword in meta.json
            target_str = str(target).strip()
            for r in sorted(DEFAULT_RUNS_DIR.glob("*"), key=lambda p: p.stat().st_mtime if p.is_dir() else 0, reverse=True):
                if not r.is_dir() or r.name.startswith("_"):
                    continue
                if target_str.lower() in r.name.lower():
                    run_dir = r
                    break
                meta_file = r / "meta.json"
                if meta_file.is_file():
                    try:
                        content = meta_file.read_text(encoding="utf-8", errors="ignore")
                        if target_str in content:
                            run_dir = r
                            break
                    except Exception:
                        pass
    else:
        # Default to the most recent run in runs/
        runs = sorted(DEFAULT_RUNS_DIR.glob("*"), key=lambda p: p.stat().st_mtime if p.is_dir() else 0, reverse=True)
        for r in runs:
            if r.is_dir() and not r.name.startswith("_"):
                run_dir = r
                break

    if not run_dir or not run_dir.is_dir():
        print("[MONITOR] No matching run directory found.")
        return 1

    print(f"=== Monitoring Run: {run_dir.name} ===")
    meta_file = run_dir / "meta.json"
    rj_file = run_dir / "runner-output" / "run.json"
    verdict_file = run_dir / "verdict.txt"
    read_failed = False

    if meta_file.is_file():
        try:
            meta = json.loads(meta_file.read_text(encoding="utf-8-sig", errors="ignore"))
            print(f"Brief: {Path(meta.get('brief', '')).name}")
            print(f"StartedAt: {meta.get('startedAt')}")
            print(f"Launcher PID: {meta.get('pid')}")
        except Exception as e:
            _warn("monitor-meta-read-failed", e)
            read_failed = True

    status = "unknown"
    exit_code = None
    if rj_file.is_file():
        try:
            rj = json.loads(rj_file.read_text(encoding="utf-8-sig", errors="ignore"))
            status = rj.get("status", "running")
            exit_code = rj.get("exitCode")
            launched_pid = rj.get("pid") or rj.get("launchObservation", {}).get("pid")
            print(f"Devin Executable PID: {launched_pid} (alive={is_pid_alive(launched_pid)})")
        except Exception as e:
            _warn("run-receipt-read-failed", e)
            read_failed = True

    print(f"Current Status: {status} | Exit Code: {exit_code}")

    if verdict_file.is_file():
        print(f"Verdict: {verdict_file.read_text(encoding='utf-8-sig', errors='ignore').strip()}")

    # Check Channel line for this run
    if DEFAULT_CHANNEL.is_file():
        core_name = re.sub(r"^\d{8}-\d{6}_PASTE_DEVIN_", "", run_dir.name)
        core_name = re.sub(r"_[0-9a-f]{8}$", "", core_name)
        try:
            lines = DEFAULT_CHANNEL.read_text(encoding="utf-8-sig", errors="ignore").splitlines()
            for l in reversed(lines[-50:]):
                if core_name in l:
                    print(f"Channel Line:\n  {l.strip()}")
                    break
        except Exception as e:
            _warn("monitor-channel-read-failed", e)
            read_failed = True

    return 1 if read_failed else 0


def _session_helpers_dead(lk: Dict[str, Any]) -> bool:
    """Every *.pid helper file in the run dir (top level + runner-output) must
    name a dead process. Missing run dir or unreadable pid file counts as dead."""
    run_dir = lk.get("runDir") or ""
    if not run_dir or not os.path.isdir(run_dir):
        return True
    for pid_file in list(Path(run_dir).glob("*.pid")) + list(Path(run_dir, "runner-output").glob("*.pid")):
        try:
            raw = pid_file.read_text(encoding="utf-8-sig", errors="ignore").strip()
            pid = int(raw.split()[0]) if raw else None
        except Exception:
            pid = None
        if pid and is_pid_alive(pid):
            return False
    return True


def dead_held_locks(locks: List[Dict[str, Any]], now: Optional[dt.datetime] = None) -> List[Dict[str, Any]]:
    """'held' receipt locks whose owning session is provably dead.

    classify_lock marks receiptContract/generation locks 'held' when the
    observed pid is dead, because the dispatcher alone may release them and
    only on a verified exit receipt. An owner that died before producing a
    receipt leaves the reservation fenced forever; --dead-held is the janitor
    path for that case. A lock qualifies only when every death signal holds:
    observed pid dead, all session-helper pids dead, no live exclusive holder
    on the lock file itself, and the reservation far past launch grace."""
    now = now or dt.datetime.now(dt.timezone.utc)
    out = []
    for lk in locks:
        if classify_lock(lk) != "held":
            continue
        age_min = lock_age_minutes(lk, now)
        if age_min <= DEAD_HELD_MIN_AGE_MINUTES:
            continue  # a young held lock may still be consumed by a live dispatcher
        if is_pid_alive(lock_observed_pid(lk)):
            continue
        path = Path(lk["_lock_file"])
        if _file_held_exclusive(path):
            continue  # a live process still holds the reservation file open
        if not _session_helpers_dead(lk):
            continue
        out.append({
            "path": path,
            "pid": lock_observed_pid(lk),
            "brief": lk.get("brief"),
            "age_min": round(age_min, 1),
            "status": "held-dead",
        })
    return out


def cmd_reap(args: argparse.Namespace) -> int:
    """Clean rollback state: stale run locks are archived, the dispatch
    singleton is reclaimed through the guarded singleton_gate path.

    Live, fresh and dispatcher-owned (receiptContract/generation) locks stay
    put; the dispatcher alone releases its own active run reservations.
    --dead-held additionally archives held locks whose owning session is
    provably dead (dead run pid + dead helper pids + no exclusive holder +
    age > DEAD_HELD_MIN_AGE_MINUTES); archiving moves, never deletes."""
    failures = 0
    ok_gate, gate = singleton_gate()
    gstate = gate.get("state")
    if gstate == "reaped":
        print(f"[REAPED] Removed stale singleton lock (pid={gate.get('pid')} reason={gate.get('reason')}).")
    elif gstate == "invalid_lock":
        # Corrupt singleton blocks every future sweep. Reclaim it only when no
        # process holds it open (a live writer keeps FileShare::None, which the
        # probe detects); singleton_gate itself keeps its read-only contract.
        singleton_path = DEFAULT_LOCKS_DIR / "_dispatch.singleton.lock"
        if _file_held_exclusive(singleton_path):
            print("[SKIP] Corrupt singleton lock is held open by a live writer.")
        else:
            try:
                singleton_path.unlink(missing_ok=True)
                print("[REAPED] Removed corrupt singleton lock (no open holder).")
            except OSError as e:
                _warn("singleton-reap-failed", e)
                failures += 1
    elif gstate in ("held", "held_locked"):
        print(f"[SKIP] Dispatch singleton held by a live dispatcher (state={gstate}, pid={gate.get('pid')}).")
    elif not ok_gate:
        _warn("singleton-reap-failed", RuntimeError(str(gstate)))
        failures += 1

    locks = get_active_locks()
    dead = []
    held = []
    now = dt.datetime.now(dt.timezone.utc)

    # Same classifier as cmd_status: a lock is reapable exactly when
    # classify_lock returns "stale" (terminal receipt, or dead pid past the
    # launch grace). "held" reservations/interrupted receipts stay fenced for
    # the dispatcher and are only promoted by the --dead-held janitor path.
    for lk in locks:
        item = lock_report_item(lk, now)
        if item["cls"] == "stale":
            dead.append(item)
        elif item["cls"] == "held":
            held.append(item)

    if getattr(args, "dead_held", False):
        promoted = dead_held_locks(locks, now)
        dead += promoted
        promoted_paths = {str(d["path"]) for d in promoted}
        held = [h for h in held if h["path"] not in promoted_paths]

    print(f"=== Devin Dead Lock Reaper ===")
    if not dead:
        if held:
            print(f"No reapable dead locks found; {len(held)} dispatcher-held lock(s) skipped "
                  f"(reservations/interrupted receipts; owners dead >{int(DEAD_HELD_MIN_AGE_MINUTES)}m: 'reap --dead-held').")
        else:
            print("No dead locks found. All locks belong to live processes or fresh runs.")
        return 1 if failures else 0

    stale_dir = DEFAULT_LOCKS_DIR / f"_stale_{now.strftime('%Y%m%d')}"
    print(f"Found {len(dead)} dead lock file(s); archiving to {stale_dir.name}/")
    if held:
        print(f"[SKIP] {len(held)} dispatcher-held lock(s) stay (not auto-reaped; 'reap --dead-held' for provably-dead owners).")
    for d in dead:
        src = Path(d["path"])
        try:
            stale_dir.mkdir(parents=True, exist_ok=True)
            dest = stale_dir / src.name
            if dest.exists():
                dest = stale_dir / f"{src.name}.{int(time.time())}"
            src.rename(dest)
            print(f"  - {src.name}: PID {d['pid']} dead, started {d['age_min']} min ago ({d['brief']}) -> {dest.name}")
        except Exception as e:
            print(f"[REAP FAIL] reason=lock-archive-failed file={src.name} errorType={type(e).__name__}")
            failures += 1

    return 1 if failures else 0


def cmd_queue(args: argparse.Namespace) -> int:
    """Displays open work items in devin.md and pending Downloads briefs."""
    print("=== Devin Queue Status ===")
    if DEFAULT_QUEUE_FILE.is_file():
        print(f"\n[Queue File: {DEFAULT_QUEUE_FILE}]")
        lines = DEFAULT_QUEUE_FILE.read_text(encoding="utf-8-sig", errors="ignore").splitlines()
        open_items = [l.strip() for l in lines if l.strip().startswith("- [ ]")]
        claimed_items = [l.strip() for l in lines if l.strip().startswith("- [~]")]
        print(f"Open Tasks ({len(open_items)}):")
        for item in open_items[:5]:
            print(f"  {item}")
        if len(open_items) > 5:
            print(f"  ... and {len(open_items) - 5} more")

        if claimed_items:
            print(f"\nClaimed / In-Progress Tasks ({len(claimed_items)}):")
            for item in claimed_items:
                print(f"  {item}")

    if DEFAULT_DOWNLOADS.is_dir():
        briefs = sorted(list(DEFAULT_DOWNLOADS.glob("PASTE_DEVIN_*.txt")), key=lambda p: p.stat().st_mtime, reverse=True)
        print(f"\n[Pending Briefs in Downloads ({len(briefs)})]")
        for b in briefs[:5]:
            print(f"  - {b.name} ({round(b.stat().st_size / 1024, 1)} KB)")
        if len(briefs) > 5:
            print(f"  ... and {len(briefs) - 5} more")

    return 0


def resolve_brief(target: Optional[str]) -> Optional[Path]:
    """Resolves brief file from direct path, keyword in Downloads, or devin.md queue."""
    if target:
        p = Path(target)
        if p.is_file():
            return p.resolve()
        # Check in Downloads
        cand = DEFAULT_DOWNLOADS / p.name
        if cand.is_file():
            return cand.resolve()
        # Search keyword in Downloads
        matches = sorted(
            list(DEFAULT_DOWNLOADS.glob(f"PASTE_DEVIN_*{target}*.txt")),
            key=lambda x: x.stat().st_mtime,
            reverse=True,
        )
        if matches:
            return matches[0].resolve()

    # If target is "next", "queue", or empty, try agent queue devin.md
    if (not target or target.lower() in ("next", "queue", "auto")) and DEFAULT_QUEUE_FILE.is_file():
        try:
            lines = DEFAULT_QUEUE_FILE.read_text(encoding="utf-8-sig", errors="ignore").splitlines()
            for line in lines:
                if line.strip().startswith("- [ ]"):
                    m = re.search(r"\b(PASTE_DEVIN_[A-Za-z0-9_-]+)", line)
                    if m:
                        slug = m.group(1)
                        for cand in DEFAULT_DOWNLOADS.glob(f"{slug}*.txt"):
                            if cand.is_file():
                                return cand.resolve()
        except Exception as e:
            _warn("brief-queue-read-failed", e)
    return None


def _tail_lines(path: Path, count: int, window: int = 262144) -> list:
    """Last `count` lines via a bounded tail seek — no full-file re-read per poll tick."""
    try:
        size = path.stat().st_size
        with path.open("rb") as f:
            f.seek(max(0, size - window))
            return f.read().decode("utf-8-sig", errors="ignore").splitlines()[-count:]
    except OSError:
        return []


def _wait_for_run(run_dir: Path, brief_name: str, timeout_sec: int = 1800, poll_sec: int = 10) -> Dict[str, Any]:
    t0 = time.time()
    core_name = re.sub(r"^\d{8}-\d{6}_PASTE_DEVIN_", "", run_dir.name)
    core_name = re.sub(r"_[0-9a-f]{8}$", "", core_name)
    stem = Path(brief_name).stem

    print(f"[AUTO] Polling run in {run_dir.name} (timeout={timeout_sec}s, poll={poll_sec}s)...")
    attempt = 0
    while time.time() - t0 < timeout_sec:
        # Adaptive cadence: finish/failure surfaces within ~1s early on, then the
        # tick backs off toward poll_sec so a 30-minute run does not re-read the
        # channel file at a fixed interval for its whole life.
        delay = min(float(poll_sec), max(1.0, 1.5 ** attempt),
                    max(0.0, timeout_sec - (time.time() - t0)))
        if delay > 0:
            time.sleep(delay)
        attempt += 1
        elapsed_min = round((time.time() - t0) / 60.0, 1)

        # 1. Check if verdict.txt or result.txt is written
        vf = run_dir / "verdict.txt"
        if not vf.is_file():
            vf = run_dir / "result.txt"
        if vf.is_file():
            verdict = vf.read_text(encoding="utf-8-sig", errors="ignore").strip()
            tag = re.match(r"^(FAIL(?:ED)?|BLOCKED)\b", verdict, re.I)
            status = ("BLOCKED" if tag[1].upper() == "BLOCKED" else "FAILED") if tag else "REPORTED_DONE"
            reason = "verdict-reported-failure" if tag else "completion-evidence-unverified"
            print(f"\n[AUTO REPORT] status={status} reason={reason} (elapsed: {elapsed_min}m)")
            return {"status": status, "reason": reason, "verdict": verdict, "elapsed_min": elapsed_min, "runDir": str(run_dir)}

        # 2. Check Channel lines for DONE / FAILED / BLOCKED
        if DEFAULT_CHANNEL.is_file():
            try:
                tail = _tail_lines(DEFAULT_CHANNEL, 40)
                for line in reversed(tail):
                    if ("| DONE |" in line or "| CHANNEL_DONE |" in line or "| FAILED |" in line or "| BLOCKED |" in line):
                        if core_name in line or stem in line:
                            status = "FAILED" if "| FAILED |" in line else "BLOCKED" if "| BLOCKED |" in line else "REPORTED_DONE"
                            reason = "channel-reported-failure" if status != "REPORTED_DONE" else "completion-evidence-unverified"
                            print(f"\n[AUTO REPORT] status={status} reason={reason} (elapsed: {elapsed_min}m)")
                            return {"status": status, "reason": reason, "channel": line.strip(), "elapsed_min": elapsed_min, "runDir": str(run_dir)}
            except Exception as e:
                _warn("channel-read-failed", e)

        # 3. Check run.json
        rj_file = run_dir / "runner-output" / "run.json"
        if rj_file.is_file():
            try:
                rj = json.loads(rj_file.read_text(encoding="utf-8-sig", errors="ignore"))
                if rj.get("status") in ("finished", "exited", "stopped"):
                    ec = rj.get("exitCode")
                    print(f"\n[AUTO FINISHED] Process exited with code {ec} (elapsed: {elapsed_min}m)")
                    return {"status": "EXITED", "exitCode": ec, "elapsed_min": elapsed_min, "runDir": str(run_dir)}
            except Exception as e:
                _warn("run-receipt-read-failed", e)

        sys.stdout.write(f"\r[AUTO] Running... {elapsed_min}m elapsed")
        sys.stdout.flush()

    print(f"\n[AUTO TIMEOUT] Execution exceeded {timeout_sec}s.")
    return {"status": "TIMEOUT", "elapsed_min": round(timeout_sec / 60.0, 1), "runDir": str(run_dir)}


def wait_for_sub_start(receipt, brief_path, timeout, poll=2):
    """Observe the exact registered intent; never submit a second request while waiting."""
    rid = receipt.get("subRunId", "")
    if not re.fullmatch(r"[A-Za-z0-9_-]+", rid):
        return dict(receipt, ok=False, reason="sub_identity_invalid")
    deadline = time.monotonic() + max(0, timeout)
    record = DEFAULT_SUB_CLI.parent / "runs" / rid / "sub-run.json"
    attempt = 0
    while True:
        try:
            row = json.loads(record.read_text(encoding="utf-8"))
            if (not isinstance(row, dict) or row.get("id") != rid or Path(row.get("brief", "")).resolve() != brief_path.resolve()
                    or row.get("sourceBriefSha256") != receipt.get("sourceBriefSha256")):
                return dict(receipt, ok=False, reason="sub_binding_unconfirmed")
            if row.get("runDir") and row.get("state") in ("RUNNING", "DONE", "NEEDS_CONFIRM"):
                run_dir = Path(row["runDir"]).resolve()
                if run_dir.parent != DEFAULT_RUNS_DIR.resolve():
                    return dict(receipt, ok=False, reason="sub_run_dir_invalid")
                return dict(receipt, ok=True, queued=False, started=bool(row.get("pid")),
                            state=row["state"], pid=row.get("pid"), runDir=str(run_dir))
            if row.get("state") not in ("PENDING", "DISPATCHING"):
                return dict(receipt, ok=False, state=row.get("state"), reason=row.get("reason"))
        except (OSError, ValueError, TypeError):
            return dict(receipt, ok=False, reason="sub_binding_unconfirmed")
        if time.monotonic() >= deadline:
            return dict(receipt, waitTimedOut=True, reason="sub_start_wait_timeout")
        # Adaptive: PENDING usually resolves within seconds; back off toward an
        # 8s ceiling instead of hammering the record at a fixed 2s forever.
        step = min(8.0, max(0.5, (poll / 2.0) * (1.5 ** attempt)),
                   max(0.0, deadline - time.monotonic()))
        attempt += 1
        if step > 0:
            time.sleep(step)


def publish_brief_revision(brief: Path, original: str) -> Path:
    """Publish a complete next revision without overwriting a concurrent producer."""
    base = re.sub(r"_R\d+$", "", brief.stem)
    revision = 2
    while True:
        target = brief.with_name(f"{base}_R{revision}.txt")
        content = re.sub(r"#\s*PASTE_DEVIN_[^\n]+", f"# {target.stem}", original)
        content = re.sub(r"(?im)^([ \t-]*(?:상태|status)[ \t]*:[ \t]*)[^\n]+", r"\g<1>SUB-MANAGED", content)
        # The Downloads watcher skips this gate on unqueued briefs. Explicit Sub intake still works.
        content = "DISPATCH GATE: Devin Sub\n" + content
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=brief.parent,
                                         prefix=".brief-", suffix=".tmp", delete=False) as draft:
            staging = Path(draft.name)
            try:
                draft.write(content)
                draft.close()
                os.link(staging, target)
                return target
            except FileExistsError:
                revision += 1
            finally:
                draft.close()
                staging.unlink(missing_ok=True)


def cmd_auto(args: argparse.Namespace) -> int:
    """Resolve and validate, then register with Sub before native admission and observation."""
    target = getattr(args, "brief", None) or getattr(args, "task", None)
    brief_path = resolve_brief(target)

    if not brief_path or not brief_path.is_file():
        print(f"[AUTO FAIL] Could not resolve a valid brief file for input '{target}'.")
        print("Provide an exact brief path, a keyword matching Downloads/PASTE_DEVIN_*.txt, or ensure data/agent-queue/devin.md has open items.")
        return 1

    print(f"=== Managed Devin Runner: {brief_path.name} ===")

    dry_run = getattr(args, "dry_run", False)
    if not dry_run:
        try:
            rc_reap = cmd_reap(argparse.Namespace(force=True))
            if rc_reap:
                print(f"[AUTO WARN] reason=auto-reap-failed exitCode={rc_reap}; continuing to admission checks.")
        except Exception as e:
            print(f"[AUTO WARN] reason=auto-reap-failed errorType={type(e).__name__}; continuing to admission checks.")

    # Sub durably queues capacity waits; native admission remains authoritative.
    wait_slot = max(0.0, float(getattr(args, "wait_slot", 0) or 0))

    again = getattr(args, "again", False)
    rc_pf = cmd_preflight(argparse.Namespace(brief=str(brief_path), again=again))
    if rc_pf != 0 and rc_pf != 2 and not getattr(args, "force", False):
        print("\n[AUTO ABORTED] Preflight validation failed. (Use --force to override)")
        return rc_pf

    # Advance only an explicitly requested run of a previously completed brief.
    original = brief_path.read_bytes()
    sha = hashlib.sha256(original).hexdigest()
    prior_done = check_channel_dedup(brief_path.name, sha)
    if prior_done and again and not dry_run:
        try:
            contents = original.decode("utf-8-sig", errors="replace").replace("\r\n", "\n").replace("\r", "\n")
            brief_path = publish_brief_revision(brief_path, contents)
        except OSError as exc:
            _warn("auto-revision-publication-failed", exc)
            return 1
        print(f"[AUTO REVISION] Brief was previously completed. Advanced to fresh revision: {brief_path.name}")

    # Register before singleton admission so contention retains a recoverable Sub ID.
    cmd = [
        "powershell",
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        str(DEFAULT_DISPATCH_PS1),
        "-Brief",
        str(brief_path),
        "-Model",
        active_devin_model(),
    ]
    mode = getattr(args, "mode", None)
    if mode and mode not in ("inherit", "auto"):
        cmd.extend(["-Mode", mode])
    if getattr(args, "dry_run", False):
        cmd.append("-DryRun")

    print(f"\n[AUTO DISPATCH] Launching Devin for: {brief_path.name}...")
    try:
        # Contention floor: wait_slot=0 means "no slot wait requested", not
        # "surrender on the first competing sweep" - always keep a bounded retry.
        proc, parsed, reason, att = _submit_dispatch(cmd, max(wait_slot, DISPATCH_CONTEND_WAIT_FLOOR_SEC))
    except Exception as e:
        print(f"[AUTO DISPATCH FAILED] reason=dispatcher-spawn-failed errorType={type(e).__name__}")
        return 1
    if att:
        print(f"[AUTO] Dispatch admitted after {att} contention re-submit(s).")
    if parsed is None:
        print(f"[AUTO DISPATCH FAILED] reason={reason} exitCode={proc.returncode}")
        return proc.returncode or 1

    completion_deadline = time.monotonic() + max(0, getattr(args, "timeout", 1800))
    if parsed.get("deduped"):
        print("[AUTO REUSED] Existing Sub request: " + parsed.get("subRunId", ""))
    if parsed.get("dryRun"):
        print("Dry run completed successfully.")
        return 0
    if parsed.get("queued"):
        print("[AUTO QUEUED] Sub request registered: " + parsed["subRunId"])
        print(json.dumps(parsed, ensure_ascii=False))
        if getattr(args, "no_wait", False):
            return 0
        parsed = wait_for_sub_start(parsed, brief_path, max(0, completion_deadline - time.monotonic()))
        if not parsed.get("ok") or parsed.get("queued"):
            print("[AUTO WAIT] reason=" + str(parsed.get("reason")))
            return 8
    run_dir = Path(parsed["runDir"])
    print(f"[AUTO DISPATCH SUCCESS] Assigned RunDir: {run_dir.name}")

    # 5. Monitor / Wait
    if getattr(args, "no_wait", False):
        label = "Existing run reused" if parsed.get("deduped") else "Run started in background"
        print(f"[AUTO ASYNC] {label}. Monitor via: python -B scripts/devin_runner.py monitor {run_dir.name}")
        return 0

    timeout_sec = max(0, completion_deadline - time.monotonic())
    poll_sec = getattr(args, "poll", 10)
    res = _wait_for_run(run_dir, brief_path.name, timeout_sec=timeout_sec, poll_sec=poll_sec)

    # 6. Report findings
    print("\n=== Auto Execution Summary ===")
    print(f"Status: {res.get('status')}")
    if res.get("reason"):
        print(f"Reason: {res['reason']}")
    print(f"Elapsed: {res.get('elapsed_min')}m")
    if res.get("channel"):
        print(f"Channel: {res.get('channel')}")

    # Inspect evidence directory if mentioned
    evidence_match = re.search(r"evidence:\s*([^\s|]+)", res.get("channel", ""))
    if evidence_match:
        ev_dir = REPO_ROOT / evidence_match.group(1).replace("\\", "/")
        if ev_dir.is_dir():
            rep = ev_dir / "REPORT.md"
            if rep.is_file():
                print(f"\n[Evidence: {rep}]")
                lines = rep.read_text(encoding="utf-8-sig", errors="ignore").splitlines()
                for l in lines[:10]:
                    print(f"  {l}")

    # Reports and child exits are observations; acceptance needs independent verification.
    return 1


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Managed Devin Runner & Dispatch Manager")
    subparsers = parser.add_subparsers(dest="action", required=True)

    # status
    p_status = subparsers.add_parser("status", help="Compact status of active Devin fleet and capacity")
    p_status.add_argument("--json", action="store_true", help="Output machine-readable JSON")

    # preflight
    p_preflight = subparsers.add_parser("preflight", help="Validate brief SWE-2 fit, scope, and conflict")
    p_preflight.add_argument("brief", help="Path to PASTE_DEVIN_*.txt brief")
    p_preflight.add_argument("--again", action="store_true", help="Allow preflight even if already marked DONE")

    # dispatch
    p_dispatch = subparsers.add_parser("dispatch", help="Preflight and dispatch brief to Devin")
    p_dispatch.add_argument("brief", help="Path to PASTE_DEVIN_*.txt brief")
    p_dispatch.add_argument("--force", action="store_true", help="Bypass preflight failures")
    p_dispatch.add_argument("--dry-run", action="store_true", help="Perform admission dry-run without spawning")
    p_dispatch.add_argument("--mode", help="Explicit Devin permission mode (default: inherit CLI settings)")
    p_dispatch.add_argument("--again", action="store_true", help="Allow dispatch even if already marked DONE")
    p_dispatch.add_argument("--wait-busy", type=float, default=15.0,
                            help="Seconds to retry contention-class rejections (dispatch_in_progress/singleton busy) with backoff; 0 = fail fast")
    p_dispatch.add_argument("--wait", type=int, default=0, metavar="SECONDS",
                            help="Print this Sub run's terminal result, or latest state at the deadline")

    p_result = subparsers.add_parser("result", help="Read exact Sub run result(s)")
    p_result.add_argument("run_id", nargs="+",
                          help="Sub run ID(s) returned by dispatch or delegate_to_devin")
    p_result.add_argument("--wait", type=int, default=0, metavar="SECONDS",
                          help="Wait for a terminal result; 0 reads a single snapshot")

    # monitor
    p_monitor = subparsers.add_parser("monitor", help="Check run progress, verdict, and channel line")
    p_monitor.add_argument("target", nargs="?", default="", help="Run folder or brief name")
    p_monitor.add_argument("--last", type=int, default=0, metavar="N",
                           help="Batch mode: one-line status table for the N most recent runs")

    # reap
    p_reap = subparsers.add_parser("reap", help="Archive dead lock files whose processes no longer exist")
    p_reap.add_argument("--force", action="store_true", help="Legacy flag; run reservations are dispatcher-owned")
    p_reap.add_argument("--dead-held", action="store_true",
                        help="Also archive 'held' receipt locks whose session is provably dead "
                             "(dead run+helper pids, no exclusive holder, age>60m); archives, never deletes")

    # queue
    subparsers.add_parser("queue", help="List open queue items and pending briefs")

    # auto (Antigravity autonomous end-to-end execution)
    p_auto = subparsers.add_parser("auto", help="Autonomous end-to-end execution of a Devin brief or queue task")
    p_auto.add_argument("brief", nargs="?", default="", help="Path or keyword matching PASTE_DEVIN_*.txt")
    p_auto.add_argument("--task", default="", help="Task keyword or 'next' to take from devin.md queue")
    p_auto.add_argument("--no-wait", action="store_true", help="Do not wait for completion; return immediately after dispatch")
    p_auto.add_argument("--timeout", type=int, default=1800, help="Maximum wait time in seconds (default: 1800)")
    p_auto.add_argument("--poll", type=int, default=10, help="Poll interval in seconds (default: 10)")
    p_auto.add_argument("--force", action="store_true", help="Bypass non-blocking preflight warnings")
    p_auto.add_argument("--again", action="store_true", help="Allow running brief even if already marked DONE in channel")
    p_auto.add_argument("--dry-run", action="store_true", help="Perform admission dry-run without spawning")
    p_auto.add_argument("--wait-slot", type=float, default=0.0,
                        help="Seconds to wait (exponential backoff+jitter) for a free slot/RAM and the dispatch singleton before giving up (0 = fail fast, legacy)")

    args = parser.parse_args(argv)
    if getattr(args, "wait", 0) < 0:
        parser.error("--wait must be non-negative")

    actions = {
        "status": cmd_status,
        "preflight": cmd_preflight,
        "dispatch": cmd_dispatch,
        "result": cmd_result,
        "monitor": cmd_monitor,
        "reap": cmd_reap,
        "queue": cmd_queue,
        "auto": cmd_auto,
    }

    return actions[args.action](args)


if __name__ == "__main__":
    sys.exit(main())
