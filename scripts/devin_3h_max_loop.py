#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""devin_3h_max_loop.py — 3-Hour Devin SWE-2.1 MAX Multi-Agent Saturation Loop Engine.

Architecture:
  - Core Heavy Lifter : Cognition Devin (Model: pinned `swe-2-1-max` Free promo / switchable legacy `swe-2-max`, Auto-Approve dangerous mode)
  - Review & Architect: OpenAI Codex (Model: `gpt-6.2-sol` ultra, 3.3M KRW funded, Deep Architecture & Verification)
  - Master Conductor  : Google Antigravity (Unlimited Tokens, Supreme Orchestration, Token Saturation, Non-Stop 180m)

Features:
  1. 180-Minute (3-Hour) Guaranteed Autonomous Execution:
     Never halts on a single turn; continuously drives tasks through planning, SWE-2 implementation,
     SOL 6.2 verification, server validation, and iterative sprint generation.
  2. Max-Output Saturation:
     Forces maximum token saturation for Antigravity, SWE-2 MAX high-compute tier for Devin,
     and SOL 6.2 Ultra verification passes for Codex.
  3. Headless Auto-Approval Sentinel:
     Spawns and monitors devin_console_auto_approve.ps1 to guarantee 0-second prompt delays.
  4. Continuous Task Pipelining:
     Automatically splits multi-stage goals into phased SWE-2 briefs and dispatches them
     as soon as concurrency slots become available.
  5. Real-Time Telemetry & ATIF v1.7 Tracking:
     Records heartbeats, tool calls, diff inspections, and audit logs under var/devin-3h-loop/<loop_id>/.

Usage:
  python -B scripts/devin_3h_max_loop.py start --goal "목표" [--duration-min 180] [--topic "이름"] [--files "파일1,파일2"] [--max-concurrent 3]
  python -B scripts/devin_3h_max_loop.py status [loop_id|latest]
  python -B scripts/devin_3h_max_loop.py stop [loop_id|latest|all]
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

try:
    from scripts.devin_free_model_policy import managed_model_id, managed_model_settings
except ModuleNotFoundError:  # direct script invocation
    from devin_free_model_policy import managed_model_id, managed_model_settings

try:
    import msvcrt  # Windows byte-range locks: the atomic loop-dir claim
except ImportError:  # non-Windows dev host: degrade to the pid probe only
    msvcrt = None

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, OSError):
    pass

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "scripts"
VAR_DIR = REPO_ROOT / "var" / "devin-3h-loop"
DATA_DIR = REPO_ROOT / "data" / "agent-handoff"
VAR_DIR.mkdir(parents=True, exist_ok=True)
DATA_DIR.mkdir(parents=True, exist_ok=True)

POWERSHELL = r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"
AGY_DEVIN_PY = SCRIPTS_DIR / "agy_devin.py"
DEVIN_RUNNER_PY = SCRIPTS_DIR / "devin_runner.py"
DEVIN_APPROVE_PS1 = SCRIPTS_DIR / "devin_console_auto_approve.ps1"
ATIF_TELEMETRY_PY = SCRIPTS_DIR / "devin_atif_telemetry.py"
SUPERVISOR_PY = SCRIPTS_DIR / "agy_devin_supervisor.py"
CODEX_DISPATCH_PS1 = Path(r"C:\Users\nninn\grokbot-tools\codex-dispatch\codex_dispatch.ps1")
DISPATCH_DIR = Path(os.environ.get("USERPROFILE", str(Path.home()))) / "grokbot-tools/devin-dispatch"

PINNED_DEVIN_MODEL = managed_model_id()
PINNED_CODEX_MODEL = "gpt-6.2-sol"
DEFAULT_DURATION_MIN = 60   # 1 Hour (Optimal SWE-2 Sweet Spot, 3-4 Sprints), configurable up to 180m+
DEFAULT_TICK_SEC = 30       # Poll every 30 seconds
MIN_SPRINT_GAP_SEC = 60     # Minimum delay between sprint dispatch attempts
SPAWN_GRACE_SEC = 300       # Max wait for a dispatched sprint to appear in runner status
FINISH_GRACE_SEC = 900      # Max wait for terminal evidence after a sprint was last seen active
MIN_SPRINT_REMAINING_SEC = 900  # A sprint needs ~15m; never launch one that cannot fit the budget
PENDING_RESOLVE_TICKS = 2   # Consecutive absent ticks required before a seen sprint resolves
MAX_SPRINTS = 40            # Hard ceiling on sprint dispatches per loop
MAX_CONSEC_DISPATCH_FAILURES = 12  # Stop feeding after this many failed dispatches in a row
DISPATCH_REFUSED_RC = 3     # devin_runner preflight BLOCKED (overlap/dedup): transient backpressure, not a hard failure
DISPATCH_TIMEOUT_RC = 124   # Launch wait timed out; the run may still have spawned, so it is tracked as pending
STALE_TICKS = 4             # Heartbeat older than this many ticks => loop considered stale in `status`
DEFAULT_MAX_CONCURRENT = 3  # Sprints this loop may hold in flight at once (--max-concurrent raises it)
LOOP_MAX_CONCURRENT_CAP = 20  # Upper bound; live dispatcher policy can impose a lower cap.
RESOURCE_MAX_CPU_PCT = 87   # CPU >=87% waits; the next tick retries without a provider call.
RESOURCE_MIN_FREE_RAM_GB = 4.0  # SSOT floor: available RAM <4GB => dispatch cooldown
CPU_PROBE_CACHE_SEC = 60    # Reuse a CPU reading across ticks instead of spawning CIM every 30s
MAX_CONSEC_TICK_ERRORS = 20  # Unhandled fault in ~10min of consecutive ticks => end loop, never spin
AUTO_APPROVE_PS1_NAME = DEVIN_APPROVE_PS1.name  # Sentinel script filename used for process matching
SUPERVISOR_PY_NAME = SUPERVISOR_PY.name  # Antigravity supervisor script filename for process matching
SUPERVISOR_DAEMON_INTERVAL = 15  # agy_devin_supervisor daemon poll interval (seconds)
SUPERVISOR_PROBE_INTERVAL_SEC = 600  # Re-probe the supervisor daemon at most every 10 min
ATIF_PULSE_INTERVAL_SEC = 600     # ATIF trajectory pulse snapshot cadence (seconds)
SOL_REVIEW_INTERVAL_SEC = 600     # Codex SOL 6.2 periodic review cadence (activity-gated)
SENTINEL_PROBE_CACHE_SEC = 60     # Reuse a sentinel CIM count across ticks (run_loop probes every tick)
# devin_runner run-status vocabulary for finished runs. A sprint ending in a
# bad terminal status reports FAILED; finished/exited stay optimistic DONE.
TERMINAL_OK_STATUSES = frozenset({"passed", "completed", "finished", "exited"})
TERMINAL_BAD_STATUSES = frozenset({"failed", "interrupted", "stopped", "timed_out", "cancelled"})


def now_kst() -> dt.datetime:
    tz = dt.timezone(dt.timedelta(hours=9))
    return dt.datetime.now(tz)


def pid_alive(pid: int) -> bool:
    """True when a local process with this PID exists (access-denied counts as alive)."""
    try:
        os.kill(pid, 0)
        return True
    except PermissionError:
        return True
    except OSError:
        return False


def loop_dir_owner_alive(loop_id: str) -> Optional[int]:
    """PID of a live loop already running in this loop_id's dir, else None.

    run-internal accepts an explicit --loop-id: without a guard a second loop
    could attach to a live loop's dir — interleaving HEARTBEAT/RUN.log/STATE
    writes and sharing the identical loop_tag, recreating the cross-loop
    brief-attribution collision the per-loop tag exists to kill (the p3
    'caller owns uniqueness' note meant nobody owned it). A dead or missing
    PID file is not ownership: restarting a finished loop must stay legal.
    """
    try:
        pid = int((VAR_DIR / loop_id / "LOOP.pid").read_text(
            encoding="utf-8", errors="replace").strip())
    except (OSError, ValueError):
        return None
    return pid if pid_alive(pid) else None


def loop_dir_live(loop_dir: Path) -> Tuple[bool, str]:
    """(live, reason) for a loop dir — the `stop` command's signal filter.

    A loop counts as live when its LOOP.pid owner is a running process, or —
    for loops that never wrote a pid file — when its heartbeat still says
    RUNNING/INITIALIZED and was refreshed inside the staleness window
    (STALE_TICKS * DEFAULT_TICK_SEC, same rule cmd_status uses to flag wedged
    loops). A terminal, stale, heartbeat-less or dead-pid dir is dead:

    writing STOP into it only leaves residue. STOP residue is already benign
    for restarts (run_loop consumes a pre-existing STOP once at startup),
    but `stop all` sprayed the file into every historical dir — including
    dirs that were never loops — which is what this narrows (p6 deferred
    residual). A STOP that lands between startup-consume and the first tick
    is still honored by the per-tick check, so live stops are unaffected.
    """
    try:
        pid = int((loop_dir / "LOOP.pid").read_text(
            encoding="utf-8", errors="replace").strip())
    except (OSError, ValueError):
        pid = None
    if pid is not None and pid_alive(pid):
        return True, f"pid {pid} alive"
    try:
        data = json.loads((loop_dir / "HEARTBEAT.json").read_text(
            encoding="utf-8", errors="replace"))
    except (OSError, ValueError):
        return False, "no readable heartbeat"
    status = str(data.get("status") or "")
    if status not in ("RUNNING", "INITIALIZED"):
        return False, f"status={status or 'unknown'}"
    try:
        updated = dt.datetime.fromisoformat(str(data.get("updatedAt", "")))
        age_sec = (now_kst() - updated).total_seconds()
    except (ValueError, TypeError):
        return False, f"status={status}, no heartbeat timestamp"
    if age_sec > STALE_TICKS * DEFAULT_TICK_SEC:
        return False, f"status={status}, heartbeat {int(age_sec)}s old"
    return True, f"status={status}, heartbeat {int(age_sec)}s old"


# Held for the process lifetime once claim_loop_ownership succeeds; the OS
# releases it at exit (orderly or killed), so restarts never reap residue.
_loop_lock_fd: Optional[int] = None


def claim_loop_ownership(loop_dir: Path) -> Tuple[bool, str]:
    """Atomic cross-process claim on a loop dir via an OS byte-range lock.

    loop_dir_owner_alive is check-then-act: two racing run-internal
    launches can both read 'no live owner' before either writes LOOP.pid
    (the pid file only lands inside run_loop), attaching a second writer
    to a live loop's dir with the identical loop_tag — recreating the
    cross-loop brief-attribution collision the tag exists to kill. A
    byte-range lock on LOOP.lock turns the claim atomic: LK_NBLCK either
    claims or fails immediately, and a killed owner auto-releases, so a
    restart after a crash needs no residue reaping.

    Returns (True, note) holding the fd in _loop_lock_fd until
    release_loop_ownership() or process exit; (False, reason) when a live
    owner holds the claim or the claim cannot be made. msvcrt-less hosts
    degrade to the pid probe only.
    """
    global _loop_lock_fd
    if _loop_lock_fd is not None:
        return False, "this process already holds a loop claim"
    if msvcrt is None:
        return True, "lock-unsupported (pid probe only)"
    try:
        if loop_dir.resolve().parent != VAR_DIR.resolve():
            # The claim creates a file; never let a crafted loop_id write
            # outside the loop tree (run-internal takes caller ids).
            return False, "loop_id escapes VAR_DIR"
    except OSError:
        pass
    lock_path = loop_dir / "LOOP.lock"
    try:
        fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR)
    except FileNotFoundError:
        # An explicit run-internal on a fresh loop_id is legal: create the
        # dir the manager would have made and claim it in the same step.
        try:
            loop_dir.mkdir(parents=True, exist_ok=True)
            fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR)
        except OSError as e:
            return False, f"lock file unavailable: {e}"
    except OSError as e:
        return False, f"lock file unavailable: {e}"
    try:
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
    except OSError:
        os.close(fd)
        return False, "ownership claim held by another live loop"
    _loop_lock_fd = fd
    return True, "claimed"


def release_loop_ownership(loop_dir: Optional[Path] = None) -> None:
    """Release the held LOOP.lock claim and remove the marker.

    Called on run_loop's exit path (and main()'s finally, covering
    managers whose run_loop never ran). Process death would release the
    lock anyway; an orderly close just keeps the dir tidy. Only a held
    lock means ownership — the marker file itself is residue-free.
    """
    global _loop_lock_fd
    fd, _loop_lock_fd = _loop_lock_fd, None
    if fd is None:
        return
    try:
        os.close(fd)
    except OSError:
        pass
    if loop_dir is not None:
        try:
            (loop_dir / "LOOP.lock").unlink()
        except OSError:
            pass


def _sanitize_topic(topic: str) -> str:
    """Topic slug canonical form shared with agy_devin.create_brief.

    Brief file names come from create_brief's two-step sanitizer (space/
    underscore -> '-', keep alnum/'-', strip '-', fallback 'task'). The
    loop's brief-name matching (_pending_prefix/_is_my_brief) must compute
    over the identical fixed point: a topic reaching the manager
    un-sanitized (run-internal --topic bypasses cmd_start's sanitizer)
    yields prefixes that can never match the dispatched run ??the sprint
    stays pending until LAUNCH_UNCONFIRMED and feeds the dispatch-failure
    breaker for work that actually launched.
    """
    s = str(topic or "").replace(" ", "-").replace("_", "-").strip()
    return "".join(c if (c.isalnum() or c == "-") else "-" for c in s).strip("-") or "task"


def _next_free_loop_id(safe_topic: str, now_str: str) -> str:
    """loop_id unique within VAR_DIR.

    Two `start` calls inside the same second with the same topic used to land
    on an identical loop_id — meaning a shared loop_dir (interleaved
    HEARTBEAT/RUN.log/STATE) AND an identical loop_tag, which silently
    reintroduced the cross-loop brief-prefix collision the tag was built to
    prevent. On collision the id takes a deterministic -2/-3 suffix so the
    derived tag stays unique.
    """
    base = f"{safe_topic}-{now_str}"
    loop_id = base
    n = 2
    while True:
        try:
            # Atomic claim: the old exists()-then-mkdir-later check let two
            # concurrent `start` calls both pass before either created the
            # dir, landing them on one loop_id — the exact shared-dir +
            # identical-tag collision the suffix scheme was built to kill.
            (VAR_DIR / loop_id).mkdir(parents=True)
            return loop_id
        except FileExistsError:
            loop_id = f"{base}-{n}"
            n += 1


def _spec_scalar_str(value: Any, name: str) -> str:
    """Normalize a spec scalar (loopId/goal/topic) to a non-empty string.

    loop_spec.json can be hand-edited or corrupted. Before this gate a JSON
    number/bool/object flowed straight into `VAR_DIR / loop_id` and died on
    an uncaught TypeError — after cmd_start had already printed a healthy
    Child PID, so the launch lied. Numbers coerce to text; bools, containers
    and blank strings are rejected so the caller exits rc=2 with the field
    named instead of crashing.
    """
    if isinstance(value, bool):
        raise ValueError(f"{name} must be a string (got {value!r})")
    if isinstance(value, (int, float)):
        value = str(value)
    if not isinstance(value, str):
        raise ValueError(f"{name} must be a string (got {type(value).__name__})")
    v = value.strip()
    if not v:
        raise ValueError(f"{name} must be a non-empty string")
    return v


def _spec_int(value: Any, name: str) -> int:
    """Strict int for spec numerics (durationMin/maxConcurrent).

    Digit strings coerce (hand edits produce "60"); bools, floats, containers
    and non-numeric text are rejected. Before the gate a wrong-typed value
    reached `< 1` and died with an uncaught TypeError — the detached parent
    still reported a live child. Explicit rejection keeps rc=2 honest.
    """
    if isinstance(value, bool):
        raise ValueError(f"{name} must be an integer (got {value!r})")
    if isinstance(value, int):
        return value
    if isinstance(value, str) and re.fullmatch(r"\s*[+-]?\d+\s*", value):
        return int(value)
    raise ValueError(f"{name} must be an integer (got {value!r})")


def _spec_files(value: Any) -> List[Any]:
    """Normalize spec `files` to a list for the comma-split loop.

    A bare string ("scripts/x.py") used to be iterated char-by-char into
    ['s','c','r',...] — every dispatched sprint then carried a garbage file
    list. A string becomes a one-element list; non-list containers (dicts,
    numbers, null) degrade to empty so the launcher falls back to its
    default file set instead of inventing names.
    """
    if isinstance(value, str):
        return [value]
    if isinstance(value, (list, tuple)):
        return list(value)
    return []


def _fleet_runs_view(data: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Normalized run list for sprint lifecycle bookkeeping.

    devin_runner's status JSON splits the fleet in two: ``runs`` holds only
    non-terminal locks while finished/failed locks move to ``stale``
    (dead_locks). Lifecycle resolution needs both: without the stale entries
    a crashed sprint never carries terminal evidence and resolves as DONE,
    and a dead-pid lock still reading ``running`` would wedge its pending
    slot forever. Stale entries are merged flagged ``_stale`` so
    ``is_run_active`` keeps them out of the active count.
    """
    runs = data.get("runs", [])
    merged = [r for r in runs if isinstance(r, dict)] if isinstance(runs, list) else [data]
    stale = data.get("stale", [])
    if isinstance(stale, list):
        for r in stale:
            if isinstance(r, dict):
                entry = dict(r)
                entry["_stale"] = True
                merged.append(entry)
    return merged


def get_fleet_status() -> Optional[Dict[str, Any]]:
    """Full devin_runner.py status --json document (capacity + runs).

    devin_runner exits non-zero when dead locks exist and pretty-prints the
    JSON, so stdout is parsed as a whole document regardless of exit code.
    Returns None when the probe itself failed (no/unparseable output) so the
    caller can skip lifecycle bookkeeping instead of treating the fleet as
    empty — a transient probe failure must never resolve a pending sprint.
    The returned dict always carries a normalized ``runs`` list of dicts
    (live locks plus flagged terminal entries; see _fleet_runs_view).
    """
    try:
        proc = subprocess.run(
            [sys.executable, "-B", str(DEVIN_RUNNER_PY), "status", "--json"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30
        )
        out = (proc.stdout or "").strip()
        if not out:
            return None
        try:
            data = json.loads(out)
        except json.JSONDecodeError:
            data = None
            for line in out.splitlines():
                line = line.strip()
                if line.startswith("{") and line.endswith("}"):
                    try:
                        data = json.loads(line)
                        break
                    except Exception:
                        pass
        if isinstance(data, dict):
            data["runs"] = _fleet_runs_view(data)
            return data
        if isinstance(data, list):
            return {"runs": [r for r in data if isinstance(r, dict)]}
    except Exception:
        pass
    return None


def get_active_devin_runs() -> Optional[List[Dict[str, Any]]]:
    """Runs-list view of the fleet probe, or None on probe failure."""
    fleet = get_fleet_status()
    return fleet["runs"] if fleet is not None else None


_cpu_probe_cache: Tuple[float, Optional[float]] = (0.0, None)
_sentinel_probe_cache: Tuple[float, int] = (0.0, -1)


def cpu_load_pct() -> Optional[float]:
    """System CPU load % via CIM, cached for CPU_PROBE_CACHE_SEC.

    Returns None when the probe fails. The sprint feeder then holds admission.
    """
    global _cpu_probe_cache
    ts, val = _cpu_probe_cache
    if time.time() - ts < CPU_PROBE_CACHE_SEC:
        return val
    ps = (
        "Get-CimInstance Win32_Processor "
        "| Measure-Object -Property LoadPercentage -Average "
        "| Select-Object -ExpandProperty Average"
    )
    try:
        chk = subprocess.run(
            [POWERSHELL, "-NoProfile", "-Command", ps],
            capture_output=True, text=True, timeout=15
        )
        out = (chk.stdout or "").strip()
        val = float(out) if out else None
    except Exception:
        val = None
    _cpu_probe_cache = (time.time(), val)
    return val


def _dispatch_snapshot(path: Path, *, optional: bool = False) -> Dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        if optional:
            return {}
        raise
    if not isinstance(data, dict):
        raise ValueError("Expected dispatcher state object")
    return data


def _utc_timestamp(value: Any) -> Optional[dt.datetime]:
    if not value:
        return None
    stamp = dt.datetime.fromisoformat(value)
    if stamp.utcoffset() is None:
        raise ValueError("Expected dispatcher timestamp with UTC offset")
    return stamp.astimezone(dt.timezone.utc)


def dispatcher_sprint_cap(*, now: Optional[dt.datetime] = None, host_healthy: bool = True) -> Tuple[int, str]:
    """Read host admission snapshots. The dispatcher still owns atomic launch admission."""
    now = now if now is not None else dt.datetime.now(dt.timezone.utc)
    config_file = DISPATCH_DIR / "dispatch.config.json"
    try:
        config = _dispatch_snapshot(config_file)
        limits = _dispatch_snapshot(DISPATCH_DIR / "ratelimit-cooldown.json", optional=True)
        recovery = _dispatch_snapshot(DISPATCH_DIR / "recovery-drain.json", optional=True)
        model, free_until = managed_model_settings(config_file)
        if model is None or (free_until is not None and now >= free_until):
            return 0, "free-model-unverified"
        if limits.get("stateUnconfirmed") or limits.get("authHold"):
            return 0, "dispatcher-state-held"
        if limits.get("scopeVersion") == 1:
            account = limits.get("account") or {}
            model_state = (limits.get("models") or {}).get(model) or {}
        else:
            account = {"cooldownUntilUtc": limits.get("globalCooldownUntilUtc") or limits.get("cooldownUntilUtc")}
            model_state = {}
        for entry in (account, model_state):
            deadline = _utc_timestamp(entry.get("cooldownUntilUtc"))
            if deadline and now < deadline:
                return 0, "dispatcher-cooldown"
            if deadline and deadline != _utc_timestamp(entry.get("recoveredUntilUtc")):
                return 0, "dispatcher-recovery"
        if (recovery.get("active") or recovery.get("probe") or recovery.get("probePending")
                or (limits.get("recovery") or {}).get("probePending")):
            return 0, "dispatcher-recovery"
        configured_ceilings = [int(config[key]) for key in (
            "maxConcurrent", "freeMaxConcurrent", "hardCapAbsolute", "softCap",
        ) if key in config]
        initial = int(config.get("freeInitialConcurrent", 2))
        ramp = recovery.get("ramp") or limits.get("ramp") or {}
        if (ramp.get("epoch") or "initial") != (limits.get("rateEpoch") or "initial"):
            return 0, "dispatcher-ramp-unconfirmed"
        stage = int(ramp.get("stage", initial))
        host_cap = stage if host_healthy else max(1, stage // 2)
        cap = min(LOOP_MAX_CONCURRENT_CAP, host_cap, int(ramp.get("cap", stage)), *configured_ceilings)
        return max(0, cap), "ok" if cap > 0 else "dispatcher-capacity"
    except (OSError, ValueError, TypeError, AttributeError):
        return 0, "dispatcher-state-unavailable"


def resource_guard(fleet: Dict[str, Any]) -> Tuple[bool, str]:
    """Hold the sprint feeder on dispatcher gates and host pressure."""
    free_slots = fleet.get("freeSlots")
    if isinstance(free_slots, (int, float)) and free_slots <= 0:
        return False, "fleet-slots-full"
    try:
        free_ram = float(fleet.get("freeRamGB"))
    except (TypeError, ValueError):
        free_ram = -1.0
    try:
        min_ram = float(fleet.get("minFreeRamGB") or RESOURCE_MIN_FREE_RAM_GB)
    except (TypeError, ValueError):
        min_ram = RESOURCE_MIN_FREE_RAM_GB
    if not free_ram >= max(min_ram, RESOURCE_MIN_FREE_RAM_GB):
        return False, f"low-ram({free_ram}GB<{min_ram}GB)"
    cpu = cpu_load_pct()
    if cpu is None or not 0 <= cpu < RESOURCE_MAX_CPU_PCT:
        return False, f"high-cpu({cpu}%)"
    cap, reason = dispatcher_sprint_cap(host_healthy=cpu < 75 and free_ram >= 8)
    if cap <= 0:
        return False, reason
    active = fleet.get("activeRuns")
    if not isinstance(active, int) or active < 0:
        return False, "fleet-occupancy-unconfirmed"
    if active >= cap:
        return False, "dispatcher-capacity"
    return True, "ok"


def is_run_active(run: Dict[str, Any]) -> bool:
    """A run counts as active when the lock is alive or status says running."""
    if run.get("_stale"):
        return False
    return bool(run.get("alive")) or str(run.get("status", "")).lower() in ("running", "active")


def _is_sentinel_cmdline(cmdline: Any) -> bool:
    """True when a Win32_Process CommandLine is the auto-approve sentinel.

    Requires the contiguous .ps1 filename AND the -Continuous flag. The bare
    stem 'devin_console_auto_approve' also appears in probe command lines, so
    stem-matching let two concurrent loops' probes count each other and both
    skip spawning (mutual suppression), and counted any process merely
    mentioning the script (editor, findstr). Mirrors the CIM -like filter in
    count_sentinel_processes, which builds the .ps1 literal by concatenation
    so the probe's own command line never satisfies it.
    """
    cmd = str(cmdline or "").lower()
    return AUTO_APPROVE_PS1_NAME.lower() in cmd and "-continuous" in cmd


def count_sentinel_processes() -> int:
    """Counts live devin_console_auto_approve powershell processes via CIM.

    Get-Process exposes no CommandLine property on PS 5.1, so Win32_Process
    is queried instead. The filter requires the contiguous .ps1 filename —
    assembled via string concatenation so this probe's own command line (and
    a concurrent loop's probe) never satisfies it — plus the -Continuous
    flag, which excludes editors and one-off commands naming the script.
    $PID excludes the probing powershell itself.
    Returns -1 when the probe itself failed (caller then skips spawning).

    Cached for SENTINEL_PROBE_CACHE_SEC: run_loop calls this every 30s tick,
    and each uncached call spawns a fresh powershell CIM query (~360 spawns
    per 3-hour loop purely for health checks). A dead sentinel is respawned
    within at most one cache window.
    """
    global _sentinel_probe_cache
    ts, val = _sentinel_probe_cache
    if time.time() - ts < SENTINEL_PROBE_CACHE_SEC:
        return val
    ps = (
        "Get-CimInstance Win32_Process "
        "| Where-Object { $_.ProcessId -ne $PID -and $_.CommandLine "
        "-like ('*' + 'devin_console_auto_approve' + '.ps1*') "
        "-and $_.CommandLine -like '*Continuous*' } "
        "| Measure-Object | Select-Object -ExpandProperty Count"
    )
    try:
        chk = subprocess.run(
            [POWERSHELL, "-NoProfile", "-Command", ps],
            capture_output=True, text=True, timeout=15
        )
        out = (chk.stdout or "").strip()
        val = int(out) if out else -1
    except Exception:
        val = -1
    _sentinel_probe_cache = (time.time(), val)
    return val


def ensure_auto_approve_sentinel() -> None:
    """Ensures devin_console_auto_approve.ps1 is running in the background."""
    if not DEVIN_APPROVE_PS1.is_file():
        return
    try:
        if count_sentinel_processes() == 0:
            # Spawn headless background auto-approver
            cmd = f"Start-Process -FilePath '{POWERSHELL}' -ArgumentList '-NoProfile -ExecutionPolicy Bypass -File \"{DEVIN_APPROVE_PS1}\" -Continuous' -WindowStyle Hidden"
            subprocess.run([POWERSHELL, "-NoProfile", "-Command", cmd], timeout=15)
            # Reseed the probe cache: it still holds the pre-spawn 0 for up to
            # SENTINEL_PROBE_CACHE_SEC, so every tick's ensure-call inside that
            # window re-read the stale count and spawned a duplicate sentinel.
            # An optimistic 1 self-corrects on the next real probe if the
            # spawn actually failed.
            global _sentinel_probe_cache
            _sentinel_probe_cache = (time.time(), 1)
    except Exception:
        pass


def count_supervisor_daemons() -> int:
    """Counts live agy_devin_supervisor daemon processes via CIM.

    Same anti-self-match convention as count_sentinel_processes: the .py
    literal is assembled by concatenation and 'daemon' must appear, so this
    probe's own command line can never satisfy the filter. Returns -1 on
    probe failure (caller then skips spawning — fail-closed like the
    sentinel probe, a blind spawn could stack duplicate daemons).
    """
    ps = (
        "Get-CimInstance Win32_Process "
        "| Where-Object { $_.ProcessId -ne $PID -and $_.CommandLine "
        "-like ('*' + 'agy_devin_supervisor' + '.py*') "
        "-and $_.CommandLine -like '*daemon*' } "
        "| Measure-Object | Select-Object -ExpandProperty Count"
    )
    try:
        chk = subprocess.run(
            [POWERSHELL, "-NoProfile", "-Command", ps],
            capture_output=True, text=True, timeout=15
        )
        out = (chk.stdout or "").strip()
        return int(out) if out else -1
    except Exception:
        return -1


def ensure_supervisor_daemon(log_dir: Optional[Path] = None) -> None:
    """Ensures the Antigravity Master Conductor daemon is running.

    agy_devin_supervisor.py daemon is the fleet-level supervisor the SSOT
    matrix assigns to Antigravity: it auto-approves console prompts, reaps
    dead locks, and manages run circumstances continuously. Spawning it is
    what makes the 'Master Conductor' banner real instead of decorative.
    Runs detached; stdout/stderr go into the loop dir when provided so a
    failed daemon leaves evidence. The daemon is a standing PC-level
    helper (like the auto-approve sentinel) and is intentionally not
    killed when the loop ends.
    """
    if not SUPERVISOR_PY.is_file():
        return
    try:
        if count_supervisor_daemons() != 0:
            return
        out_log = (log_dir or VAR_DIR) / "supervisor.stdout.log"
        err_log = (log_dir or VAR_DIR) / "supervisor.stderr.log"
        cmd = (
            f"Start-Process -FilePath '{sys.executable}' "
            f"-ArgumentList '-B \"{SUPERVISOR_PY}\" daemon --interval {SUPERVISOR_DAEMON_INTERVAL}' "
            f"-WorkingDirectory '{REPO_ROOT}' -WindowStyle Hidden "
            f"-RedirectStandardOutput '{out_log}' -RedirectStandardError '{err_log}'"
        )
        subprocess.run([POWERSHELL, "-NoProfile", "-Command", cmd],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15)
    except Exception:
        pass


def capture_atif_pulse(loop_dir: Path) -> bool:
    """Writes one ATIF fleet-pulse snapshot JSON into the loop dir.

    devin_atif_telemetry.py is read-only analysis (pulse/inspect/summary);
    persisting a pulse each cadence is what turns the advertised 'ATIF v1.7
    tracking' into artifacts under var/devin-3h-loop/<loop_id>/ that a
    postmortem can actually read. Returns True only when a snapshot was
    written — a failed probe leaves no empty file.
    """
    if not ATIF_TELEMETRY_PY.is_file():
        return False
    try:
        # PYTHONUTF8: the telemetry tool prints non-ASCII through the child's
        # cp949 console codec and crashes with UnicodeEncodeError; forcing
        # UTF-8 in the child env fixes it from the caller side (the tool
        # itself is outside this brief's editable set).
        env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
        proc = subprocess.run(
            [sys.executable, "-B", str(ATIF_TELEMETRY_PY), "pulse", "--json"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=45, env=env
        )
        out = (proc.stdout or "").strip()
        if proc.returncode != 0 or not out:
            return False
        name = f"atif_pulse_{dt.datetime.now().strftime('%H%M%S')}.json"
        (loop_dir / name).write_text(out, encoding="utf-8")
        return True
    except Exception:
        return False


def trigger_sol61_review(brief_name: str, files: List[str], diff_summary: str, loop_dir: Path) -> None:
    """Dispatches a background review to Codex SOL 6.2 Ultra."""
    if not CODEX_DISPATCH_PS1.is_file():
        return
    review_task_file = loop_dir / f"codex_review_{dt.datetime.now().strftime('%H%M%S')}.md"
    content = f"""# SOL 6.2 Ultra Code Review Request
- Brief: {brief_name}
- Review Target Files: {', '.join(files)}
- Model: {PINNED_CODEX_MODEL} (ultra effort)

## Diff / Changes Under Review:
{diff_summary}

## Instructions for Codex:
1. Review the diff for regressions, boundary breaches, and architecture alignment.
2. Confirm thread safety, null-checks, and error contracts.
3. Emit RESULT: PASS or RESULT: FIX_NEEDED with concrete instructions.
"""
    try:
        review_task_file.write_text(content, encoding="utf-8")
    except OSError:
        # A removed/read-only loop_dir must not kill the 3-hour loop at the
        # periodic review tick; skipping the review is the fail-soft path.
        return
    try:
        cmd = [
            POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass",
            "-File", str(CODEX_DISPATCH_PS1), "-CpuWaitSeconds", "1",
            "-Brief", str(review_task_file),
            "-Profile", "cli",
            "-Model", PINNED_CODEX_MODEL
        ]
        result = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", timeout=90,
                                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        for line in reversed(result.stdout.splitlines()):
            try:
                receipt = json.loads(line)
            except ValueError:
                continue
            if (isinstance(receipt, dict) and result.returncode in (0, 3) and receipt.get('ok') is False
                    and receipt.get('reason') in ('cpu_wait', 'pc_codex_cpu')
                    and not any(receipt.get(k) for k in ('pid', 'runDir', 'started'))):
                return False  # No provider started; keep the review due in this loop.
            break
    except Exception:
        pass  # Unknown delivery is not authority to replay the review.
    return True


class Devin3HLoopManager:
    def __init__(self, loop_id: str, goal: str, topic: str, files: List[str], duration_min: int = 180,
                 max_concurrent: int = DEFAULT_MAX_CONCURRENT):
        self.loop_id = loop_id
        self.goal = goal
        # Choke-point sanitize: every entry path (cmd_start, run-internal
        # argv, spec file, direct construction) lands the same canonical
        # slug agy_devin.create_brief derives for brief file names.
        self.topic = _sanitize_topic(topic)
        self.files = files
        self.duration_min = duration_min
        self.duration_sec = duration_min * 60
        self.start_time = now_kst()
        self.end_time = self.start_time + dt.timedelta(minutes=duration_min)
        self.loop_dir = VAR_DIR / self.loop_id
        self.loop_dir.mkdir(parents=True, exist_ok=True)
        self.state_file = self.loop_dir / "STATE.json"
        self.heartbeat_file = self.loop_dir / "HEARTBEAT.json"
        self.log_file = self.loop_dir / "RUN.log"
        self.sprints_done: List[str] = []
        self.active_briefs: List[str] = []
        # In-flight sprints keyed by sprint index: {idx: {dispatchedAt, seenActive, absentTicks}}.
        # An entry lives from accepted dispatch until the run resolves DONE or LAUNCH_UNCONFIRMED.
        self.pending_sprints: Dict[int, Dict[str, Any]] = {}
        # Per-loop discriminator baked into every dispatched brief topic:
        # PASTE_DEVIN_<topic>-p<idx>-l<hash>_<ts>. Two loops sharing a topic
        # used to attribute each other's runs (p4 residual); distinct loop_ids
        # produce distinct tags, so prefixes can never collide. sha256 keeps
        # the tag stable for status/heartbeats regardless of loop_id shape.
        self.loop_tag = "l" + hashlib.sha256(loop_id.encode("utf-8")).hexdigest()[:6]
        # Sprint-index extraction anchored to this loop's tag: the topic slug
        # may itself contain a "-pN-" token (e.g. "fix-p9-thing"), and an
        # unanchored first-match would read the topic's token as the sprint
        # index, corrupting active_sprint_idxs/in_flight_count.
        self._sprint_idx_re = re.compile(r"-p(\d+)-" + re.escape(self.loop_tag) + r"_")
        # Clamp to the ~10 standing-Devin T0 ceiling; the fleet freeSlots gate still applies on top.
        self.max_concurrent = max(1, min(int(max_concurrent), LOOP_MAX_CONCURRENT_CAP))
        self.last_dispatch_ts: float = 0.0
        self.last_guard_reason: str = "ok"
        self.consec_dispatch_failures: int = 0
        self.dispatch_failures: int = 0
        self.sprint_failures: int = 0
        self.dispatch_refusals: int = 0
        self.tick_errors: int = 0
        self.consec_tick_errors: int = 0
        # Sprint indices already resolved by this loop (durable terminal
        # ledger). Adoption skips them so a lingering stale receipt can never
        # re-enter pending and print a second DONE or re-count a pre-restart
        # failure; seeded from STATE.json so a run-internal restart keeps the
        # memory it would otherwise lose with pending_sprints.
        self._resolved_idxs: set = set()
        try:
            data = json.loads(self.state_file.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                self._resolved_idxs = {int(i) for i in (data.get("resolved") or [])}
                # Outcome strings are durable for the same reason the idx set
                # is: without them a restart's FINAL_REPORT silently drops
                # every pre-restart sprint from Work History (resolved idxs
                # survived; the "Sprint-N:OUTCOME" record did not).
                persisted_done = data.get("sprintsDone") or []
                if isinstance(persisted_done, list):
                    self.sprints_done = [str(s) for s in persisted_done]
        except Exception:
            pass
        # Marker of the state last sent to periodic SOL 6.2 review; a review
        # only dispatches when work actually moved since the previous one.
        self._last_review_marker: Tuple[int, ...] = (0, 0, 0, 0, 0)
        self.is_stopped = False
        # Save initial heartbeat immediately upon creation
        self.save_heartbeat("INITIALIZED")

    def log(self, msg: str) -> None:
        t = now_kst().strftime("%Y-%m-%d %H:%M:%S")
        line = f"[{t}] {msg}"
        print(line)
        try:
            with open(self.log_file, "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except Exception:
            pass

    def save_heartbeat(self, status: str = "RUNNING", extra: Optional[Dict[str, Any]] = None) -> None:
        elapsed_sec = (now_kst() - self.start_time).total_seconds()
        remaining_sec = max(0.0, self.duration_sec - elapsed_sec)
        data = {
            "loopId": self.loop_id,
            "loopTag": self.loop_tag,
            "topic": self.topic,
            "goal": self.goal,
            "status": status,
            "pinnedModel": PINNED_DEVIN_MODEL,
            "codexReviewModel": PINNED_CODEX_MODEL,
            "startedAt": self.start_time.isoformat(),
            "targetEndTime": self.end_time.isoformat(),
            "elapsedMinutes": round(elapsed_sec / 60.0, 2),
            "remainingMinutes": round(remaining_sec / 60.0, 2),
            "budgetMinutes": self.duration_min,
            "sprintsDone": len(self.sprints_done),
            "activeBriefs": self.active_briefs,
            "updatedAt": now_kst().isoformat(),
        }
        if extra:
            data.update(extra)
        try:
            tmp = self.heartbeat_file.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(self.heartbeat_file)
        except Exception:
            pass

    def _is_my_brief(self, brief: Any) -> bool:
        """True when a brief name belongs to this loop (topic prefix + tag)."""
        b = str(brief or "")
        return b.startswith(f"PASTE_DEVIN_{self.topic}-p") and f"-{self.loop_tag}_" in b

    def my_active_runs(self, runs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Filters runner status down to live runs dispatched by this loop.

        The loop tag is mandatory: an untagged or foreign-tagged run with the
        same topic+sprint index belongs to another loop and is not ours.
        """
        return [r for r in runs if self._is_my_brief(r.get("brief")) and is_run_active(r)]

    def active_sprint_idxs(self, runs: List[Dict[str, Any]]) -> set:
        """Sprint indices with an observed-active run in the latest probe."""
        idxs = set()
        for r in self.my_active_runs(runs):
            m = self._sprint_idx_re.search(str(r.get("brief", "")))
            if m:
                idxs.add(int(m.group(1)))
        return idxs

    def in_flight_count(self, runs: List[Dict[str, Any]]) -> int:
        """Distinct sprints in flight: pending registry ∪ observed-active runs.

        pending_sprints alone undercounts after a run-internal restart: the
        registry is in-memory, so a relaunched loop forgets sprints it already
        dispatched while their runs are still alive, and the feed gate would
        let it stack up to max_concurrent additional sprints on top. Taking
        the union with observed-active sprint indices keeps the cap honest
        across restarts; before any dispatch the two sets are equal anyway.
        """
        return len(self.active_sprint_idxs(runs) | set(self.pending_sprints))

    def _pending_prefix(self, sprint_idx: int) -> str:
        """Brief-name prefix unique to one sprint of this loop only."""
        return f"PASTE_DEVIN_{self.topic}-p{sprint_idx}-{self.loop_tag}_"

    def _register_dispatch(self, sprint_idx: int, rc: int) -> None:
        self.last_dispatch_ts = time.time()
        if rc in (0, DISPATCH_TIMEOUT_RC):
            # rc=124 means the launcher wait timed out; devin_runner may still
            # have spawned the sprint, so it is tracked as pending and
            # _tick_pending resolves the real outcome instead of guessing.
            self.pending_sprints[sprint_idx] = {
                "dispatchedAt": self.last_dispatch_ts,
                "seenActive": False,
                "lastSeenActiveTs": None,
                "absentTicks": 0,
            }
            if rc == DISPATCH_TIMEOUT_RC:
                self.log(f"[DISPATCH AMBIGUOUS] Sprint #{sprint_idx} launch timed out (rc=124); tracking as pending in case the run spawned.")
        elif rc == DISPATCH_REFUSED_RC:
            # Preflight refusal (file-overlap/dedup/lint) is transient fleet
            # backpressure: the slot frees when the peer run ends, so it must
            # not burn the consecutive-failure breaker or the sprint budget.
            self.dispatch_refusals += 1
            self.log(f"[DISPATCH DEFERRED] Sprint #{sprint_idx} held by preflight backpressure ({self.dispatch_refusals} deferred); will retry next gap.")
        else:
            self.consec_dispatch_failures += 1
            self.dispatch_failures += 1
            self.log(f"[DISPATCH FAIL] Sprint #{sprint_idx} launch failed rc={rc} ({self.consec_dispatch_failures} consecutive).")

    def _attempt_dispatch(self, sprint_count: int) -> int:
        """Launches the next sprint and returns the committed sprint count.

        A refused dispatch (rc=3) does not consume a sprint number: numbering
        and MAX_SPRINTS apply to launches the dispatcher actually accepted or
        hard-failed, not to preflight deferrals.
        """
        next_idx = sprint_count + 1
        self.log(f"[FEEDING NEXT SPRINT] Slot available. Launching Sprint #{next_idx}...")
        rc = self.generate_sprint_brief(next_idx)
        self._register_dispatch(next_idx, rc)
        committed = sprint_count if rc == DISPATCH_REFUSED_RC else next_idx
        self._persist_sprint_count(committed)
        return committed

    def _persist_sprint_count(self, sprint_count: int) -> None:
        """Durable floor for sprint numbering across a run-internal restart.

        STATE.json survives the process that wrote it; a relaunched loop
        reuses loop_id and loop_tag, so numbering that resumes at 0 reissues
        -pN-<tag>_ brief prefixes already carried by older runs, and
        _tick_pending would conflate the new pending sprint with an old
        run's terminal receipt.
        """
        try:
            tmp = self.state_file.with_suffix(".tmp")
            tmp.write_text(
                json.dumps({"sprintCount": sprint_count,
                            "resolved": sorted(getattr(self, "_resolved_idxs", ())),
                            "sprintsDone": list(getattr(self, "sprints_done", ())),
                            "updatedAt": now_kst().isoformat()},
                           ensure_ascii=False, indent=2),
                encoding="utf-8")
            tmp.replace(self.state_file)
        except Exception:
            pass

    def _persist_resolved(self) -> None:
        """Merge the resolved-sprint set into STATE.json (read-modify-write).

        Resolved indices are durable for the same reason sprintCount is: a
        restart must not re-adopt a stale terminal receipt and count a
        pre-restart outcome as a fresh result — a lingering 'failed'
        receipt would otherwise inflate the new process's failure ledger
        and feed the stop-feeding breaker for work it never ran.
        """
        try:
            try:
                data = json.loads(self.state_file.read_text(encoding="utf-8"))
                if not isinstance(data, dict):
                    data = {}
            except Exception:
                data = {}
            data["resolved"] = sorted(self._resolved_idxs)
            data["sprintsDone"] = list(getattr(self, "sprints_done", []))
            data["updatedAt"] = now_kst().isoformat()
            tmp = self.state_file.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2),
                           encoding="utf-8")
            tmp.replace(self.state_file)
        except Exception:
            pass

    def _sprint_floor(self, runs: Optional[List[Dict[str, Any]]]) -> int:
        """Highest sprint index this loop has ever committed.

        Union of the persisted STATE.json count (covers restarts where every
        old run already vanished) and every observed my-brief sprint index —
        a terminal receipt still owns its number, so stale entries count
        just like active runs (covers a crash that died before the STATE
        write landed).
        """
        floor = 0
        try:
            data = json.loads(self.state_file.read_text(encoding="utf-8"))
            floor = max(floor, int(data.get("sprintCount") or 0))
        except Exception:
            pass
        for r in runs or []:
            if self._is_my_brief(r.get("brief")):
                m_idx = self._sprint_idx_re.search(str(r.get("brief", "")))
                if m_idx:
                    floor = max(floor, int(m_idx.group(1)))
        return floor

    def _may_dispatch_initial(self, feed_ok: bool, runs: Optional[List[Dict[str, Any]]] = None) -> bool:
        """Initial dispatch honors the feed loop's own >=15m-remaining rule
        and the in-flight cap.

        A loop started with a budget too small to host a sprint used to
        launch exactly one anyway — the feed gate exempted the preamble
        dispatch — guaranteeing an unresolved sprint and a WITH_FAILURES
        report. On a run-internal restart the same preamble also ignored
        in-flight sprints: prior runs still count toward max_concurrent, so
        an unconditional first launch could push the loop one sprint over
        its cap. The observed-runs union keeps the cap honest here too.
        """
        return (bool(feed_ok)
                and self.duration_sec > MIN_SPRINT_REMAINING_SEC
                and self.in_flight_count(runs or []) < self.max_concurrent)

    def _classify_terminal(self, matching: List[Dict[str, Any]]) -> Optional[str]:
        """DONE/FAILED from a matching run's terminal status, else None.

        A bad terminal status wins over a good one so a duplicate or retried
        brief entry cannot mask a crashed sibling. None means no terminal
        evidence yet (run still in flight, gone entirely, or status unknown).
        """
        saw_ok = False
        for r in matching:
            s = str(r.get("status", "")).strip().lower()
            if s in TERMINAL_BAD_STATUSES:
                return "FAILED"
            if r.get("_stale") and s not in TERMINAL_OK_STATUSES:
                # Dead-lock entry = the process died. A receipt still reading
                # "running"/"unknown" means the run crashed before its status
                # updated, not that it is still alive.
                return "FAILED"
            if s in TERMINAL_OK_STATUSES:
                saw_ok = True
        return "DONE" if saw_ok else None

    def _rebuild_pending(self, runs: Optional[List[Dict[str, Any]]]) -> int:
        """Re-seed the in-memory pending registry from observed my-brief runs.

        run-internal restarts reuse loop_id/loop_tag, but pending_sprints is
        in-memory: a relaunched loop forgot every sprint it had dispatched,
        so those runs counted toward the cap via active_sprint_idxs yet their
        outcomes never resolved — FINAL_REPORT dropped them entirely, and a
        pre-restart crash produced zero failure evidence (the p10 residual:
        numbers reserved by the floor, but nothing resolved them). Seeding
        one entry per observed my-brief sprint lets _tick_pending resolve
        them like any dispatch: active runs resume the normal lifecycle,
        terminal receipts resolve DONE/FAILED at the usual absent-tick point,
        and entries whose evidence later vanishes get FINISH_UNCONFIRMED —
        never a lying DONE, and never LAUNCH_UNCONFIRMED since the launch is
        proven by the observed entry. Returns the count of re-registered
        sprints (idempotent).

        run_loop also calls this every feed tick, not just at startup: a
        sprint dispatched moments before a restart can materialize
        afterwards — observed-active (so it correctly holds a cap slot) yet
        without a pending entry its outcome would never resolve or be
        recorded. Resolved indices are skipped via _resolved_idxs, so a
        stale receipt that outlives its sprint cannot be re-adopted and
        resolved a second time.
        """
        if not runs:
            return 0
        now = time.time()
        added: List[int] = []
        for r in runs:
            if not isinstance(r, dict) or not self._is_my_brief(r.get("brief")):
                continue
            m_idx = self._sprint_idx_re.search(str(r.get("brief", "")))
            if not m_idx:
                continue
            idx = int(m_idx.group(1))
            if idx in self.pending_sprints or idx in getattr(self, "_resolved_idxs", ()):
                continue
            active = is_run_active(r)
            self.pending_sprints[idx] = {
                "dispatchedAt": now,
                "seenActive": bool(active),
                "lastSeenActiveTs": now if active else None,
                "absentTicks": 0,
                "rebuilt": True,
            }
            added.append(idx)
        if added:
            self.log(f"[RESTART REBUILD] Re-registered {len(added)} observed sprint(s) from before restart: {sorted(added)}")
        return len(added)

    def _tick_pending(self, runs: Optional[List[Dict[str, Any]]]) -> None:
        """Advances every in-flight sprint's lifecycle by one tick.

        A dispatched sprint resolves once its own brief prefix is absent from
        the active runs for PENDING_RESOLVE_TICKS consecutive probes, with the
        outcome classified from the run's terminal status: DONE for a clean
        finish, FAILED for failed/interrupted/stopped/timed_out/cancelled. A
        sprint never observed active also resolves on terminal evidence — a
        fast run that finished inside the blind window must not wait out the
        whole spawn grace — and only a grace expiry with no terminal record
        resolves LAUNCH_UNCONFIRMED, counted as a dispatch failure. A failed
        probe (runs is None) freezes the lifecycle for this tick.
        """
        if not self.pending_sprints or runs is None:
            return
        if not hasattr(self, "_resolved_idxs"):
            # AST-isolated harnesses instantiate the class without __init__.
            self._resolved_idxs = set()
        resolved: List[int] = []
        for idx, st in self.pending_sprints.items():
            prefix = self._pending_prefix(idx)
            matching = [
                r for r in runs
                if str(r.get("brief", "")).startswith(prefix)
            ]
            if any(is_run_active(r) for r in matching):
                st["seenActive"] = True
                st["lastSeenActiveTs"] = time.time()
                st["absentTicks"] = 0
                continue
            st["absentTicks"] += 1
            if st["absentTicks"] < PENDING_RESOLVE_TICKS:
                # A single absent sample resolves nothing: the runner only lists
                # live runs, so one read after a blind window or mid-spawn would
                # mislabel a healthy sprint. Require consecutive confirmations.
                continue
            outcome = self._classify_terminal(matching)
            if outcome is None:
                if st["seenActive"]:
                    # Disappearance is not a terminal receipt — but it is also
                    # not permanent. The supervisor reaps dead locks, and once
                    # the entry is gone no terminal record will ever arrive;
                    # an unbounded wait here wedges the in-flight slot for the
                    # rest of the loop budget. Bound it: FINISH_GRACE_SEC after
                    # the last active sighting resolves FINISH_UNCONFIRMED.
                    last_seen = st.get("lastSeenActiveTs") or st["dispatchedAt"]
                    if (time.time() - last_seen) <= FINISH_GRACE_SEC:
                        continue
                    outcome = "FINISH_UNCONFIRMED"
                elif st.get("rebuilt"):
                    # Rebuilt entries proved launch at loop start; if every
                    # trace later vanished (supervisor purge), the sprint
                    # finished unconfirmed — bounded, never a lying DONE.
                    outcome = "FINISH_UNCONFIRMED"
                elif (time.time() - st["dispatchedAt"]) > SPAWN_GRACE_SEC:
                    outcome = "LAUNCH_UNCONFIRMED"
                else:
                    continue
            resolved.append(idx)
            self._resolved_idxs.add(idx)
            self.sprints_done.append(f"Sprint-{idx}:{outcome}")
            self.log(f"[SPRINT {outcome}] Sprint #{idx} slot released.")
            if outcome == "DONE":
                self.consec_dispatch_failures = 0
            elif outcome in ("FAILED", "FINISH_UNCONFIRMED"):
                # A run that launched and then failed — or vanished without
                # terminal evidence — feeds the stop-feeding breaker and the
                # failure ledger, but it is not a dispatch failure.
                self.sprint_failures += 1
                self.consec_dispatch_failures += 1
            else:
                self.consec_dispatch_failures += 1
                self.dispatch_failures += 1
        for idx in resolved:
            del self.pending_sprints[idx]
        if resolved:
            # Durably record resolutions so a restart cannot re-adopt the
            # stale receipt and re-count the outcome. getattr-guarded:
            # bare-class harnesses lack the method and skip persistence.
            persist = getattr(self, "_persist_resolved", None)
            if persist is not None:
                persist()

    def _activity_marker(self, sprint_count: int) -> Tuple[int, ...]:
        """Work-progress fingerprint used to gate the periodic SOL 6.2 review."""
        return (sprint_count, len(self.sprints_done), self.dispatch_failures,
                self.sprint_failures, self.dispatch_refusals)

    def _review_due(self, sprint_count: int) -> bool:
        """True only when the activity marker moved since the last review.

        The maintenance block used to fire a paid Codex dispatch every 10
        minutes unconditionally — including an immediate fire at t=0 before
        any sprint existed — so an idle loop still burned ~18 identical
        'Periodic automated diff integrity scan' reviews. Gating on the
        marker aligns reviews with real new work and skips idle intervals.
        """
        marker = self._activity_marker(sprint_count)
        if marker == self._last_review_marker:
            return False
        self._last_review_marker = marker
        return True

    def generate_sprint_brief(self, sprint_idx: int) -> int:
        """Generates a dedicated SWE-2 MAX brief for this sprint. Returns launch exit code."""
        sub_goal = f"[Sprint #{sprint_idx}] {self.goal} — Phase {sprint_idx} Implementation & Deep Validation"
        topic_str = f"{self.topic}-p{sprint_idx}-{self.loop_tag}"
        steps = [
            f"S1: 대상 파일 상태 및 직전 스프린트 diff 정밀 검토 (SWE-2 MAX 고집적 추론)",
            f"S2: 요구사항에 맞춘 정밀 구현, 불필요한 의존성 추가 배제, 컴파일 및 빌드 정상화",
            f"S3: 단위 테스트 및 18180 서버 검증 (RED -> GREEN 실증 증거 수집)",
            f"S4: 코덱스(SOL 6.2) 검수 수용 및 잔여 경함 무결성 검증 후 단일 라인 보고",
        ]
        cmd = [
            sys.executable, "-B", str(AGY_DEVIN_PY), "launch",
            "--topic", topic_str,
            "--goal", sub_goal,
            "--files", ",".join(self.files) if self.files else "scripts/devin_3h_max_loop.py",
            "--steps", ";".join(steps)
        ]
        self.log(f"[DISPATCH SPRINT #{sprint_idx}] Generating & launching SWE-2 MAX brief...")
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
        except subprocess.TimeoutExpired:
            # A hung launcher must never kill the loop; 124/126 mirror the
            # headless rc conventions used by agy_devin._run_detached_stdio.
            self.log("[DISPATCH RESULT] Launch timed out after 120s (rc=124)")
            return 124
        except OSError as e:
            self.log(f"[DISPATCH RESULT] Launch spawn failed {type(e).__name__} (rc=126)")
            return 126
        except Exception as e:
            self.log(f"[DISPATCH RESULT] Launch error {type(e).__name__} (rc=1)")
            return 1
        self.log(f"[DISPATCH RESULT] Exit code {proc.returncode}")
        if proc.returncode == 0:
            brief_name = f"PASTE_DEVIN_{topic_str}"
            self.active_briefs.append(brief_name)
            self.active_briefs = self.active_briefs[-20:]
        else:
            tail = [l for l in ((proc.stderr or "") + "\n" + (proc.stdout or "")).splitlines() if l.strip()]
            if tail:
                self.log(f"[DISPATCH DETAIL] {tail[-1].strip()[:200]}")
        return proc.returncode

    def _consume_stale_stop(self) -> bool:
        """Startup STOP triage: consume residue, keep a fresh stop request.

        cmd_stop verifies the dir is live, then writes STOP. A new owner
        starting in the same dir used to unlink() unconditionally, so a STOP
        written between that live-check and this startup was eaten as
        'residue' — the stop request vanished and the run burned its full
        budget instead of reporting STOPPED_BY_USER. mtime is the
        discriminator: a file predating this loop's start_time is residue
        from a previous owner (consumed once, per the comment in run_loop);
        anything newer was written against a dir believed to hold a live
        loop — and this process is now that loop.

        Returns True when a fresh STOP remains: the caller must skip the
        preamble dispatch (no sprint launched after a stop was requested)
        and let the first tick exit STOPPED through the normal path.
        """
        stop_file = self.loop_dir / "STOP"
        try:
            if stop_file.stat().st_mtime > self.start_time.timestamp():
                return True
            stop_file.unlink()
        except OSError:
            pass
        return False

    def run_loop(self) -> int:
        self.log("=" * 80)
        self.log(f"🚀 [3-HOUR DEVIN SWE-2 MAX SATURATION LOOP STARTED]")
        self.log(f"• Loop ID       : {self.loop_id}")
        self.log(f"• Target Budget : {self.duration_min} minutes ({self.duration_sec} seconds)")
        self.log(f"• Concurrency   : {self.max_concurrent} sprint slots (cap {LOOP_MAX_CONCURRENT_CAP})")
        self.log(f"• Devin Model   : {PINNED_DEVIN_MODEL} (Cognition Unlimited Tier)")
        self.log(f"• Codex Model   : {PINNED_CODEX_MODEL} (SOL 6.2 Ultra Reviewer)")
        self.log(f"• Antigravity   : Master Conductor (Token Saturation Mode)")
        self.log("=" * 80)

        # 1. Ensure auto-approve sentinel is live
        ensure_auto_approve_sentinel()
        # 1a. Engage the Antigravity Master Conductor: the SSOT matrix assigns
        # agy_devin_supervisor daemon as the standing fleet supervisor. Without
        # this call the 'Master Conductor' role existed only in log banners.
        ensure_supervisor_daemon(self.loop_dir)
        self.save_heartbeat("INITIALIZED")
        # Record our own PID so `status` can tell a live loop from a dead one.
        try:
            (self.loop_dir / "LOOP.pid").write_text(str(os.getpid()), encoding="utf-8")
        except Exception:
            pass

        # A STOP file signals the loop that owned this dir when it was
        # written; `stop`/`stop all` leaves the file behind and it survives
        # the loop. A fresh owner that just claimed the dir (restarting a
        # finished loop is legal ??see loop_dir_owner_alive) must not let
        # residue veto the run on the first tick and then report a lying
        # STOPPED_BY_USER. A STOP written after this point is honored by
        # the tick loop as usual.
        stop_pending0 = self._consume_stale_stop()

        sprint_count = 0
        end_status = "COMPLETED"
        # Both launch sites require verified fleet and dispatcher headroom.
        fleet0 = get_fleet_status()
        fleet0_runs = fleet0["runs"] if fleet0 else None
        # Resume numbering at the durable floor before any dispatch: a
        # run-internal restart reuses loop_id/loop_tag, and reissuing a
        # -pN-<tag>_ prefix would collide this sprint's lifecycle with an
        # older run's receipts.
        sprint_count = self._sprint_floor(fleet0_runs)
        # Rebuild the pending registry before the preamble dispatch so prior
        # sprints count toward the in-flight cap and still resolve outcomes.
        self._rebuild_pending(fleet0_runs)
        feed_ok0, guard_reason0 = resource_guard(fleet0) if fleet0 is not None else (False, "fleet-probe-unavailable")
        self.last_guard_reason = guard_reason0
        if not feed_ok0:
            self.log(f"[RESOURCE GUARD] Initial dispatch deferred: {guard_reason0}")
        if stop_pending0:
            self.log("[FEED SKIPPED] Initial dispatch held: fresh STOP pending at startup; first tick will stop the loop.")
        elif self._may_dispatch_initial(feed_ok0, fleet0_runs):
            sprint_count = self._attempt_dispatch(sprint_count)
        elif feed_ok0:
            if self.duration_sec <= MIN_SPRINT_REMAINING_SEC:
                self.log(f"[FEED SKIPPED] Initial dispatch held: {self.duration_min}m budget is below the {MIN_SPRINT_REMAINING_SEC // 60}m minimum a sprint needs.")
            else:
                self.log(f"[FEED SKIPPED] Initial dispatch held: {self.in_flight_count(fleet0_runs or [])} prior sprint(s) still in flight (cap {self.max_concurrent}).")

        # Maintenance timers start "now": the preamble already ensured the
        # supervisor, and a t=0 review would fire before any work exists.
        last_review_check = time.time()
        last_supervisor_probe = time.time()
        last_atif_pulse = time.time()

        while True:
            # Check stop condition
            stop_file = self.loop_dir / "STOP"
            if stop_file.exists():
                self.log("[STOP DETECTED] Graceful stop requested by user.")
                self.save_heartbeat("STOPPED")
                end_status = "STOPPED"
                break

            now = now_kst()
            elapsed_sec = (now - self.start_time).total_seconds()
            if elapsed_sec >= self.duration_sec:
                self.log(f"[BUDGET EXHAUSTED] Completed full {self.duration_min}m execution window.")
                self.save_heartbeat("COMPLETED")
                break

            try:
                # 2. Maintain auto-approver
                ensure_auto_approve_sentinel()

                # 3. Check Devin Runs & Fleet Pulse. A failed probe (None) must
                # not resolve in-flight sprints nor open the feed slot.
                fleet = get_fleet_status()
                if fleet is None:
                    self.log(f"[TICK {round(elapsed_sec/60.0, 1)}m / {self.duration_min}m] STATUS PROBE FAILED | Pending: {sorted(self.pending_sprints)} | Sprints Completed: {len(self.sprints_done)}")
                    self.save_heartbeat("RUNNING", {"statusProbe": "FAILED", "currentSprint": sprint_count})
                    time.sleep(DEFAULT_TICK_SEC)
                    continue
                runs = fleet["runs"]
                running_count = len([r for r in runs if is_run_active(r)])
                my_active = self.my_active_runs(runs)

                # 3a. Adopt newly observed my-brief runs, then resolve
                # in-flight sprint lifecycles: a dispatched sprint is
                # counted done only after it was observed running and then
                # vanished (or after the spawn grace elapsed without ever
                # appearing). Adoption must run every tick — a sprint
                # dispatched moments before a restart can materialize
                # afterwards; without adoption it holds a cap slot yet its
                # outcome is never resolved or recorded.
                self._rebuild_pending(runs)
                self._tick_pending(runs)

                # 3b. Dispatcher and host guards hold new sprints while current runs drain.
                guard_ok, guard_reason = resource_guard(fleet)
                if guard_reason != self.last_guard_reason:
                    self.last_guard_reason = guard_reason
                    if not guard_ok:
                        self.log(f"[RESOURCE GUARD] Dispatch cooldown engaged: {guard_reason}")
                    else:
                        self.log("[RESOURCE GUARD] Cooldown cleared: resources back in bounds.")

                self.log(f"[TICK {round(elapsed_sec/60.0, 1)}m / {self.duration_min}m] Fleet Active: {running_count} | My Sprint Active: {len(my_active)} | Pending: {sorted(self.pending_sprints)} | Sprints Completed: {len(self.sprints_done)} | Guard: {guard_reason}")

                # 4. Continuous Feed: up to max_concurrent sprints in flight
                # (restart-safe union of pending + observed-active), one
                # launch per gap window, halted after repeated launch refusals.
                if (self.in_flight_count(runs) < self.max_concurrent
                        and guard_ok
                        and (self.duration_sec - elapsed_sec > MIN_SPRINT_REMAINING_SEC)  # at least 15m remaining
                        and sprint_count < MAX_SPRINTS
                        and self.consec_dispatch_failures < MAX_CONSEC_DISPATCH_FAILURES
                        and (time.time() - self.last_dispatch_ts) >= MIN_SPRINT_GAP_SEC):
                    sprint_count = self._attempt_dispatch(sprint_count)

                # 5. Periodic maintenance — each piece on its declared
                # cadence. The Codex review is additionally gated on real
                # activity so idle intervals burn no paid dispatch.
                if time.time() - last_supervisor_probe > SUPERVISOR_PROBE_INTERVAL_SEC:
                    last_supervisor_probe = time.time()
                    ensure_supervisor_daemon(self.loop_dir)
                if time.time() - last_atif_pulse > ATIF_PULSE_INTERVAL_SEC:
                    last_atif_pulse = time.time()
                    if capture_atif_pulse(self.loop_dir):
                        self.log("[ATIF PULSE] Fleet trajectory snapshot written.")
                    else:
                        self.log("[ATIF PULSE] Snapshot skipped (probe failed or no runs).")
                if guard_ok and time.time() - last_review_check > SOL_REVIEW_INTERVAL_SEC:
                    last_review_check = time.time()
                    previous_review_marker = self._last_review_marker
                    if self._review_due(sprint_count):
                        self.log("[CODEX SOL 6.2 REVIEW] Triggering cross-agent architecture check...")
                        admitted = trigger_sol61_review(f"Sprint-{sprint_count}", self.files or ["scripts/devin_3h_max_loop.py"],
                                                        "Periodic automated diff integrity scan", self.loop_dir)
                        if admitted is False:
                            self._last_review_marker = previous_review_marker
                            last_review_check = 0
                    else:
                        self.log("[CODEX SOL 6.2 REVIEW] Skipped: no new sprint/dispatch activity since last review.")

                # 6. Update Heartbeat
                self.save_heartbeat("RUNNING", {
                    "runningDevinCount": running_count,
                    "currentSprint": sprint_count,
                    "consecDispatchFailures": self.consec_dispatch_failures,
                    "dispatchFailures": self.dispatch_failures,
                    "sprintFailures": self.sprint_failures,
                    "dispatchRefusals": self.dispatch_refusals,
                    "pendingSprints": sorted(self.pending_sprints),
                    "resolvedSprints": len(self._resolved_idxs),
                    "maxConcurrentSprints": self.max_concurrent,
                    "resourceGuard": guard_reason,
                    "tickErrors": self.tick_errors,
                })

                time.sleep(DEFAULT_TICK_SEC)
                self.consec_tick_errors = 0
            except Exception as e:
                # One bad tick must not abort a 180-minute unattended loop:
                # log it, heartbeat it, and continue. Only a permanently
                # wedged tick (breaker) ends the loop via the error path.
                self.tick_errors += 1
                self.consec_tick_errors += 1
                self.log(f"[TICK ERROR] {type(e).__name__}: {e} ({self.consec_tick_errors} consecutive); loop survives.")
                self.save_heartbeat("RUNNING", {
                    "tickErrors": self.tick_errors,
                    "consecTickErrors": self.consec_tick_errors,
                    "lastTickError": f"{type(e).__name__}: {e}"[:200],
                })
                if self.consec_tick_errors >= MAX_CONSEC_TICK_ERRORS:
                    self.log(f"[TICK ERROR BREAKER] {self.consec_tick_errors} consecutive tick faults; ending loop.")
                    self.save_heartbeat("ERROR")
                    end_status = "ERROR"
                    break
                time.sleep(DEFAULT_TICK_SEC)

        self.log(f"🏁 [3-HOUR LOOP FINISHED] Loop {self.loop_id} ended gracefully.")
        self.generate_final_report(end_status)
        # A finished loop must not keep a live-looking PID record: OS PID
        # reuse would make `status` report a dead loop as alive.
        try:
            (self.loop_dir / "LOOP.pid").unlink()
        except OSError:
            pass
        release_loop_ownership(self.loop_dir)
        # Truthful exit: a breaker-killed loop is an ERROR run, not success.
        return 1 if end_status == "ERROR" else 0

    def generate_final_report(self, end_status: str = "COMPLETED") -> None:
        report_file = DATA_DIR / f"devin-3h-loop-{self.loop_id}" / "FINAL_REPORT.md"
        try:
            report_file.parent.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        # Verdict is computed, never asserted: failures and unresolved sprints
        # must be visible instead of a blanket PASS.
        parts = ["TIMEBOX_COMPLETED" if end_status == "COMPLETED"
                 else "STOPPED_BY_USER" if end_status == "STOPPED"
                 else "ERROR_TICK_BREAKER"]
        if self.sprint_failures or self.dispatch_failures:
            parts.append("WITH_FAILURES")
        if self.pending_sprints:
            parts.append("WITH_UNRESOLVED")
        verdict = "_".join(parts)
        content = f"""# 3-Hour Devin SWE-2 MAX Execution Report
- **Loop ID**: {self.loop_id}
- **Loop Tag**: {self.loop_tag}
- **End Status**: {end_status}
- **Topic**: {self.topic}
- **Goal**: {self.goal}
- **Devin Model Pin**: {PINNED_DEVIN_MODEL} (Cognition Unlimited)
- **Codex Model Pin**: {PINNED_CODEX_MODEL} (SOL 6.2 Ultra)
- **Antigravity Status**: Master Conductor (Full Token Saturation)
- **Duration**: {self.duration_min} minutes
- **Max Concurrent Sprints**: {self.max_concurrent}
- **Sprints Executed**: {len(self.sprints_done)} sprints
- **Dispatch Failures**: {self.dispatch_failures}
- **Sprint Failures**: {self.sprint_failures}
- **Dispatch Deferred (backpressure)**: {self.dispatch_refusals}
- **Tick Errors (survived)**: {self.tick_errors}
- **Unresolved At End**: {sorted(self.pending_sprints) or 'none'}
- **Final Verdict**: {verdict}

## Work History & Sprints:
{chr(10).join(f"- {s}" for s in self.sprints_done)}

## Verification:
- Automated Sentinel Auto-Approval: Active
- Cross-Review: Codex SOL 6.2 Ultra Engaged
- Evidence: Stored in `{self.loop_dir}`
"""
        try:
            report_file.write_text(content, encoding="utf-8")
            self.log(f"[REPORT WRITTEN] {report_file}")
        except OSError as e:
            # A failed report write must not kill the loop before the
            # LOOP.pid cleanup in run_loop's exit path runs.
            self.log(f"[REPORT FAILED] {type(e).__name__}: {e}")


def cmd_start(args: argparse.Namespace) -> int:
    # Reject nonsense inputs before claiming a loop_id or spawning: argparse
    # 'required' only means present, and a detached child would otherwise
    # inherit a spec that silently coerces (durationMin=0 -> default) or
    # exits rc=2 while the parent prints success.
    if not str(args.goal or "").strip():
        print("start requires a non-empty --goal")
        return 2
    if args.duration_min < 1:
        print(f"--duration-min must be >= 1 (got {args.duration_min})")
        return 2
    if args.max_concurrent < 1:
        print(f"--max-concurrent must be >= 1 (got {args.max_concurrent})")
        return 2
    now_str = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    topic = args.topic or "devin-max-saturation"
    safe_topic = _sanitize_topic(topic)
    loop_id = _next_free_loop_id(safe_topic, now_str)

    raw_files = args.files or []
    files = []
    for item in raw_files:
        files.extend([f.strip() for f in item.split(",") if f.strip()])

    mgr = Devin3HLoopManager(
        loop_id=loop_id,
        goal=args.goal,
        topic=safe_topic,
        files=files,
        duration_min=args.duration_min,
        max_concurrent=args.max_concurrent
    )

    if args.detached:
        # Write a spec file instead of passing the goal through the PowerShell
        # command line; argv via Start-Process corrupts non-ASCII text.
        spec = {
            "loopId": loop_id,
            "goal": args.goal,
            "topic": safe_topic,
            "files": files,
            "durationMin": args.duration_min,
            "maxConcurrent": args.max_concurrent,
        }
        spec_file = mgr.loop_dir / "loop_spec.json"
        spec_file.write_text(json.dumps(spec, ensure_ascii=False, indent=2), encoding="utf-8")

        ps_args = [
            "-B", str(Path(__file__).resolve()),
            "run-internal",
            "--spec-file", str(spec_file),
        ]
        formatted_args = ", ".join(f"'{a}'" for a in ps_args)
        out_log = mgr.loop_dir / "child.stdout.log"
        err_log = mgr.loop_dir / "child.stderr.log"
        pid_file = mgr.loop_dir / "LOOP.pid"
        # -PassThru captures the child PID and stdout/stderr are redirected into
        # the loop dir, so a spawn that dies before run_loop leaves evidence
        # instead of the previous silent INITIALIZED-only heartbeat. The outer
        # powershell's pipes go to DEVNULL: a detached child inherits them and
        # would hold the pipe open, hanging capture_output until timeout.
        ps_cmd = (
            f"$p = Start-Process -FilePath '{sys.executable}' "
            f"-ArgumentList @({formatted_args}) "
            f"-WorkingDirectory '{REPO_ROOT}' -WindowStyle Hidden -PassThru "
            f"-RedirectStandardOutput '{out_log}' -RedirectStandardError '{err_log}'; "
            f"if ($p) {{ Set-Content -Path '{pid_file}' -Value $p.Id -Encoding ascii }}"
        )
        try:
            subprocess.run([POWERSHELL, "-NoProfile", "-Command", ps_cmd],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15)
        except Exception as e:
            print(f"Detached spawn failed {type(e).__name__}: SPAWN_FAILED")
            return 1
        child_pid = ""
        for _ in range(20):  # up to 10s for the pid file to land
            try:
                child_pid = pid_file.read_text(encoding="ascii", errors="replace").strip()
            except OSError:
                child_pid = ""
            if child_pid:
                break
            time.sleep(0.5)

        print(f"🚀 [3-HOUR DEVIN LOOP DETACHED]")
        print(f"• Loop ID    : {loop_id}")
        print(f"• Budget     : {args.duration_min} minutes")
        print(f"• Child PID  : {child_pid or 'SPAWN_FAILED'}")
        print(f"• Telemetry  : var/devin-3h-loop/{loop_id}/HEARTBEAT.json")
        print(f"• Status Cmd : python -B scripts/devin_3h_max_loop.py status {loop_id}")
        return 0 if child_pid else 1
    else:
        return mgr.run_loop()


def cmd_status(args: argparse.Namespace) -> int:
    target = args.loop_id
    if not target or target == "latest":
        # Find latest loop dir, preferring dirs that actually hold a
        # heartbeat: harness/artifact dirs without one would otherwise win
        # the mtime race and make `status` report "No heartbeat file found".
        dirs = sorted([d for d in VAR_DIR.iterdir() if d.is_dir()], key=lambda d: d.stat().st_mtime, reverse=True)
        if not dirs:
            print("No active or past 3-hour loops found.")
            return 0
        loop_dir = next((d for d in dirs if (d / "HEARTBEAT.json").is_file()), dirs[0])
    else:
        loop_dir = VAR_DIR / target
        if not loop_dir.exists():
            print(f"Loop directory not found: {loop_dir}")
            return 1

    hb_file = loop_dir / "HEARTBEAT.json"
    if hb_file.is_file():
        try:
            data = json.loads(hb_file.read_text(encoding="utf-8"))
            # Liveness overlay: LOOP.pid written by the running loop (and by the
            # detached launcher) lets status distinguish live from dead loops.
            pid_file = loop_dir / "LOOP.pid"
            loop_pid = None
            if pid_file.is_file():
                try:
                    loop_pid = int(pid_file.read_text(encoding="utf-8", errors="replace").strip())
                except (ValueError, OSError):
                    loop_pid = None
            data["loopPid"] = loop_pid
            data["loopAlive"] = pid_alive(loop_pid) if loop_pid else None
            # Staleness: a RUNNING heartbeat not refreshed for several ticks
            # means the loop is wedged or dead even without a PID record.
            try:
                updated = dt.datetime.fromisoformat(str(data.get("updatedAt", "")))
                age_sec = (now_kst() - updated).total_seconds()
                data["heartbeatAgeSec"] = round(age_sec, 1)
                data["stale"] = bool(
                    data.get("status") in ("RUNNING", "INITIALIZED") and age_sec > STALE_TICKS * DEFAULT_TICK_SEC
                )
            except (ValueError, TypeError):
                data["stale"] = None
            print(json.dumps(data, ensure_ascii=False, indent=2))
            return 0
        except Exception as e:
            print(f"Error reading heartbeat: {e}")
            return 1
    else:
        print(f"No heartbeat file found in {loop_dir}")
        return 1


def cmd_stop(args: argparse.Namespace) -> int:
    target = args.loop_id
    if target == "all":
        count, skipped = 0, 0
        for d in VAR_DIR.iterdir():
            if not d.is_dir():
                continue
            if not loop_dir_live(d)[0]:
                skipped += 1
                continue
            try:
                (d / "STOP").write_text("STOP", encoding="utf-8")
                count += 1
            except OSError:
                skipped += 1
        print(f"Sent STOP signal to {count} live loops (skipped {skipped} non-live dirs).")
        return 0
    if target == "latest":
        dirs = sorted([d for d in VAR_DIR.iterdir() if d.is_dir()],
                      key=lambda d: d.stat().st_mtime, reverse=True)
        loop_dir = next((d for d in dirs if loop_dir_live(d)[0]), None)
        if loop_dir is None:
            print("No live loops found.")
            return 0
        target = loop_dir.name
    else:
        loop_dir = VAR_DIR / target
        if not loop_dir.exists():
            print(f"Loop not found: {target}")
            return 1
    live, reason = loop_dir_live(loop_dir)
    if not live:
        print(f"Loop {target} is not live ({reason}); no STOP written.")
        return 0
    try:
        (loop_dir / "STOP").write_text("STOP", encoding="utf-8")
    except OSError as e:
        print(f"Failed to write STOP for loop {target}: {e}")
        return 1
    print(f"Sent STOP signal to loop {target}.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="3-Hour Devin SWE-2 MAX Multi-Agent Saturation Loop")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_start = sub.add_parser("start", help="Start a 3-hour saturation loop")
    p_start.add_argument("--goal", required=True, help="High-level goal or problem statement")
    p_start.add_argument("--topic", default="devin-max", help="Topic slug")
    p_start.add_argument("--files", nargs="*", help="Target files to edit or verify")
    p_start.add_argument("--duration-min", type=int, default=DEFAULT_DURATION_MIN,
                         help=f"Duration in minutes (default: {DEFAULT_DURATION_MIN})")
    p_start.add_argument("--max-concurrent", type=int, default=DEFAULT_MAX_CONCURRENT,
                         help=f"Max in-flight sprints for this loop (default: {DEFAULT_MAX_CONCURRENT}, cap: {LOOP_MAX_CONCURRENT_CAP})")
    p_start.add_argument("--detached", action="store_true", default=True, help="Run as detached background process (default: True)")
    p_start.add_argument("--foreground", dest="detached", action="store_false", help="Run in foreground")

    p_run = sub.add_parser("run-internal", help="Internal loop runner")
    p_run.add_argument("--spec-file", help="JSON spec written by `start --detached`")
    p_run.add_argument("--loop-id")
    p_run.add_argument("--goal")
    p_run.add_argument("--topic")
    p_run.add_argument("--files", nargs="*")
    p_run.add_argument("--duration-min", type=int, default=None)
    p_run.add_argument("--max-concurrent", type=int, default=None)

    p_stat = sub.add_parser("status", help="Check status of a loop")
    p_stat.add_argument("loop_id", nargs="?", default="latest")

    p_stop = sub.add_parser("stop", help="Stop a loop")
    p_stop.add_argument("loop_id", nargs="?", default="latest",
                        help="'latest' (default, newest loop only), 'all', or a loop_id")

    args = parser.parse_args()

    if args.cmd == "start":
        return cmd_start(args)
    elif args.cmd == "run-internal":
        spec: Dict[str, Any] = {}
        if args.spec_file:
            try:
                spec = json.loads(Path(args.spec_file).read_text(encoding="utf-8"))
            except Exception as e:
                print(f"Failed to read spec file {args.spec_file}: {e}")
                return 2
        loop_id = args.loop_id or spec.get("loopId")
        goal = args.goal or spec.get("goal")
        topic = args.topic or spec.get("topic")
        # First non-None wins, then validate: an explicit 0 must reach the
        # <1 checks below, not be coerced to the default by falsy `or`
        # chaining (run-internal --duration-min 0 silently ran 60m before).
        duration_min = args.duration_min if args.duration_min is not None else spec.get("durationMin")
        if duration_min is None:
            duration_min = DEFAULT_DURATION_MIN
        max_concurrent = args.max_concurrent if args.max_concurrent is not None else spec.get("maxConcurrent")
        if max_concurrent is None:
            max_concurrent = DEFAULT_MAX_CONCURRENT
        raw_files = args.files if args.files else spec.get("files", [])
        if not (loop_id and goal and topic):
            print("run-internal requires --spec-file or --loop-id/--goal/--topic")
            return 2
        try:
            # Type gate BEFORE any filesystem touch: a wrong-typed spec field
            # used to crash here with an uncaught TypeError (p5 residual), and
            # the detached parent had already printed a live Child PID.
            loop_id = _spec_scalar_str(loop_id, "loopId")
            goal = _spec_scalar_str(goal, "goal")
            topic = _spec_scalar_str(topic, "topic")
            duration_min = _spec_int(duration_min, "durationMin")
            max_concurrent = _spec_int(max_concurrent, "maxConcurrent")
        except ValueError as e:
            print(f"run-internal rejected spec: {e}")
            return 2
        if duration_min < 1:
            print(f"run-internal requires --duration-min >= 1 (got {duration_min})")
            return 2
        if max_concurrent < 1:
            print(f"run-internal requires --max-concurrent >= 1 (got {max_concurrent})")
            return 2
        owner_pid = loop_dir_owner_alive(loop_id)
        if owner_pid is not None and owner_pid != os.getpid():
            print(f"run-internal refused: loop {loop_id} is already owned by live PID {owner_pid}")
            return 2
        # Atomic ownership claim: the pid probe above is check-then-act,
        # so two racing launches could both pass it before either writes
        # LOOP.pid. The byte-range lock closes that window; a refused
        # claim exits before the manager writes a single byte.
        claimed, claim_reason = claim_loop_ownership(VAR_DIR / loop_id)
        if not claimed:
            print(f"run-internal refused: loop {loop_id} {claim_reason}")
            return 2
        files = []
        for item in _spec_files(raw_files):
            files.extend([f.strip() for f in str(item).split(",") if f.strip()])
        mgr = Devin3HLoopManager(
            loop_id=loop_id,
            goal=goal,
            topic=topic,
            files=files,
            duration_min=duration_min,
            max_concurrent=max_concurrent
        )
        try:
            return mgr.run_loop()
        finally:
            # Orderly exit releases the claim (a kill/crash lets the OS do
            # it); either way the next owner can restart the loop dir.
            # VAR_DIR / loop_id, not mgr.loop_dir: release must work even
            # when the manager object is incomplete.
            release_loop_ownership(VAR_DIR / loop_id)
    elif args.cmd == "status":
        return cmd_status(args)
    elif args.cmd == "stop":
        return cmd_stop(args)

    return 0


if __name__ == "__main__":
    sys.exit(main())
