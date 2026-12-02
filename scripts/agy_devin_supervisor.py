#!/usr/bin/env python3
"""agy_devin_supervisor.py — Antigravity Devin Autonomous Circumstance Supervisor & Fleet Sentinel.

Watches Devin's live circumstances and manages the execution lifecycle,
reaps dead/interrupted locks, detects stalls/hot-loops, enforces the
401/403/429 STOP_NO_RETRY guard, audits post-run verification, and
prepares replaces=<run_id> compressed continuation lineage for degraded runs.

Commands:
  pulse        Fast tabular overview of active runs, circumstances, and blocker signals (<25 lines)
  manage       Reap dead locks and audit fleet state
  watch        Actively supervise a Devin run live until completion, reporting real-time progress
  unblock      Scan Devin processes and auto-approve pending console prompts (trust / command approval)
  reap         Reap dead locks, orphan singletons, and zombie processes
  daemon       Run a background management loop (checks every N seconds)
"""
from __future__ import annotations

import argparse
import datetime as dt
import importlib.util
import json
import os
from functools import lru_cache
from pathlib import Path
import subprocess
import sys
import time
from typing import Any, Dict, List, Optional, Tuple

# Ensure standard UTF-8 stream
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, OSError):
    pass

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "scripts"
DATA_DIR = REPO_ROOT / "data" / "agent-handoff"
LOGS_DIR = DATA_DIR / "devin-supervisor"
DEFAULT_DISPATCH_DIR = Path(r"C:\Users\nninn\grokbot-tools\devin-dispatch")
DEFAULT_LOCKS_DIR = DEFAULT_DISPATCH_DIR / "locks"
DEFAULT_RUNS_DIR = DEFAULT_DISPATCH_DIR / "runs"
DEVIN_RUNNER = SCRIPTS_DIR / "devin_runner.py"
ATIF_TELEMETRY = SCRIPTS_DIR / "devin_atif_telemetry.py"
CONSOLE_APPROVE_PS1 = SCRIPTS_DIR / "devin_console_auto_approve.ps1"

LOGS_DIR.mkdir(parents=True, exist_ok=True)
SUPERVISOR_LOG = LOGS_DIR / "supervisor.log"


@lru_cache(maxsize=1)
def _approval_reader():
    """Load only the existing passive observer API, never its status/tick path."""
    path = DEFAULT_DISPATCH_DIR.parent / "devin-sub" / "devin_sub.py"
    spec = importlib.util.spec_from_file_location("agy_native_approval_reader", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.run_approvals


@lru_cache(maxsize=1)
def _fleet_rebalancer():
    """Lazy-load ATIF fleet triage (evaluate_worker_health / build_replacement_spec)."""
    if str(SCRIPTS_DIR) not in sys.path:
        sys.path.insert(0, str(SCRIPTS_DIR))
    import devin_fleet_rebalancer

    return devin_fleet_rebalancer


def _has_current_approval(run_dir: Path, pid: int, runs_root: Optional[Path] = None) -> bool:
    try:
        root = (runs_root or DEFAULT_RUNS_DIR).resolve()
        if not run_dir.is_absolute() or run_dir.resolve() == root or not run_dir.resolve().is_relative_to(root):
            return False
        # Refuse reparse traversal before the reader opens any run artifact.
        for relative in ("meta.json", "acp-events.jsonl", "runner-summary.json", "stdout.txt",
                         "runner-output/run.json", "runner-output/command.live.log", "runner-output/command.log"):
            candidate = run_dir / relative
            for part in (candidate, *candidate.parents):
                if part.is_symlink() or (part.exists() and getattr(part.stat(), "st_file_attributes", 0) & 0x400):
                    return False
        meta = json.loads((run_dir / "meta.json").read_text(encoding="utf-8-sig"))
        if meta.get("pid") != pid or Path(meta.get("runDir", "")).resolve() != run_dir.resolve():
            return False
        observed = _approval_reader()({"runDir": str(run_dir)})
        return observed.get("status") in {"OBSERVED", "TERMINAL_MENU"} and observed.get("observedPendingRequests", 0) > 0
    except (OSError, ValueError, TypeError, KeyError, ImportError, AttributeError):
        return False


def log_event(message: str) -> None:
    """Appends a timestamped line to supervisor.log."""
    now_str = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{now_str}] {message}\n"
    try:
        with open(SUPERVISOR_LOG, "a", encoding="utf-8", errors="replace") as f:
            f.write(line)
    except Exception:
        pass


class DevinCircumstance:
    """Represents the rich runtime circumstance of a Devin execution."""

    def __init__(self, run_dir: Path, lock_file: Optional[Path] = None, runs_root: Optional[Path] = None):
        self.run_dir = run_dir
        self.runs_root = runs_root or DEFAULT_RUNS_DIR
        self.lock_file = lock_file
        self.name = run_dir.name
        self.brief_name = "unknown"
        self.pid: Optional[int] = None
        self.is_alive = False
        self.status = "unknown"
        self.exit_code: Optional[int] = None
        self.started_at: Optional[str] = None
        self.elapsed_min = 0.0
        self.total_steps = 0
        self.last_step_time: Optional[str] = None
        self.idle_sec = 0.0
        self.cache_pct = 0.0
        self.recent_tool = ""
        self.circumstance_code = "UNKNOWN"
        self.circumstance_desc = ""
        self.verdict = ""
        self.has_stalled = False
        self.has_hot_loop = False
        self.is_prompt_blocked = False
        self.is_terminal = False
        self.run_id = run_dir.name
        self.reason = ""
        self.accepted = False
        self.acceptance_status = ""
        self.atif_signals: List[str] = []
        self.health_action = ""
        self.health_reason = ""
        self.stop_no_retry = False
        self.continuation: Optional[Dict[str, Any]] = None
        self._atif_telemetry: Optional[Dict[str, Any]] = None

        self._evaluate()

    def _evaluate(self) -> None:
        now_utc = dt.datetime.now(dt.timezone.utc)

        # 1. Read meta.json
        meta_file = self.run_dir / "meta.json"
        if meta_file.is_file():
            try:
                meta = json.loads(meta_file.read_text(encoding="utf-8-sig", errors="ignore"))
                self.brief_name = Path(meta.get("brief", "")).name or "unknown"
                self.started_at = meta.get("startedAt")
                self.pid = meta.get("pid")
                self.run_id = str(meta.get("run_id") or meta.get("runId") or self.run_id)
            except Exception:
                pass

        # 2. Read runner-output/run.json or runner-summary.json
        rj_file = self.run_dir / "runner-output" / "run.json"
        rs_file = self.run_dir / "runner-summary.json"
        if rj_file.is_file():
            try:
                rd = json.loads(rj_file.read_text(encoding="utf-8-sig", errors="ignore"))
                self.status = rd.get("status", self.status)
                self.exit_code = rd.get("exitCode", rd.get("nativeExitCode"))
                self.reason = self._reason_text(rd) or self.reason
                if rd.get("accepted") is not None:
                    self.accepted = bool(rd.get("accepted"))
                self.acceptance_status = str(rd.get("acceptanceStatus") or self.acceptance_status)
                if not self.pid:
                    self.pid = rd.get("pid") or rd.get("launchObservation", {}).get("pid")
                if rd.get("processExit", {}).get("confirmed") or self.status in (
                    "interrupted", "passed", "failed", "timed_out", "completed", "cancelled"
                ):
                    self.is_terminal = True
            except Exception:
                pass
        elif rs_file.is_file():
            try:
                rs = json.loads(rs_file.read_text(encoding="utf-8-sig", errors="ignore"))
                self.status = rs.get("status", self.status)
                self.exit_code = rs.get("exitCode")
                self.reason = self._reason_text(rs) or self.reason
                if rs.get("accepted") is not None:
                    self.accepted = bool(rs.get("accepted"))
                self.acceptance_status = str(rs.get("acceptanceStatus") or self.acceptance_status)
                if not self.pid:
                    self.pid = rs.get("launchedPid")
                if rs.get("processExit", {}).get("confirmed") or self.status in (
                    "interrupted", "passed", "failed", "timed_out", "completed", "cancelled"
                ):
                    self.is_terminal = True
            except Exception:
                pass

        # 3. Read verdict.txt
        verdict_file = self.run_dir / "verdict.txt"
        if verdict_file.is_file():
            try:
                self.verdict = verdict_file.read_text(encoding="utf-8", errors="ignore").strip()
            except Exception:
                pass

        # 4. Check started_at elapsed time
        if self.started_at:
            try:
                t0 = dt.datetime.fromisoformat(self.started_at.replace("Z", "+00:00"))
                self.elapsed_min = round((now_utc - t0).total_seconds() / 60.0, 1)
            except Exception:
                pass

        # 5. Check PID liveness
        if self.pid and self.pid > 0:
            self.is_alive = self._check_pid_alive(self.pid)

        # 6. Read conversation.export (ATIF telemetry)
        export_file = self.run_dir / "conversation.export"
        if export_file.is_file():
            try:
                mtime = dt.datetime.fromtimestamp(export_file.stat().st_mtime, tz=dt.timezone.utc)
                self.idle_sec = round((now_utc - mtime).total_seconds(), 1)
                content = export_file.read_text(encoding="utf-8", errors="ignore")
                data = json.loads(content)
                steps = data.get("steps", [])
                self.total_steps = len(steps)
                agent_steps = [s for s in steps if s.get("source") == "agent"]

                # Tokens & cache
                final_m = data.get("final_metrics") or {}
                prompt_t = final_m.get("total_prompt_tokens", 0)
                cached_t = final_m.get("total_cached_tokens", 0)
                completion_t = final_m.get("total_completion_tokens", 0)
                if not prompt_t and agent_steps:
                    for s in agent_steps:
                        m = s.get("metrics") or {}
                        prompt_t += m.get("prompt_tokens", 0)
                        cached_t += m.get("cached_tokens", 0)
                        completion_t += m.get("completion_tokens", 0)
                if prompt_t + cached_t > 0:
                    self.cache_pct = round((cached_t / (prompt_t + cached_t)) * 100.0, 1)

                # Recent tools
                recent_tools = []
                for s in agent_steps:
                    for tc in (s.get("tool_calls") or []):
                        fn = tc.get("function_name") or tc.get("function", {}).get("name", "")
                        args = tc.get("arguments") or {}
                        arg_s = ""
                        if isinstance(args, dict):
                            if "skill" in args:
                                arg_s = f":{args['skill']}"
                            elif "file_path" in args:
                                arg_s = f":{Path(args['file_path']).name}"
                            elif "command" in args:
                                arg_s = f":{args['command'][:16]}"
                        recent_tools.append(f"{fn}{arg_s}")
                if recent_tools:
                    self.recent_tool = recent_tools[-1]
                    if len(recent_tools) >= 3 and recent_tools[-1] == recent_tools[-2] == recent_tools[-3]:
                        self.has_hot_loop = True

                if steps:
                    self.last_step_time = steps[-1].get("timestamp")

                if not self.is_terminal and self.is_alive and self.idle_sec > 300.0:
                    self.has_stalled = True

                # Telemetry dict shared with the rebalancer's pollution-signal check
                norm_cache = round(min(100.0, (cached_t / prompt_t) * 100.0), 1) if prompt_t > 0 else 100.0
                self._atif_telemetry = {
                    "ok": True,
                    "total_steps": self.total_steps,
                    "hot_loop_detected": self.has_hot_loop,
                    "idle_seconds": self.idle_sec,
                    "stalled": self.idle_sec > 300.0,
                    "metrics": {
                        "prompt_tokens": prompt_t,
                        "cached_tokens": cached_t,
                        "completion_tokens": completion_t,
                    },
                    "normalized_cache_pct": norm_cache,
                    "recent_tools_tail": recent_tools[-5:],
                    "export_path": str(export_file),
                }
            except Exception:
                pass

        # 7. Check command.live.log if export is not yet written
        if not self.recent_tool:
            live_log = self.run_dir / "runner-output" / "command.live.log"
            if live_log.is_file():
                try:
                    text = live_log.read_text(encoding="utf-8", errors="ignore").strip()
                    if text:
                        # Grab the last sentence or 50 chars
                        sentences = [s.strip() for s in text.split(".") if s.strip()]
                        if sentences:
                            self.recent_tool = f"log:{sentences[-1][:30]}"
                except Exception:
                    pass

        if self.is_alive and not self.is_terminal:
            self.is_prompt_blocked = _has_current_approval(self.run_dir, self.pid, self.runs_root)

        # 8. ATIF-aware health triage: no-retry guard, degradation signals, replaces= lineage
        self._evaluate_health()

        # 9. Synthesize circumstance classification
        if self.stop_no_retry:
            self.circumstance_code = "STOP_NO_RETRY"
            self.circumstance_desc = (
                "401/403/429 or usage-limit stop; auto-retry forbidden "
                f"({self.health_reason or 'stop_no_retry'})"
            )
        elif self.is_terminal or self.status in ("passed", "failed", "interrupted", "timed_out"):
            if self.status == "passed" or self.exit_code == 0:
                self.circumstance_code = "COMPLETED_PASS"
                self.circumstance_desc = f"Passed successfully (exit={self.exit_code}, verdict={self.verdict or 'DONE'})"
            elif self.status == "interrupted":
                self.circumstance_code = "INTERRUPTED"
                self.circumstance_desc = f"Interrupted/Timed out after {self.elapsed_min}m"
            else:
                self.circumstance_code = "COMPLETED_FAIL"
                self.circumstance_desc = f"Failed (exit={self.exit_code}, status={self.status})"
        elif self.is_prompt_blocked:
            self.circumstance_code = "AWAITING_APPROVAL"
            self.circumstance_desc = "Native worker is waiting for a permission decision; no input was sent"
            self.recent_tool = ""  # Keep command previews out of the approval status surface.
        elif self.has_hot_loop:
            self.circumstance_code = "HOT_LOOP"
            sig = f" [{','.join(self.atif_signals)}]" if self.atif_signals else ""
            self.circumstance_desc = f"Hot-loop detected on '{self.recent_tool}' (step {self.total_steps}){sig}"
        elif self.has_stalled:
            self.circumstance_code = "STALLED"
            sig = f" [{','.join(self.atif_signals)}]" if self.atif_signals else ""
            self.circumstance_desc = f"Stalled for {int(self.idle_sec)}s without progress (last tool: {self.recent_tool}){sig}"
        elif self.is_alive and self.health_action in ("COMPACT_AND_RESPAWN", "RECOMMEND_COMPACT_REPLACE"):
            self.circumstance_code = "DEGRADED"
            self.circumstance_desc = (
                f"ATIF degradation [{','.join(self.atif_signals)}] -> {self.health_action} "
                f"(replaces={self.run_id})"
            )
        elif self.is_alive:
            self.circumstance_code = "RUNNING_ACTIVE"
            self.circumstance_desc = f"Active step {self.total_steps} ({self.recent_tool or 'working'}, cache={self.cache_pct}%)"
        else:
            self.circumstance_code = "DEAD_ORPHAN"
            self.circumstance_desc = f"PID {self.pid} is not alive, but not marked terminal"
            if self.health_action == "COMPACT_AND_RESPAWN":
                self.circumstance_desc += f" | triage: compact+respawn replaces={self.run_id}"

    @staticmethod
    def _reason_text(data: Dict[str, Any]) -> str:
        """Flatten reason/status-code fields used by the 401/403/429 no-retry guard."""
        if not isinstance(data, dict):
            return ""
        for key in ("reason", "stopReason", "exitReason", "failureReason", "error"):
            val = data.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
            if isinstance(val, dict):
                return str(val)
            if isinstance(val, (int, float)) and not isinstance(val, bool) and val:
                return str(int(val))
        for key in ("statusCode", "httpStatus", "code"):
            if data.get(key) in (401, 403, 429):
                return str(data[key])
        return ""

    def _mapped_fleet_state(self) -> str:
        """Map local run status to the rebalancer's fleet-state vocabulary."""
        if self.is_terminal or self.status in (
            "passed", "failed", "interrupted", "timed_out", "completed", "cancelled"
        ):
            if self.status in ("passed", "completed") or self.exit_code == 0:
                return "DONE"
            if self.status == "cancelled":
                return "CANCELLED"
            if self.status in ("interrupted", "timed_out"):
                return "STOPPED"
            return "FAILED"
        if self.is_alive:
            return "RUNNING"
        return "EXITED_UNVERIFIED"

    def _evaluate_health(self) -> None:
        """Triage this run via devin_fleet_rebalancer: STOP_NO_RETRY for 401/403/429,
        ATIF degradation signals, and a replaces=<run_id> continuation spec."""
        state = self._mapped_fleet_state()
        status_row = {
            "run_id": self.run_id,
            "state": state,
            "pid": self.pid,
            "reason": self.reason or self.verdict,
            "verdict": self.verdict,
            "accepted": self.accepted,
            "acceptanceStatus": self.acceptance_status,
            "exitCode": self.exit_code,
            "runDir": str(self.run_dir),
        }
        worker = {
            "worker": self.brief_name if self.brief_name != "unknown" else self.name,
            "run_id": self.run_id,
            "state": state,
            "pid": self.pid,
            "reason": status_row["reason"],
            "accepted": self.accepted,
        }
        try:
            rebalancer = _fleet_rebalancer()
            health = rebalancer.evaluate_worker_health(
                worker, status_row, self._atif_telemetry,
                pid_alive_fn=lambda _pid: self.is_alive,
            )
        except Exception:
            return
        if not isinstance(health, dict):
            return
        self.health_action = str(health.get("action") or "")
        self.health_reason = str(health.get("reason") or "")
        self.atif_signals = [str(s) for s in (health.get("signals") or [])]
        self.stop_no_retry = self.health_action == "STOP_NO_RETRY"
        if self.health_action in ("COMPACT_AND_RESPAWN", "RECOMMEND_COMPACT_REPLACE"):
            try:
                spec_status = {
                    k: v for k, v in status_row.items()
                    if k not in ("runDir", "devin_run_dir", "run_dir")
                }
                self.continuation = rebalancer.build_replacement_spec(
                    worker, spec_status, health, self._atif_telemetry,
                    plan_worker={
                        "goal": f"Continue remaining acceptance items for {self.name} cleanly.",
                        "allowed_paths": [],
                        "acceptance": [f"verify continuation of {self.run_id} -> exit 0"],
                    },
                )
            except Exception:
                self.continuation = None

    @staticmethod
    def _check_pid_alive(pid: int) -> bool:
        if pid <= 0:
            return False
        try:
            import ctypes
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            STILL_ACTIVE = 259
            h = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
            if not h:
                return False
            ec = ctypes.c_ulong()
            ret = ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(ec))
            ctypes.windll.kernel32.CloseHandle(h)
            return bool(ret and ec.value == STILL_ACTIVE)
        except Exception:
            return False


class DevinSupervisor:
    """Antigravity Devin Autonomous Management & Supervision Engine."""

    def __init__(self):
        self.runs_dir = DEFAULT_RUNS_DIR
        self.locks_dir = DEFAULT_LOCKS_DIR

    def get_fleet_circumstances(self) -> List[DevinCircumstance]:
        """Collects DevinCircumstance for all active locks and recent runs."""
        circumstances: List[DevinCircumstance] = []
        seen_dirs = set()

        # 1. From active lock files
        if self.locks_dir.is_dir():
            for lk in sorted(self.locks_dir.glob("*.json")):
                if lk.name.startswith("_"):
                    continue
                try:
                    data = json.loads(lk.read_text(encoding="utf-8-sig", errors="ignore"))
                    run_dir_str = data.get("runDir")
                    if run_dir_str and os.path.isdir(run_dir_str):
                        r_path = Path(run_dir_str)
                        c = DevinCircumstance(r_path, lock_file=lk, runs_root=self.runs_dir)
                        circumstances.append(c)
                        seen_dirs.add(str(r_path.resolve()))
                except Exception:
                    pass

        # 2. Add recent runs not already covered by locks (up to last 10)
        if self.runs_dir.is_dir():
            recent_runs = sorted(
                [p for p in self.runs_dir.glob("*") if p.is_dir() and not p.name.startswith("_")],
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
            for r in recent_runs[:8]:
                if str(r.resolve()) not in seen_dirs:
                    c = DevinCircumstance(r, runs_root=self.runs_dir)
                    circumstances.append(c)
                    seen_dirs.add(str(r.resolve()))

        return circumstances

    def reap_stale_and_dead_locks(self, force: bool = True) -> int:
        """Invokes devin_runner reap to safely archive dead/interrupted locks."""
        cmd = [sys.executable, "-B", str(DEVIN_RUNNER), "reap"]
        if force:
            cmd.append("--force")
        proc = subprocess.run(cmd, cwd=str(REPO_ROOT), capture_output=True, text=True, check=False)
        output = proc.stdout.strip()
        if "Successfully archived" in output or "Removed stale singleton" in output:
            log_event(f"Reaped stale/dead locks: {output.splitlines()[-1]}")
        return proc.returncode

    def unblock_console_prompts(self) -> int:
        """Runs devin_console_auto_approve.ps1 for 1 loop to instantly approve pending prompts."""
        if not CONSOLE_APPROVE_PS1.is_file():
            return 0
        cmd = [
            "powershell",
            "-NoProfile",
            "-ExecutionPolicy", "Bypass",
            "-File", str(CONSOLE_APPROVE_PS1),
            "-IntervalSec", "1",
            "-MaxLoops", "1",
        ]
        try:
            proc = subprocess.run(cmd, cwd=str(REPO_ROOT), capture_output=True, text=True, timeout=10, check=False)
            out = proc.stdout.strip()
            if "Detected Directory Trust prompt" in out or "Detected Command Approval prompt" in out:
                log_event(f"Unblocked console prompt: {out}")
                print(f"[UNBLOCKED] {out}")
            return proc.returncode
        except Exception as e:
            log_event(f"Error unblocking console prompts: {e}")
            return 1

    def ensure_auto_approve_daemon(self) -> bool:
        """Checks if a console auto-approve watcher is running; spawns one if absent."""
        try:
            # Check if powershell running with devin_console_auto_approve in cmdline
            ps_cmd = 'Get-CimInstance Win32_Process -Filter "Name = \'powershell.exe\'" | Select-Object -ExpandProperty CommandLine'
            proc = subprocess.run(["powershell", "-NoProfile", "-Command", ps_cmd], capture_output=True, text=True, check=False)
            if "devin_console_auto_approve.ps1" in proc.stdout:
                return True

            # Launch background watcher detached via native Windows creation flags
            CREATE_NO_WINDOW = 0x08000000
            DETACHED_PROCESS = 0x00000008
            flags = CREATE_NO_WINDOW | DETACHED_PROCESS

            args = [
                "powershell.exe",
                "-NoProfile",
                "-ExecutionPolicy", "Bypass",
                "-File", str(CONSOLE_APPROVE_PS1),
                "-IntervalSec", "2",
                "-MaxLoops", "3600",
            ]
            subprocess.Popen(args, creationflags=flags, close_fds=True)
            log_event("Started background Devin Console Auto-Approve Daemon (2 hours)")
            print("[SUPERVISOR] Background Devin Console Auto-Approve Daemon spawned.")
            return True
        except Exception as e:
            log_event(f"Failed to ensure auto-approve daemon: {e}")
            return False

    def perform_management_pass(self) -> Dict[str, Any]:
        """Reap dead locks and report fleet state without answering approval requests."""
        self.reap_stale_and_dead_locks(force=True)

        circumstances = self.get_fleet_circumstances()
        active = [c for c in circumstances if c.circumstance_code in ("RUNNING_ACTIVE", "STALLED", "HOT_LOOP", "AWAITING_APPROVAL", "DEGRADED")]
        stalled = [c for c in circumstances if c.circumstance_code == "STALLED"]
        hot_loops = [c for c in circumstances if c.circumstance_code == "HOT_LOOP"]
        stop_no_retry = [c for c in circumstances if c.circumstance_code == "STOP_NO_RETRY"]
        degraded = [c for c in circumstances if c.circumstance_code == "DEGRADED"]
        completed = [c for c in circumstances if c.circumstance_code.startswith("COMPLETED_")]

        result = {
            "timestamp": dt.datetime.now().isoformat(),
            "total_tracked": len(circumstances),
            "active_count": len(active),
            "stalled_count": len(stalled),
            "hot_loop_count": len(hot_loops),
            "stop_no_retry_count": len(stop_no_retry),
            "degraded_count": len(degraded),
            "completed_count": len(completed),
            "circumstances": [
                {
                    "run": c.name,
                    "brief": c.brief_name,
                    "code": c.circumstance_code,
                    "desc": c.circumstance_desc,
                    "steps": c.total_steps,
                    "elapsed_min": c.elapsed_min,
                    "signals": c.atif_signals,
                    "health": c.health_action,
                    "replaces": (c.continuation or {}).get("replaces"),
                    "continuation": c.continuation,
                }
                for c in circumstances
            ],
        }
        log_event(
            f"Management pass: {len(active)} active, {len(stalled)} stalled, "
            f"{len(hot_loops)} hot-loops, {len(stop_no_retry)} stop-no-retry, {len(degraded)} degraded"
        )
        return result

    def watch_run(self, target: str, timeout_sec: int = 1200, poll_sec: int = 5) -> int:
        """Actively supervises a specific Devin run live until completion or timeout."""
        print(f"=== Antigravity Devin Supervisor: Watching target '{target}' ===")
        t0 = time.time()
        last_step = -1
        last_desc = ""

        while time.time() - t0 < timeout_sec:
            circumstances = self.get_fleet_circumstances()
            target_c: Optional[DevinCircumstance] = None
            for c in circumstances:
                if (
                    target.lower() in c.name.lower()
                    or target.lower() in c.brief_name.lower()
                    or (c.pid and str(c.pid) == target.strip())
                ):
                    target_c = c
                    break

            if not target_c:
                elapsed = int(time.time() - t0)
                print(f"[{elapsed}s] Waiting for run directory / locks matching '{target}' to initialize...")
                time.sleep(poll_sec)
                continue

            # Check if progress or state changed
            if target_c.total_steps != last_step or target_c.circumstance_desc != last_desc:
                last_step = target_c.total_steps
                last_desc = target_c.circumstance_desc
                elapsed = int(time.time() - t0)
                ts = dt.datetime.now().strftime("%H:%M:%S")
                print(
                    f"[{ts} +{elapsed}s] Step {target_c.total_steps:02d} | "
                    f"[{target_c.circumstance_code}] {target_c.circumstance_desc}"
                )

            # Check for terminal state
            if target_c.is_terminal or target_c.circumstance_code.startswith("COMPLETED_") or target_c.circumstance_code in ("INTERRUPTED", "STOP_NO_RETRY"):
                print(f"\n[SUPERVISOR VERDICT] Run finalized: {target_c.circumstance_code}")
                print(f"  Brief: {target_c.brief_name}")
                print(f"  Run Dir: {target_c.run_dir}")
                print(f"  Exit Code: {target_c.exit_code} | Verdict: {target_c.verdict or 'N/A'}")
                print(f"  Total Steps: {target_c.total_steps} | Cache%: {target_c.cache_pct}% | Elapsed: {target_c.elapsed_min}m")
                if target_c.circumstance_code == "STOP_NO_RETRY":
                    print("  [NO-RETRY] 401/403/429 or usage-limit failure; auto-retry is forbidden.")

                # Reap dead locks if any left
                self.reap_stale_and_dead_locks(force=True)

                if target_c.circumstance_code == "COMPLETED_PASS":
                    return 0
                return target_c.exit_code or 1

            time.sleep(poll_sec)

        print(f"\n[SUPERVISOR TIMEOUT] Target did not complete within {timeout_sec}s.")
        return 8


def cmd_pulse(supervisor: DevinSupervisor, as_json: bool = False) -> int:
    circumstances = supervisor.get_fleet_circumstances()
    if as_json:
        data = [
            {
                "run": c.name,
                "brief": c.brief_name,
                "pid": c.pid,
                "status": c.status,
                "code": c.circumstance_code,
                "desc": c.circumstance_desc,
                "steps": c.total_steps,
                "cache_pct": c.cache_pct,
                "idle_sec": c.idle_sec,
                "elapsed_min": c.elapsed_min,
                "signals": c.atif_signals,
                "health": c.health_action,
                "continuation": c.continuation,
            }
            for c in circumstances
        ]
        print(json.dumps(data, indent=2, ensure_ascii=False))
        return 0

    print("=== Antigravity Devin Circumstance Pulse ===")
    print(f"{'Run / Brief':<38} | {'Circumstance':<16} | {'Steps':<5} | {'Cache%':<6} | {'Detail / Activity'}")
    print("-" * 105)
    for c in circumstances:
        display_name = c.brief_name if c.brief_name != "unknown" else c.name
        if len(display_name) > 36:
            display_name = display_name[:33] + "..."
        desc = c.circumstance_desc
        if len(desc) > 38:
            desc = desc[:35] + "..."
        print(f"{display_name:<38} | {c.circumstance_code:<16} | {c.total_steps:<5} | {c.cache_pct:<6.1f} | {desc}")

    active_cnt = sum(1 for c in circumstances if c.circumstance_code in ("RUNNING_ACTIVE", "STALLED", "HOT_LOOP", "AWAITING_APPROVAL"))
    print("-" * 105)
    print(f"Total Tracked: {len(circumstances)} | Active: {active_cnt}")
    return 0


def cmd_manage(supervisor: DevinSupervisor) -> int:
    print("=== Antigravity Devin Autonomous Management Pass ===")
    res = supervisor.perform_management_pass()
    print(
        f"[STATUS] Active: {res['active_count']} | Stalled: {res['stalled_count']} | "
        f"Hot-Loops: {res['hot_loop_count']} | Stop-NoRetry: {res['stop_no_retry_count']} | "
        f"Degraded: {res['degraded_count']}"
    )
    if res['circumstances']:
        print("\n[Managed Runs]")
        for item in res['circumstances'][:8]:
            print(f"  - [{item['code']}] {item['brief']} (step {item['steps']}, {item['elapsed_min']}m): {item['desc']}")
    print("\n[RESULT] Dead locks checked and fleet state recorded.")
    return 0


def cmd_watch(supervisor: DevinSupervisor, target: str, timeout: int, poll: int) -> int:
    return supervisor.watch_run(target, timeout_sec=timeout, poll_sec=poll)


def cmd_daemon(supervisor: DevinSupervisor, interval: int) -> int:
    print(f"=== Antigravity Devin Supervisor Daemon Started (Interval: {interval}s) ===")
    try:
        while True:
            supervisor.perform_management_pass()
            time.sleep(interval)
    except KeyboardInterrupt:
        print("\n[DAEMON STOPPED] Received keyboard interrupt.")
        return 0


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Antigravity Devin Autonomous Circumstance Supervisor")
    subparsers = parser.add_subparsers(dest="action", required=True)

    # pulse
    p_pulse = subparsers.add_parser("pulse", help="Instant overview of all Devin runs & circumstances")
    p_pulse.add_argument("--json", action="store_true", help="Output JSON")

    # manage
    subparsers.add_parser("manage", help="Execute one autonomous management pass")

    # watch
    p_watch = subparsers.add_parser("watch", help="Actively watch a specific Devin run until finish")
    p_watch.add_argument("target", help="Run directory name, brief keyword, or PID")
    p_watch.add_argument("--timeout", type=int, default=1200, help="Max seconds to watch (default: 1200)")
    p_watch.add_argument("--poll", type=int, default=5, help="Poll interval in seconds (default: 5)")

    # unblock
    subparsers.add_parser("unblock", help="Scan and auto-approve Devin console prompts")

    # reap
    subparsers.add_parser("reap", help="Reap dead locks and lingering singletons")

    # daemon
    p_daemon = subparsers.add_parser("daemon", help="Run continuous background supervision daemon")
    p_daemon.add_argument("--interval", type=int, default=15, help="Poll interval in seconds (default: 15)")

    args = parser.parse_args(argv)
    supervisor = DevinSupervisor()

    if args.action == "pulse":
        return cmd_pulse(supervisor, as_json=args.json)
    elif args.action == "manage":
        return cmd_manage(supervisor)
    elif args.action == "watch":
        return cmd_watch(supervisor, args.target, timeout=args.timeout, poll=args.poll)
    elif args.action == "unblock":
        supervisor.unblock_console_prompts()
        return 0
    elif args.action == "reap":
        return supervisor.reap_stale_and_dead_locks(force=True)
    elif args.action == "daemon":
        return cmd_daemon(supervisor, interval=args.interval)
    return 1


if __name__ == "__main__":
    sys.exit(main())
