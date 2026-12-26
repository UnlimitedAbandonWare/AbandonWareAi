#!/usr/bin/env python3
"""scripts/dot_bat_run.py — Unified fail-safe .bat runner & auto-detector for dot & GrokBot.

Solves the vibe coding .bat issues:
1. Prevents hanging on 'pause' (forces AWX_RAG_NO_PAUSE=1, AWX_NONINTERACTIVE=1).
2. Prevents Korean Windows cp949 UnicodeDecodeError/UnicodeEncodeError on UTF-8 test symbols (✔ etc.).
3. Eliminates PowerShell vs cmd chaining errors (like ';' in cmd).
4. Provides auto-detection (--auto): maps modified files from git status to the required BAT sequence.
5. Logs runs to var/bat-runs/ via bat_run_ledger.py.
6. Enforces timeout guards so long-running or stalled scripts do not hang agent turns.
7. Headless by default: spawns .bat/.cmd via cmd.exe /d /c with CREATE_NO_WINDOW and
   STARTUPINFO(SW_HIDE) plus AWX_HEADLESS=1 so no console window pops during agent
   runs (--show-window restores a visible console for interactive debug).
8. Captures UTF-8 stdout/stderr to var/bat-runs/logs/<runId>.log and appends a
   structured NDJSON trace (traceId, runId, bat, exitCode, durationMs, logPath,
   errorSummary, reused, alertWindowSpawned) to var/bat-runs/traces.jsonl.
9. --dedupe-sec N reuses a recent fresh result for idempotent read-only bats
   (Status/Verify/Read-Debug) without redundant spawns.
10. On exitCode != 0 or an approval/HOLD prompt in output, records an
    auto-approval/error verdict and opens a non-blocking alert signal window
    (--no-alert or AWX_SUPPRESS_UI_ALERTS=1 suppresses the UI; never blocks).

Usage:
    python -B scripts/dot_bat_run.py <bat-file-or-alias> [args...]
    python -B scripts/dot_bat_run.py --auto [--dry-run]
    python -B scripts/dot_bat_run.py --java-tests main/java/com/example/lms/Foo.java [--dry-run] [--json]
    python -B scripts/dot_bat_run.py --list
    python -B scripts/dot_bat_run.py <bat> --json
    python -B scripts/dot_bat_run.py status --dedupe-sec 60 --json
    python -B scripts/dot_bat_run.py verify --no-alert

Aliases:
    restart       -> Start-RAG.bat
    verify        -> Verify-RAG.bat
    chat-verify   -> Verify-Chat-Fast.bat
    meta-restart  -> Close-Meta-Display.bat -> Start-Meta-Display.bat -> Verify-Meta-Display.bat
    g2-restart    -> Close-G2-Display.bat -> Start-G2-Display.bat -> Verify-G2-Display.bat
    stop          -> Close-RAG.bat
    status        -> Status-RAG.bat
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import subprocess
import sys
import time
import uuid
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

if __package__:
    from . import bat_run_ledger
else:
    import bat_run_ledger

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, OSError):
    pass

SCHEMA = "awx.dot_bat_run.v1"
TRACE_SCHEMA = "awx.dot_bat_run.trace.v1"
SCRIPTS_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SCRIPTS_DIR.parent
LEDGER_PY = SCRIPTS_DIR / "bat_run_ledger.py"

# Run artifacts live under var/bat-runs/ (AWX_BATRUN_DIR overrides, same as bat_run_ledger.py)
VAR_RUNS_DIR = Path(os.environ.get("AWX_BATRUN_DIR") or (PROJECT_ROOT / "var" / "bat-runs"))
LOGS_DIR = VAR_RUNS_DIR / "logs"
TRACES_PATH = VAR_RUNS_DIR / "traces.jsonl"

IS_WINDOWS = os.name == "nt"
SW_HIDE = 0

# Read-only bats eligible for --dedupe-sec result reuse (status/verify/read probes only;
# start/close/restart bats always spawn).
READONLY_BATS = {
    "status-rag.bat",
    "verify-rag.bat",
    "verify-chat-fast.bat",
    "verify-meta-display.bat",
    "verify-g2-display.bat",
    "read-rag-debug.bat",
}

# Approval / HOLD prompt signatures in bat output -> auto-approval verdict + alert.
HOLD_RE = re.compile(
    r"(?i)(\bHOLD\b|AWAITING[_ -]?APPROVAL|APPROVAL REQUIRED|\bAPPROVE\b|"
    r"\[Y/N\]|\(Y/N\)|PRESS ANY KEY|\bPAUSE\b|ARE YOU SURE)"
)

# Known recipe aliases
RECIPES: Dict[str, List[str]] = {
    "restart": ["Start-RAG.bat"],
    "force-restart": ["ForceRestart-RAG.bat"],
    "verify": ["Verify-RAG.bat"],
    "chat-verify": ["Verify-Chat-Fast.bat"],
    "stop": ["Close-RAG.bat"],
    "status": ["Status-RAG.bat"],
    "read-debug": ["Read-RAG-Debug.bat"],
    "meta-restart": ["Close-Meta-Display.bat", "Start-Meta-Display.bat", "Verify-Meta-Display.bat"],
    "meta-close": ["Close-Meta-Display.bat"],
    "meta-start": ["Start-Meta-Display.bat"],
    "meta-verify": ["Verify-Meta-Display.bat"],
    "g2-restart": ["Close-G2-Display.bat", "Start-G2-Display.bat", "Verify-G2-Display.bat"],
    "g2-close": ["Close-G2-Display.bat"],
    "g2-start": ["Start-G2-Display.bat"],
    "g2-verify": ["Verify-G2-Display.bat"],
    "agency-check": ["Vibe-Max-Agency.bat -Check"],
    "port-status": ["Agent-Port.bat status"],
}

DEFAULT_TIMEOUTS = {
    "Start-RAG.bat": 240,
    "ForceRestart-RAG.bat": 240,
    "Start-Meta-Display.bat": 240,
    "Start-G2-Display.bat": 180,
    "Verify-RAG.bat": 180,
    "Verify-Meta-Display.bat": 120,
    "Verify-G2-Display.bat": 120,
    "Verify-Chat-Fast.bat": 60,
    "Close-RAG.bat": 45,
    "Close-Meta-Display.bat": 45,
    "Close-G2-Display.bat": 45,
}


def build_safe_env(extra_env: Optional[Dict[str, str]] = None, headless: bool = True) -> Dict[str, str]:
    """Build an execution environment that suppresses interactive pauses and forces UTF-8."""
    env = os.environ.copy()
    # Anti-pause flags for demo-1 bat files
    env["AWX_RAG_NO_PAUSE"] = "1"
    env["AWX_NONINTERACTIVE"] = "1"
    env["NONINTERACTIVE"] = "1"
    env["CI"] = "1"
    # Headless marker for child bats/tools ("0" under --show-window so debug stays visible)
    env["AWX_HEADLESS"] = "1" if headless else "0"
    # Agent identity marker
    caller = env.get("AWX_CALLER") or ("dot" if not env.get("CODEX") and not env.get("DEVIN") else "")
    if caller:
        env["AWX_CALLER"] = caller
    env["CODEX"] = env.get("CODEX", "1")
    # Encoding guards (crucial for Korean Windows cp949)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["LANG"] = "C.UTF-8"
    if extra_env:
        env.update(extra_env)
    return env


def headless_popen_kwargs(headless: bool) -> Dict[str, Any]:
    """Popen kwargs that keep the child console hidden on Windows.

    CREATE_NO_WINDOW prevents allocating a new console window; STARTUPINFO with
    STARTF_USESHOWWINDOW + SW_HIDE hides any window the child would inherit.
    --show-window passes headless=False so explicit interactive debug stays visible.
    """
    if not (IS_WINDOWS and headless):
        return {}
    si = subprocess.STARTUPINFO()
    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    si.wShowWindow = SW_HIDE
    return {"startupinfo": si, "creationflags": subprocess.CREATE_NO_WINDOW}


def ui_alerts_suppressed() -> bool:
    return os.environ.get("AWX_SUPPRESS_UI_ALERTS", "").strip().lower() in ("1", "true", "yes", "on")


def _rel(p: Optional[Path]) -> Optional[str]:
    if p is None:
        return None
    try:
        return str(p.relative_to(PROJECT_ROOT))
    except ValueError:
        return str(p)


def _new_run_id() -> str:
    return "%s-%s" % (datetime.now().strftime("%Y%m%d-%H%M%S"), uuid.uuid4().hex[:8])


def write_run_log(
    run_id: str,
    trace_id: str,
    bat: str,
    cmd_line: List[str],
    stdout: str,
    stderr: str,
    exit_code: int,
    duration_ms: int,
    verdict: str,
) -> Optional[Path]:
    """Write the UTF-8 per-run log to var/bat-runs/logs/<runId>.log. Never raises."""
    try:
        LOGS_DIR.mkdir(parents=True, exist_ok=True)
        path = LOGS_DIR / f"{run_id}.log"
        body = [
            "# dot_bat_run per-run log",
            f"runId={run_id}",
            f"traceId={trace_id}",
            f"bat={bat}",
            f"cmd={' '.join(cmd_line)}",
            f"cwd={PROJECT_ROOT}",
            f"ts={datetime.now().isoformat(timespec='seconds')}",
            "",
            "=== STDOUT ===",
            stdout or "",
            "",
            "=== STDERR ===",
            stderr or "",
            "",
            f"=== END exitCode={exit_code} durationMs={duration_ms} verdict={verdict} ===",
            "",
        ]
        path.write_text("\n".join(body), encoding="utf-8", errors="replace")
        return path
    except OSError:
        return None


def append_trace(entry: Dict[str, Any]) -> None:
    """Append one NDJSON trace record to var/bat-runs/traces.jsonl. Never raises."""
    try:
        TRACES_PATH.parent.mkdir(parents=True, exist_ok=True)
        rec = {"schemaVersion": TRACE_SCHEMA}
        rec.update(entry)
        with open(TRACES_PATH, "a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except OSError:
        pass


def _iter_recent_traces(limit: int = 400) -> List[Dict[str, Any]]:
    try:
        with open(TRACES_PATH, "r", encoding="utf-8", errors="replace") as f:
            lines = f.readlines()[-limit:]
    except OSError:
        return []
    out = []
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
            if isinstance(row, dict):
                out.append(row)
        except ValueError:
            continue
    return out


def find_dedupe_hit(bat_name: str, args_str: str, dedupe_sec: float, now_ms: Optional[int] = None) -> Optional[Dict[str, Any]]:
    """Return the newest trace for the same read-only bat+args within dedupe_sec, else None.

    Reuse-event records carry the original tsEpochMs, so a reuse never refreshes the
    freshness window and cannot spawn chains.
    """
    if dedupe_sec <= 0 or bat_name.lower() not in READONLY_BATS:
        return None
    now_ms = now_ms if now_ms is not None else int(time.time() * 1000)
    best: Optional[Dict[str, Any]] = None
    for row in _iter_recent_traces():
        if (row.get("bat") or "").lower() != bat_name.lower():
            continue
        if (row.get("args") or "") != args_str:
            continue
        if type(row.get("exitCode")) is not int:
            continue
        ts_ms = row.get("tsEpochMs")
        if type(ts_ms) is not int or (now_ms - ts_ms) > dedupe_sec * 1000 or ts_ms > now_ms:
            continue
        if best is None or ts_ms > best.get("tsEpochMs", 0):
            best = row
    return best


def detect_hold(stdout: str, stderr: str) -> Optional[str]:
    """Return the first approval/HOLD-like output line, else None."""
    for line in (stderr or "").splitlines() + (stdout or "").splitlines():
        if HOLD_RE.search(line):
            return line.strip()[:200]
    return None


def error_summary(exit_code: int, error: Optional[str], hold_line: Optional[str], stderr: str, stdout: str) -> str:
    if hold_line:
        return f"approval/HOLD detected: {hold_line}"
    if error:
        return error[:300]
    if exit_code != 0:
        tail = (stderr or "").strip() or (stdout or "").strip()
        if tail:
            return tail.splitlines()[-1].strip()[:300]
        return f"exit={exit_code}"
    return ""


def verdict_for(exit_code: int, hold_line: Optional[str]) -> str:
    if exit_code != 0:
        return "ERROR"
    if hold_line:
        return "AUTO_APPROVED"
    return "OK"


def _sanitize_alert_text(text: str, limit: int = 180) -> str:
    safe = re.sub(r"[^A-Za-z0-9 ._\-\[\]:/=()]", " ", text)
    return re.sub(r"\s+", " ", safe).strip()[:limit]


def spawn_alert_window(title: str, message: str) -> bool:
    """Open a non-blocking alert signal window (Windows only). Never raises, never waits."""
    if not IS_WINDOWS:
        return False
    try:
        msg = _sanitize_alert_text(message)
        subprocess.Popen(
            ["cmd.exe", "/c", "start", _sanitize_alert_text(title, 60),
             "cmd.exe", "/c", f"echo {msg} & echo. & timeout /t 20 >nul"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
            close_fds=True,
        )
        return True
    except Exception:
        return False


def maybe_alert(res: Dict[str, Any], alerts: bool) -> None:
    """Spawn the non-blocking alert signal window for failures/HOLDs; record the attempt."""
    needs = res.get("exitCode") != 0 or res.get("holdDetected")
    if not needs:
        res["alertWindowSpawned"] = False
        return
    if not alerts or ui_alerts_suppressed():
        res["alertWindowSpawned"] = False
        return
    msg = f"[AWX] {res.get('bat')} exit={res.get('exitCode')} {res.get('errorSummary') or res.get('verdict')}"
    res["alertWindowSpawned"] = spawn_alert_window("AWX-BAT-ALERT", msg)


def _trace_record(res: Dict[str, Any], args_str: str, ts_ms: int) -> Dict[str, Any]:
    return {
        "ts": datetime.now().isoformat(timespec="seconds"),
        "tsEpochMs": ts_ms,
        "traceId": res["traceId"],
        "runId": res["runId"],
        "bat": res["bat"],
        "args": args_str,
        "cmd": res.get("cmd") or "",
        "exitCode": res["exitCode"],
        "status": res["status"],
        "verdict": res["verdict"],
        "durationMs": res["durationMs"],
        "logPath": res["logPath"],
        "errorSummary": res["errorSummary"],
        "failureClass": res.get("failureClass"),
        "dedupeReason": res.get("dedupeReason"),
        "reused": res["reused"],
        "alertWindowSpawned": res["alertWindowSpawned"],
        "holdDetected": res["holdDetected"],
        "stdoutTail": res.get("stdoutTail") or "",
        "stderrTail": res.get("stderrTail") or "",
    }


def _base_result(bat_name: str) -> Dict[str, Any]:
    return {
        "bat": bat_name,
        "status": "ERROR",
        "exitCode": -1,
        "durationMs": 0,
        "cmd": "",
        "stdoutTail": "",
        "stderrTail": "",
        "error": None,
        "runId": _new_run_id(),
        "traceId": uuid.uuid4().hex,
        "logPath": None,
        "errorSummary": "",
        "failureClass": None,
        "reused": False,
        "alertWindowSpawned": False,
        "holdDetected": False,
        "verdict": "ERROR",
    }


def _reuse_result(src: Dict[str, Any], alerts: bool) -> Dict[str, Any]:
    """Build a result reusing a fresh prior trace (no spawn)."""
    res = _base_result(str(src.get("bat") or "?"))
    res.update({
        "status": src.get("status") or "PASS",
        "exitCode": src.get("exitCode"),
        "durationMs": 0,
        "cmd": src.get("cmd") or "",
        "stdoutTail": src.get("stdoutTail") or "",
        "stderrTail": src.get("stderrTail") or "",
        "error": src.get("errorSummary") or None,
        "runId": src.get("runId") or res["runId"],
        "logPath": src.get("logPath"),
        "errorSummary": src.get("errorSummary") or "",
        "failureClass": src.get("failureClass"),
        "reused": True,
        "alertWindowSpawned": False,
        "holdDetected": bool(src.get("holdDetected")),
        "verdict": src.get("verdict") or "OK",
        "reusedFromTraceId": src.get("traceId"),
    })
    return res


def _bat_dedupe_identity(bat_path, args, cwd):
    path = (cwd / Path(bat_path)).resolve()
    args = [args] if isinstance(args, str) and args else list(args)
    encoded = json.dumps([os.path.normcase(str(cwd)), os.path.normcase(str(path)), args], ensure_ascii=True)
    return path, args, hashlib.sha256(encoded.encode("ascii")).hexdigest()


def _ledger_timestamp(row):
    try:
        return datetime.fromisoformat(row["ts_kst"]).timestamp()
    except (KeyError, ValueError, TypeError, OSError, OverflowError):
        return None


def _matches_bat_begin(row, path, cwd, fingerprint, legacy_args):
    if row.get("dedupeKey"):
        return row["dedupeKey"] == fingerprint
    if legacy_args is None or os.path.normcase(str(path.parent)) != os.path.normcase(str(cwd)):
        return False
    recorded_cwd = row.get("cwd")
    recorded_args = row.get("args", "")
    return (
        isinstance(recorded_cwd, str) and os.path.isabs(recorded_cwd)
        and os.path.normcase(os.path.normpath(recorded_cwd)) == os.path.normcase(str(cwd))
        and isinstance(recorded_args, str) and recorded_args.strip() == legacy_args
    )


def check_recent_duplicate(bat_path, args, window_sec, *, cwd=None, now=None):
    """Return 'active', 'recent-success', or None from matching BAT receipts.

    Hook receipts omit end arguments. Pair them with the matching begin and
    bound begin-only evidence by age. Runner receipts preserve argv identity.
    """
    if window_sec <= 0 or not math.isfinite(window_sec):
        return None
    try:
        cwd = Path(cwd or PROJECT_ROOT).resolve()
        path, args, fingerprint = _bat_dedupe_identity(bat_path, args, cwd)
        joined = " ".join(args)
        legacy_args = None
        # The hook strips quoting and argument boundaries. Only match its
        # receipts when the identity is unambiguous and was not redacted.
        if (len(args) <= 1 and (not args or re.fullmatch(r"[\w./:=\\-]+", args[0]))
                and len(joined) < 999 and bat_run_ledger.mask_args(joined) == joined):
            legacy_args = joined
        days = max(3, min(3660, math.ceil(window_sec / 86400) + 2))
        rows = bat_run_ledger.iter_records(days=days, strict=True)
    except (OSError, ValueError, TypeError):
        return None

    current = (now or datetime.now(bat_run_ledger.KST)).timestamp()
    by_run = {}
    for row in rows:
        name, key = row.get("bat"), row.get("runKey")
        started = row.get("invocationStartedAtMs")
        if (isinstance(name, str) and name.lower() == path.name.lower() and isinstance(key, str) and key
                and (started is None or type(started) is int)):
            by_run.setdefault((key, started), []).append(row)

    latest = (float("-inf"), False)
    for run in by_run.values():
        begins = [r for r in run if r.get("phase") == "begin"]
        if len(begins) != 1 or not _matches_bat_begin(begins[0], path, cwd, fingerprint, legacy_args):
            continue
        ends = [r for r in run if r.get("phase") == "end"]
        if not ends:
            start = _ledger_timestamp(begins[0])
            max_age = begins[0].get("activeWindowSec", 0) if begins[0].get("dedupeKey") else 0
            if not isinstance(max_age, (float, int)) or not math.isfinite(max_age):
                max_age = 0
            if start is not None and 0 <= current - start <= max(window_sec, max_age):
                return "active"
            continue
        for end in ends:
            finished = _ledger_timestamp(end)
            if finished is not None and latest[0] <= finished <= current:
                status = end.get("status")
                succeeded = (type(end.get("exit")) is int and end["exit"] == 0
                             and status not in ("dry-run", "hold", "failed", "error"))
                latest = finished, succeeded if finished != latest[0] else latest[1] and succeeded
    if latest[1] and current - latest[0] <= window_sec:
        return "recent-success"
    return None


@contextmanager
def _lock_bat_ledger():
    folder = Path(bat_run_ledger.LEDGER_DIR)
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / "dot-runner-dedupe.lock").open("a+b") as handle:
        handle.seek(0)
        if IS_WINDOWS:
            import msvcrt
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX)
        yield


def _claim_bat_run(path, args, window_sec, timeout_sec, result):
    if window_sec <= 0 or not math.isfinite(window_sec):
        return None, None
    try:
        with _lock_bat_ledger():
            hit = check_recent_duplicate(path, args, window_sec)
            if hit:
                return hit, None
            cwd = PROJECT_ROOT.resolve()
            _, _, fingerprint = _bat_dedupe_identity(path, args, cwd)
            receipt = {
                "bat": path.name,
                "cwd": str(cwd),
                "runKey": result["traceId"],
                "dedupeKey": fingerprint,
                "activeWindowSec": max(0, timeout_sec),
            }
            _append_bat_dedupe_receipt(receipt, "begin")
            return None, receipt
    except (OSError, ValueError, TypeError):
        return None, None


def _append_bat_dedupe_receipt(receipt, phase, **fields):
    stamp = datetime.now(bat_run_ledger.KST).isoformat(timespec="milliseconds")
    bat_run_ledger.append_record({**receipt, "phase": phase, "ts_kst": stamp, **fields})


def execute_single_bat(
    bat_cmd: str,
    extra_args: Optional[List[str]] = None,
    timeout: Optional[int] = None,
    *,
    headless: bool = True,
    dedupe_sec: float = 0.0,
    alerts: bool = True,
    dedupe_window_sec: float = 0.0,
) -> Dict[str, Any]:
    """Execute a single bat file safely via cmd.exe /d /c with timeout and UTF-8 handling.

    Headless spawn (CREATE_NO_WINDOW + SW_HIDE) keeps consoles hidden unless
    headless=False (--show-window). stdout/stderr go to var/bat-runs/logs/<runId>.log
    and a structured trace is appended to var/bat-runs/traces.jsonl.
    """
    tokens = bat_cmd.split()
    bat_name = tokens[0]
    inline_args = tokens[1:]
    combined_args = inline_args + (extra_args or [])
    args_str = " ".join(combined_args)

    bat_file = resolve_bat_path(bat_name)
    if not bat_file:
        res = _base_result(bat_name)
        res.update({
            "status": "NOT_FOUND",
            "error": f"BAT file not found in {PROJECT_ROOT}: {bat_name}",
            "failureClass": "not-found",
            "verdict": "ERROR",
        })
        res["errorSummary"] = res["error"]
        maybe_alert(res, alerts)
        append_trace(_trace_record(res, args_str, int(time.time() * 1000)))
        return res

    cmd_line = ["cmd.exe", "/d", "/c", str(bat_file)] + combined_args
    eff_timeout = timeout or DEFAULT_TIMEOUTS.get(bat_file.name, 120)

    # Dedupe: reuse a recent fresh result for read-only bats instead of respawning.
    src = find_dedupe_hit(bat_file.name, args_str, dedupe_sec)
    if src is not None:
        res = _reuse_result(src, alerts)
        rec = _trace_record(res, args_str, src["tsEpochMs"])
        rec["reusedFromTraceId"] = src.get("traceId")
        rec["reusedAt"] = datetime.now().isoformat(timespec="seconds")
        append_trace(rec)
        return res

    res = _base_result(bat_file.name)
    hit, receipt = _claim_bat_run(bat_file, combined_args, dedupe_window_sec, eff_timeout, res)
    if hit:
        res.update(status="SKIPPED_DUPLICATE", exitCode=0, verdict="OK", dedupeReason=hit)
        append_trace(_trace_record(res, args_str, int(time.time() * 1000)))
        return res
    res["cmd"] = " ".join(cmd_line)
    env = build_safe_env(headless=headless)
    t0 = time.time()
    ts_ms = int(t0 * 1000)
    proc_out = ""
    proc_err = ""
    try:
        proc = subprocess.run(
            cmd_line,
            cwd=str(PROJECT_ROOT),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=eff_timeout,
            **headless_popen_kwargs(headless),
        )
        duration_ms = int((time.time() - t0) * 1000)
        proc_out = proc.stdout or ""
        proc_err = proc.stderr or ""
        stdout_lines = proc_out.splitlines()
        stderr_lines = proc_err.splitlines()

        hold_line = detect_hold(proc_out, proc_err)
        res.update({
            "status": "PASS" if proc.returncode == 0 else "FAIL",
            "exitCode": proc.returncode,
            "durationMs": duration_ms,
            "stdoutTail": "\n".join(stdout_lines[-15:]) if stdout_lines else "",
            "stderrTail": "\n".join(stderr_lines[-10:]) if stderr_lines else "",
            "error": None if proc.returncode == 0 else f"Process exited with {proc.returncode}",
            "holdDetected": bool(hold_line),
            "verdict": verdict_for(proc.returncode, hold_line),
            "failureClass": "hold" if hold_line else "nonzero-exit" if proc.returncode else None,
        })
        res["errorSummary"] = error_summary(proc.returncode, res["error"], hold_line, proc_err, proc_out)
    except subprocess.TimeoutExpired as exc:
        duration_ms = int((time.time() - t0) * 1000)
        proc_out = exc.stdout if isinstance(exc.stdout, str) else ""
        proc_err = exc.stderr if isinstance(exc.stderr, str) else ""
        hold_line = detect_hold(proc_out, proc_err)
        res.update({
            "status": "TIMEOUT",
            "failureClass": "timeout",
            "exitCode": 124,
            "durationMs": duration_ms,
            "stdoutTail": "\n".join(proc_out.splitlines()[-15:]) if proc_out else "",
            "stderrTail": "\n".join(proc_err.splitlines()[-10:]) if proc_err else "",
            "error": f"Command timed out after {eff_timeout}s",
            "holdDetected": bool(hold_line),
            "verdict": "ERROR",
        })
        res["errorSummary"] = error_summary(124, res["error"], hold_line, proc_err, proc_out)
    except Exception as exc:
        duration_ms = int((time.time() - t0) * 1000)
        res.update({
            "status": "ERROR",
            "failureClass": "spawn-error",
            "exitCode": -1,
            "durationMs": duration_ms,
            "error": str(exc),
            "verdict": "ERROR",
        })
        res["errorSummary"] = error_summary(-1, res["error"], None, "", "")
    finally:
        if receipt:
            status = "hold" if res["holdDetected"] else res["status"].lower()
            try:
                with _lock_bat_ledger():
                    _append_bat_dedupe_receipt(receipt, "end", exit=res["exitCode"], status=status)
            except (OSError, ValueError, TypeError):
                pass

    log_path = write_run_log(
        res["runId"], res["traceId"], res["bat"], cmd_line,
        proc_out, proc_err,
        res["exitCode"], res["durationMs"], res["verdict"],
    )
    res["logPath"] = _rel(log_path)
    maybe_alert(res, alerts)
    append_trace(_trace_record(res, args_str, ts_ms))
    return res


def run_sequence(
    bat_items: List[str],
    extra_args: Optional[List[str]] = None,
    timeout: Optional[int] = None,
    stop_on_fail: bool = True,
    *,
    headless: bool = True,
    dedupe_sec: float = 0.0,
    alerts: bool = True,
    dedupe_window_sec: float = 0.0,
) -> Dict[str, Any]:
    """Execute a list of bat commands sequentially."""
    results = []
    all_ok = True
    total_t0 = time.time()

    for item in bat_items:
        res = execute_single_bat(
            item, extra_args=extra_args, timeout=timeout,
            headless=headless, dedupe_sec=dedupe_sec, alerts=alerts,
            dedupe_window_sec=dedupe_window_sec,
        )
        results.append(res)
        if res.get("dedupeReason") == "active":
            break
        if res["exitCode"] != 0:
            all_ok = False
            if stop_on_fail:
                break

    total_duration_ms = int((time.time() - total_t0) * 1000)
    return {
        "schemaVersion": SCHEMA,
        "overallStatus": "PASS" if all_ok else "FAIL",
        "totalDurationMs": total_duration_ms,
        "count": len(results),
        "tracesPath": _rel(TRACES_PATH),
        "results": results,
    }


def _java_test_plan(paths: List[str]) -> dict:
    if __package__:
        from . import java_scoped_test_picker as picker
    else:
        import java_scoped_test_picker as picker

    # A fresh build directory keeps old JUnit reports out of this invocation.
    out = PROJECT_ROOT / "var" / "bat-runs" / "java"
    if out.resolve() != out or re.search(r'[&|<>^%!"\r\n]', str(out)):
        raise ValueError("unsafe build path")
    plan = picker.build_plan(PROJECT_ROOT, paths, task_id=uuid.uuid4().hex, build_root_dir=str(out))
    if any(i["kind"] != "java" or i["status"] != "in-scope" for i in plan["inputs"]):
        raise ValueError("expected active Java source paths")
    covered = {path for row in plan["selectedTests"] for path in row["inputs"]}
    plan["unmatched"] = [i["path"] for i in plan["inputs"] if i["path"] not in covered]
    host = plan["buildHostId"]
    if not picker.HOST_ID_RE.fullmatch(host) or host in (".", ".."):
        raise ValueError("invalid build host")
    cache = str(out / host / "project-cache")
    for cmd in plan["commands"]:
        task, selectors = cmd["task"], cmd["selectors"]
        if task not in picker.TASK_ORDER or not selectors or not all(
            re.fullmatch(r"[A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)*", s) for s in selectors
        ):
            raise ValueError("unsafe Java test selection")
        # Never pass a display command, wildcard or user-supplied flags to cmd.exe.
        expected = picker.command_for_task(task, selectors, host, cache, str(out))
        if cmd["argv"] != expected["argv"]:
            raise ValueError("unexpected Gradle arguments")
        cmd["argv"] = ["--max-workers=1" if a == "--max-workers=2" else a for a in cmd["argv"]]
        cmd["argv"][1:1] = ["--no-build-cache", "-Porg.gradle.java.installations.auto-download=false"]
        cmd["commandLine"] = picker.quote_command(cmd["argv"])
    selected = {(row["task"], row["fqcn"]) for row in plan["selectedTests"]}
    scheduled = {(cmd["task"], name) for cmd in plan["commands"] for name in cmd["selectors"]}
    if selected != scheduled:
        raise ValueError("incomplete Java test plan")
    return plan


def _java_test_count(build_dir: Path, cmd: dict) -> int:
    import xml.etree.ElementTree as ET

    # Gradle can exit zero for a skipped or NO-SOURCE task.
    folder = build_dir / "test-results" / cmd["task"].lstrip(":")
    matched = set()
    count = 0
    try:
        for xml in folder.glob("TEST-*.xml"):
            suite = ET.parse(xml).getroot()
            if (suite.get("failures", "0") != "0" or suite.get("errors", "0") != "0"
                    or suite.find(".//failure") is not None or suite.find(".//error") is not None):
                return 0
            for case in suite.iter("testcase"):
                name = case.get("classname", "").split("$")[0]
                if name in cmd["selectors"] and case.find("skipped") is None:
                    matched.add(name)
                    count += 1
    except (OSError, ET.ParseError):
        return 0
    return count if matched == set(cmd["selectors"]) else 0


def _wrapper_cached() -> bool:
    # --offline applies to Gradle after the wrapper has located its distribution.
    wrapper = PROJECT_ROOT / "gradle" / "wrapper"
    if not (wrapper / "gradle-wrapper.jar").is_file():
        return True  # This repository's BAT falls back to the installed system Gradle.
    try:
        props = (wrapper / "gradle-wrapper.properties").read_text(encoding="utf-8")
    except OSError:
        return False
    match = re.fullmatch(r"distributionUrl=(https://services\.gradle\.org/distributions/(gradle-[\w.-]+)-(bin|all)\.zip)",
                         props.strip().replace(r"\:", ":"))
    if not match:
        return False
    url, version, kind = match.groups()
    # Gradle's wrapper cache directory uses the URI digest in base 36.
    number = int(hashlib.md5(url.encode(), usedforsecurity=False).hexdigest(), 16)
    key = ""
    while number:
        number, digit = divmod(number, 36)
        key = "0123456789abcdefghijklmnopqrstuvwxyz"[digit] + key
    home = Path(os.environ.get("GRADLE_USER_HOME") or Path.home() / ".gradle")
    dist = f"{version}-{kind}"
    cached = home / "wrapper" / "dists" / dist / key
    launcher = cached / version / "lib" / ("gradle-launcher-" + version.removeprefix("gradle-") + ".jar")
    return (cached / (dist + ".zip.ok")).is_file() and launcher.is_file()


def _execute_java_commands(plan: dict, results: list, timeout: int) -> Tuple[str, int]:
    if not _wrapper_cached():
        return "WRAPPER_NOT_CACHED", 5
    for cmd in plan["commands"]:
        result = execute_single_bat("gradlew.bat", extra_args=cmd["argv"][1:],
                                    timeout=timeout, headless=True, alerts=False)
        results.append(result)
        code = result.get("exitCode")
        if (code != 0 or result.get("status") != "PASS" or result.get("verdict") != "OK"
                or result.get("reused") or result.get("holdDetected")):
            return "FAIL", code or 1
        result["testsRun"] = _java_test_count(Path(plan["buildDir"]), cmd)
        if not result["testsRun"]:
            result.update(status="UNVERIFIED", verdict="ERROR", failureClass="test-evidence")
            return "UNVERIFIED", 4
    return "PASS", 0


def _run_java_tests(args: argparse.Namespace) -> int:
    report = dict(schemaVersion=SCHEMA, dryRun=args.dry_run, results=[], commands=[])
    try:
        plan = _java_test_plan(args.java_tests)
    except (KeyError, TypeError, ValueError, OSError):
        status, code = "INVALID_PLAN", 2
    else:
        report["unmatched"] = plan["unmatched"]
        if plan["unmatched"] or not plan["commands"]:
            status, code = "NO_TESTS", 3
        elif args.dry_run:
            report["commands"] = plan["commands"]
            status, code = "DRY_RUN", 0
        else:
            report["commands"] = plan["commands"]
            status, code = _execute_java_commands(plan, report["results"], args.timeout or 300)
    report.update(overallStatus=status, exitCode=code, count=len(report["results"]))
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        for path in report.get("unmatched", []):
            print(f"[JAVA_TESTS] No selected test for {path}")
        for cmd in report["commands"]:
            print(cmd["commandLine"])
        print(f"[JAVA_TESTS] {status} (exit={code}, tasks run={report['count']})")
    return code


def main():
    parser = argparse.ArgumentParser(
        description="Unified fail-safe .bat runner & auto-detector for dot & GrokBot."
    )
    parser.add_argument(
        "target",
        nargs="?",
        default="",
        help="Bat file name, path, or recipe alias (e.g. Start-RAG.bat, restart, chat-verify, meta-restart)",
    )
    parser.add_argument(
        "extra_args",
        nargs="*",
        help="Additional arguments passed to the BAT file",
    )
    parser.add_argument(
        "--java-tests", action="append", metavar="JAVA_PATH",
        help="Run only picker-selected offline Gradle tests for a Java source path (repeatable)",
    )
    parser.add_argument(
        "--auto",
        action="store_true",
        help="Auto-detect modified files via git status and run the required BAT sequence",
    )
    parser.add_argument(
        "--list",
        action="store_true",
        help="List available recipe aliases and common BAT files",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Show what would be run without executing",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit result as JSON document",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=None,
        help="Override execution timeout in seconds",
    )
    parser.add_argument(
        "--show-window",
        action="store_true",
        help="Allow a visible console window (explicit interactive debug; default is headless CREATE_NO_WINDOW+SW_HIDE)",
    )
    parser.add_argument(
        "--dedupe-sec",
        type=float,
        default=0.0,
        help="Reuse a fresh result for read-only bats (status/verify) produced within N seconds instead of respawning",
    )
    parser.add_argument(
        "--dedupe-window-sec",
        type=float,
        default=0.0,
        help="Skip matching active or recently successful BAT runs using ledger receipts (default: disabled)",
    )
    parser.add_argument(
        "--no-alert",
        action="store_true",
        help="Suppress the non-blocking alert signal window on failure/HOLD (AWX_SUPPRESS_UI_ALERTS=1 also works)",
    )

    args = parser.parse_args()
    if args.java_tests is not None:
        if (args.auto or args.list or args.target or args.extra_args or args.show_window
                or args.dedupe_sec or args.dedupe_window_sec or (args.timeout is not None and args.timeout <= 0)):
            parser.error("--java-tests accepts only paths, --dry-run, --json, --timeout and --no-alert")
        return _run_java_tests(args)
    if args.dedupe_window_sec < 0 or not math.isfinite(args.dedupe_window_sec):
        parser.error("--dedupe-window-sec requires a finite nonnegative value")

    if args.list:
        print("=== RECIPE ALIASES ===")
        for k, v in sorted(RECIPES.items()):
            print(f"  {k:15s} -> {' -> '.join(v)}")
        print("\n=== COMMON BAT FILES IN ROOT ===")
        for b in sorted(PROJECT_ROOT.glob("*.bat")):
            print(f"  {b.name}")
        return 0

    headless = not args.show_window
    alerts = not args.no_alert

    target = args.target.strip()
    bat_sequence: List[str] = []
    plan_reason = ""

    if args.auto:
        mods = detect_modified_files()
        bat_sequence, plan_reason = plan_auto_bats(mods)
        if not bat_sequence:
            if args.json:
                print(json.dumps({
                    "schemaVersion": SCHEMA,
                    "overallStatus": "CLEAN_NO_CHANGES",
                    "planReason": plan_reason,
                    "results": [],
                }, indent=2))
            else:
                print(f"[BAT_AUTO] {plan_reason}")
            return 0
    elif not target:
        parser.print_help()
        return 2
    else:
        # Check if target is a known recipe alias
        low = target.lower()
        if low in RECIPES:
            bat_sequence = RECIPES[low]
            plan_reason = f"Recipe alias '{low}'"
        else:
            bat_sequence = [target]
            plan_reason = f"Explicit target '{target}'"

    if args.dry_run:
        plan_doc = {
            "schemaVersion": SCHEMA,
            "dryRun": True,
            "planReason": plan_reason,
            "sequence": bat_sequence,
            "extraArgs": args.extra_args,
            "headless": headless,
            "dedupeSec": args.dedupe_sec,
            "dedupeWindowSec": args.dedupe_window_sec,
            "alerts": alerts,
        }
        if args.json:
            print(json.dumps(plan_doc, indent=2))
        else:
            print(f"[DRY_RUN] Plan ({plan_reason}):")
            for i, b in enumerate(bat_sequence, 1):
                print(f"  {i}. {b} {' '.join(args.extra_args)}")
        return 0

    # Execute
    report = run_sequence(
        bat_sequence,
        extra_args=args.extra_args,
        timeout=args.timeout,
        headless=headless,
        dedupe_sec=args.dedupe_sec,
        dedupe_window_sec=args.dedupe_window_sec,
        alerts=alerts,
    )
    report["planReason"] = plan_reason

    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        # User-friendly one-line or compact summary
        status = report["overallStatus"]
        total_s = report["totalDurationMs"] / 1000.0
        print(f"[BAT_RUN] {status} in {total_s:.1f}s (Reason: {plan_reason})")
        for r in report["results"]:
            b_name = r["bat"]
            st = r["status"]
            code = r["exitCode"]
            dur_s = r["durationMs"] / 1000.0
            suffix = " [REUSED]" if r.get("reused") else ""
            if r.get("dedupeReason"):
                suffix = f" [SKIP: {r['dedupeReason']}]"
            print(f"  - {b_name}: {st} (exit={code}, {dur_s:.1f}s){suffix}")
            if code != 0 and r.get("error"):
                print(f"    Error: {r['error']}")
            if r.get("verdict") not in (None, "OK"):
                print(f"    Verdict: {r['verdict']}")
            if r.get("alertWindowSpawned"):
                print("    Alert signal window spawned (non-blocking)")
            if r.get("logPath"):
                print(f"    Log: {r['logPath']}")
            if r.get("stdoutTail"):
                print(f"    [Tail]:\n{r['stdoutTail']}")

    return 0 if report["overallStatus"] == "PASS" else (report["results"][-1]["exitCode"] or 1)


def detect_modified_files() -> List[str]:
    """Detect unstaged and staged modified files via git status --porcelain."""
    try:
        res = subprocess.run(
            ["git", "-C", str(PROJECT_ROOT), "status", "--porcelain"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
        )
        if res.returncode != 0:
            return []
        files = []
        for line in res.stdout.splitlines():
            line = line.strip()
            if len(line) >= 4:
                # status is in first 2 chars
                path_part = line[3:].strip()
                # Handle renamed paths "old -> new"
                if " -> " in path_part:
                    path_part = path_part.split(" -> ")[1].strip()
                files.append(path_part)
        return files
    except Exception:
        return []


def plan_auto_bats(modified_files: List[str]) -> Tuple[List[str], str]:
    """Determine the optimal bat sequence based on modified files."""
    if not modified_files:
        return [], "No modified files detected via git status."

    java_mods = [f for f in modified_files if f.endswith(".java") or "main/resources" in f or f == "build.gradle"]
    meta_mods = [f for f in modified_files if "static/assets/display" in f or "receiver.js" in f or "meta-display" in f]
    g2_mods = [f for f in modified_files if "static/assets/g2" in f or "even-" in f or "g2-" in f]
    chat_mods = [f for f in modified_files if "static/assets/chat" in f or "chat.js" in f or "chat-stream" in f]

    plan: List[str] = []
    reasons: List[str] = []

    if java_mods:
        plan.extend(["Start-RAG.bat", "Verify-RAG.bat"])
        reasons.append(f"Java/resource files modified ({len(java_mods)} files, e.g. {java_mods[0]})")
    elif meta_mods:
        plan.extend(["Close-Meta-Display.bat", "Start-Meta-Display.bat", "Verify-Meta-Display.bat"])
        reasons.append(f"Meta Display files modified ({len(meta_mods)} files)")
    elif g2_mods:
        plan.extend(["Start-G2-Display.bat", "Verify-G2-Display.bat"])
        reasons.append(f"G2 Display files modified ({len(g2_mods)} files)")
    elif chat_mods:
        plan.extend(["Verify-Chat-Fast.bat"])
        reasons.append(f"Chat UI / stream files modified ({len(chat_mods)} files)")
    else:
        # Default safety: if other files changed, suggest status or fast verify
        plan.append("Verify-Chat-Fast.bat")
        reasons.append(f"Generic files modified ({len(modified_files)} files), running fast offline test")

    # De-duplicate preserving order
    seen = set()
    deduped = []
    for b in plan:
        if b not in seen:
            seen.add(b)
            deduped.append(b)

    return deduped, "; ".join(reasons)


def resolve_bat_path(bat_name: str) -> Optional[Path]:
    """Resolve a .bat/.cmd file path inside project root."""
    target = bat_name.strip()
    # Handle if args were included in the recipe name
    if " " in target:
        target = target.split()[0]

    p = PROJECT_ROOT / target
    if p.is_file():
        return p
    if not target.lower().endswith((".bat", ".cmd")):
        p_bat = PROJECT_ROOT / f"{target}.bat"
        if p_bat.is_file():
            return p_bat
        p_cmd = PROJECT_ROOT / f"{target}.cmd"
        if p_cmd.is_file():
            return p_cmd
    return None


if __name__ == "__main__":
    sys.exit(main())
