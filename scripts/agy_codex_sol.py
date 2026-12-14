#!/usr/bin/env python3
"""agy_codex_sol.py — Codex SOL 6.2 CLI bridge for managed workers.

Enables Antigravity (agy), subagents, or local scripts to automatically utilize the
OpenAI Codex CLI with model `gpt-6.2-sol` and role-specific reasoning effort.

Features:
  - Auto-resolves canonical bundled codex.exe (%LOCALAPPDATA%\\OpenAI\\Codex\\bin\\*\\codex.exe) or npm PATH
  - Selects effort independently for the SOL architect and verifier roles
  - Non-interactive batch execution via `codex exec`
  - Safe stdin / temporary prompt piping to prevent Windows 32KB argv limit (error 206)
  - Auto-records receipts and artifacts to data/agent-handoff/agy-codex/
  - Subcommands: status, exec, review

Usage:
  python -B scripts/agy_codex_sol.py status
  python -B scripts/agy_codex_sol.py exec "Check if PromptBuilder handles null safe"
  python -B scripts/agy_codex_sol.py review --file "main/java/com/example/lms/service/ChatService.java"
"""
from __future__ import annotations

import argparse
import datetime as dt
import glob
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from typing import Any, Dict, List, Optional, Tuple

REPO_ROOT = Path(__file__).resolve().parents[1]
HANDOFF_ROOT = REPO_ROOT / "data" / "agent-handoff" / "agy-codex"
VAR_DIR = REPO_ROOT / "var" / "agy-codex"

try:
    from scripts import fleet_exec_trace
except ImportError:  # direct `python scripts/agy_codex_sol.py` puts scripts/ on sys.path
    try:
        import fleet_exec_trace
    except ImportError:
        fleet_exec_trace = None

try:
    from scripts.model_successor import codex_home, launch_codex_default
except ImportError:
    from model_successor import codex_home, launch_codex_default

try:
    from scripts.orch.dyn import adaptive_allocator as _dyn_alloc
except ImportError:
    try:
        from orch.dyn import adaptive_allocator as _dyn_alloc
    except ImportError:
        _dyn_alloc = None

DEFAULT_MODEL = "gpt-6.2-sol"
SOL_MODELS = (DEFAULT_MODEL, "gpt-6.1-sol")  # Default stays gpt-6.2-sol; explicit gpt-6.1-sol supported per 2026-12-07 directive
DEFAULT_EFFORT = "ultra"
ALLOWED_EFFORTS = ("low", "medium", "high", "xhigh", "max", "ultra", "auto")
ALLOWED_ROLES = ("sol-architect", "sol-verifier", "general")
ALLOWED_SANDBOXES = ("read-only", "workspace-write")
DEFAULT_TIMEOUT_SEC = 600
PC_CODEX_CAP = 999  # PC-wide concurrent live codex exec threshold (user 2026-11-16/18: effectively unlimited)
ROLLOUT_SEARCH_MAX_FILES = 96
ROLLOUT_READ_MAX_BYTES = 1048576
THREAD_ID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")

ROLE_TOOLS = {
    "sol-architect": ["codex.exec", "design", "code-generation", "refactor"],
    "sol-verifier": ["codex.exec", "review", "verification", "evidence-check"],
    "general": ["codex.exec"],
}


def _creationflags() -> int:
    """CREATE_NO_WINDOW on Windows so spawned codex/ps children open no console window."""
    if os.name == "nt":
        return getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    return 0


def _redact_line(text: str) -> str:
    if fleet_exec_trace is not None:
        return fleet_exec_trace.redact_text(text)
    return text


def _default_sandbox_for_role(role: str) -> str:
    return "read-only" if role == "sol-verifier" else "workspace-write"


def _resolve_codex_effort(
    effort: Optional[str],
    *,
    prompt_text: str = "",
    model: Optional[str] = DEFAULT_MODEL,
    role: str = "general",
    sandbox: str = "workspace-write",
) -> str:
    raw = str(effort or "").strip().lower()
    if not raw:
        raw = "auto" if role in ("sol-architect", "sol-verifier") and model in SOL_MODELS else DEFAULT_EFFORT
    if raw == "auto":
        if _dyn_alloc is not None:
            access = "read-only" if sandbox == "read-only" else "edit"
            selected = _dyn_alloc.select_sol62_reasoning_effort(
                {"goal": prompt_text, "access": access}, role=role,
            )["effort"]
            if model and model != DEFAULT_MODEL:
                supported = _dyn_alloc.read_supported_efforts(model)
                return _dyn_alloc._clamp_effort(selected, supported)
            return selected
        return "high" if role == "sol-verifier" else "medium"
    if _dyn_alloc is not None and model in SOL_MODELS:
        supported = _dyn_alloc.read_supported_efforts(model or DEFAULT_MODEL)
        return _dyn_alloc._clamp_effort(raw, supported)
    return raw


def _emit_fleet_trace(
    fleet_id: Optional[str],
    *,
    run_id: str,
    attempt_id: int,
    role: str,
    requested_model: str,
    actual_model: str,
    effort: str = "",
    selected_tools: List[str],
    fallback_chain: List[str],
    claim_gen: int,
    duration_ms: int,
    outcome: str,
    failure_reason: str = "",
    evidence_ref: str = "",
) -> None:
    """Append one redacted fleet trace record via fleet_exec_trace (fail-soft)."""
    if not fleet_id or fleet_exec_trace is None:
        return
    try:
        fleet_exec_trace.append_trace(
            {
                "run_id": run_id,
                "attempt_id": attempt_id,
                "role": role,
                "requested_model": requested_model,
                "actual_model": actual_model,
                "reasoning_effort": effort,
                "selected_tools": selected_tools,
                "fallback_chain": fallback_chain,
                "claim_gen": claim_gen,
                "duration_ms": duration_ms,
                "outcome": outcome,
                "failure_reason": failure_reason,
                "evidence_ref": evidence_ref,
            },
            fleet_id=fleet_id,
        )
    except Exception:
        pass


def resolve_codex_exe() -> Optional[Path]:
    """Resolves the Codex CLI executable.
    
    Priority:
      1. CODEX_EXE environment variable
      2. Bundled executable in %LOCALAPPDATA%\\OpenAI\\Codex\\bin\\*\\codex.exe (latest write time)
      3. PATH (codex.exe or codex.cmd)
    """
    env_override = os.environ.get("CODEX_EXE")
    if env_override and Path(env_override).is_file():
        return Path(env_override).resolve()

    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        pattern = str(Path(local_app_data) / "OpenAI" / "Codex" / "bin" / "*" / "codex.exe")
        bundled = glob.glob(pattern)
        if bundled:
            # Sort by modification time descending to pick latest bundled version
            bundled_paths = [Path(p) for p in bundled if os.path.isfile(p)]
            if bundled_paths:
                bundled_paths.sort(key=lambda p: p.stat().st_mtime, reverse=True)
                return bundled_paths[0].resolve()

    # Fallback to PATH
    which_codex = shutil.which("codex")
    if which_codex:
        return Path(which_codex).resolve()

    return None


def get_active_codex_count() -> int:
    """Counts live logical 'codex-exec-worker' root trees without spawning PowerShell when Agent Eye is available."""
    try:
        if str(REPO_ROOT) not in sys.path:
            sys.path.insert(0, str(REPO_ROOT))
        from scripts.orch.eye import get_shared_snapshot
        snap = get_shared_snapshot(REPO_ROOT, ttl_ms=3000)
        if snap.get("ok") and isinstance(snap.get("entities"), list):
            return sum(1 for e in snap["entities"] if isinstance(e, dict) and e.get("kind") == "codex-exec-worker")
    except Exception:
        pass
    try:
        if os.name == "nt":
            out = subprocess.check_output(
                [
                    "powershell",
                    "-NoProfile",
                    "-Command",
                    "@(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object { $_.Name -eq 'codex.exe' -and $_.CommandLine -match '(^|\\s)exec(\\s|$)' }).Count",
                ],
                text=True,
                encoding="utf-8",
                creationflags=_creationflags(),
            ).strip()
            return int(out) if out.isdigit() else 0
        return 0
    except Exception:
        return 0


def build_codex_argv(
    codex_exe: Path,
    model: Optional[str] = DEFAULT_MODEL,
    effort: Optional[str] = None,
    output_last_file: Optional[Path] = None,
    profile: Optional[str] = None,
    danger_mode: bool = False,
    ephemeral: bool = False,
    sandbox: str = "workspace-write",
    session_id: Optional[str] = None,
    prompt_hint: str = "",
    role: str = "general",
) -> List[str]:
    """Constructs the non-interactive codex exec or exec resume command line."""
    resolved_effort = _resolve_codex_effort(
        effort, prompt_text=prompt_hint, model=model or DEFAULT_MODEL, role=role, sandbox=sandbox,
    )
    argv = [str(codex_exe)]
    if session_id:
        if profile:
            argv.extend(["-p", profile])
        argv.extend(["exec", "resume"])
    else:
        argv.extend(["exec", "-C", str(REPO_ROOT)])
    argv.extend([
        "--json",
        "-c",
        f'model_reasoning_effort="{resolved_effort}"',
    ])
    if model:
        argv.extend(["-m", model])
    if model in SOL_MODELS:
        from fleet_context_policy import model_aware_compact_limit

        limit = model_aware_compact_limit(model, full_load=True)
        if limit is not None:
            argv.extend(["-c", f"model_auto_compact_token_limit={limit}"])
    if profile and not session_id:
        argv.extend(["-p", profile])
    if ephemeral:
        argv.append("--ephemeral")
    resolved_sandbox = sandbox if sandbox in ALLOWED_SANDBOXES else "workspace-write"
    if danger_mode:
        argv.append("--dangerously-bypass-approvals-and-sandbox")
    elif not session_id:
        argv.extend(["-s", resolved_sandbox])
    else:
        argv.extend(["-c", f'sandbox_mode="{resolved_sandbox}"'])
    if output_last_file:
        argv.extend(["-o", str(output_last_file)])
    if session_id:
        argv.append(str(session_id))
    argv.append("-")  # Read prompt from stdin
    return argv


def _extract_event_ids(events_file: Path) -> tuple[str, str]:
    thread_id, turn_id = "", ""
    if not events_file.is_file():
        return thread_id, turn_id
    for line in events_file.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.strip().startswith("{"):
            continue
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if not isinstance(ev, dict):
            continue
        if ev.get("thread_id") and not thread_id:
            thread_id = str(ev["thread_id"])
        if ev.get("type") in ("turn.started", "turn.completed"):
            turn = ev.get("turn") if isinstance(ev.get("turn"), dict) else {}
            if ev.get("turn_id") or turn.get("id"):
                turn_id = str(ev.get("turn_id") or turn["id"])
    return thread_id, turn_id


def _extract_observed_model(events_file: Path, turn_id: str = "") -> str:
    """Extract only an actually served/observed model identifier from response/completion events."""
    if not events_file.is_file():
        return ""
    served_event_types = {
        "response.completed",
        "turn.completed",
        "response.created",
        "response.output_text.done",
        "agent_message",
        "message",
    }
    best_prio = -1
    best_model = ""
    active_turn = ""
    for line in events_file.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.strip().startswith("{"):
            continue
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if not isinstance(ev, dict):
            continue
        ev_type = str(ev.get("type") or "").strip().lower()
        turn = ev.get("turn") if isinstance(ev.get("turn"), dict) else {}
        resp = ev.get("response") if isinstance(ev.get("response"), dict) else {}
        event_turn = ev.get("turn_id") or turn.get("id") or resp.get("turn_id")
        if ev_type == "turn.started":
            active_turn = event_turn or ""
            best_model, best_prio = "", -1
        if turn_id and (event_turn or active_turn) not in (None, "", turn_id):
            if ev_type == "turn.completed":
                active_turn, best_model, best_prio = "", "", -1
            continue
        if ev_type not in served_event_types:
            continue
        msg = ev.get("msg") if isinstance(ev.get("msg"), dict) else {}
        if ev_type == "message" and (msg.get("role") or ev.get("role")) != "assistant":
            continue
        resp_model = resp.get("model")
        if isinstance(resp_model, str) and resp_model.strip():
            if 2 >= best_prio:
                best_prio = 2
                best_model = resp_model.strip()
            continue
        for candidate in (msg.get("model"), ev.get("model"), ev.get("model_name")):
            if isinstance(candidate, str) and candidate.strip():
                if 1 >= best_prio:
                    best_prio = 1
                    best_model = candidate.strip()
                break
    return best_model


def _turn_failure_detail(ev: Dict[str, Any]) -> str:
    containers = [ev]
    for key in ("error", "msg", "payload", "response"):
        value = ev.get(key)
        if isinstance(value, dict):
            containers.append(value)
        elif key == "error" and isinstance(value, str) and value.strip():
            return value
    for container in containers:
        for key in ("message", "reason", "detail", "error_message", "error"):
            value = container.get(key)
            if isinstance(value, str) and value.strip():
                return value
    return ""


def _normalize_turn_failed_reason(detail: str) -> str:
    text = re.sub(r"\s+", " ", str(detail or "")).strip()
    text = _redact_line(text).strip()
    if len(text) > 180:
        text = text[:177].rstrip() + "..."
    return f"turn_failed: {text}" if text else "turn_failed"


def _extract_unresolved_turn_failed(events_file: Path) -> str:
    """Return a normalized reason when the latest terminal turn event is turn.failed."""
    if not events_file.is_file():
        return ""
    pending: Optional[str] = None
    for line in events_file.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.strip().startswith("{"):
            continue
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if not isinstance(ev, dict):
            continue
        ev_type = str(ev.get("type") or "").strip().lower()
        if ev_type == "turn.failed":
            pending = _normalize_turn_failed_reason(_turn_failure_detail(ev))
        elif ev_type == "turn.completed":
            pending = None
    return pending or ""


def _codex_sessions_root() -> Path:
    override = os.environ.get("AGY_CODEX_SESSIONS_DIR")
    if override:
        return Path(override)
    codex_home = os.environ.get("CODEX_HOME")
    if codex_home:
        return Path(codex_home) / "sessions"
    return Path.home() / ".codex" / "sessions"


def _iter_rollout_files(sessions_root: Path, max_files: int = ROLLOUT_SEARCH_MAX_FILES) -> List[Path]:
    files_out: List[Path] = []
    try:
        if not sessions_root.is_dir():
            return files_out
    except OSError:
        return files_out
    try:
        for current, dirs, files in os.walk(sessions_root):
            dirs[:] = sorted((name for name in dirs if not name.startswith(".")), reverse=True)
            for name in sorted(files, reverse=True):
                if not (name.startswith("rollout-") and name.endswith(".jsonl")):
                    continue
                path = Path(current) / name
                try:
                    if path.is_symlink() or not path.is_file():
                        continue
                except OSError:
                    continue
                files_out.append(path)
                if len(files_out) >= max_files:
                    return files_out
    except OSError:
        pass
    return files_out


def _rollout_meta_matches(path: Path, thread_id: str) -> bool:
    try:
        with path.open("rb") as stream:
            head = stream.read(16384).decode("utf-8", errors="replace")
    except OSError:
        return False
    for line in head.splitlines()[:32]:
        if '"session_meta"' not in line:
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if not isinstance(row, dict) or row.get("type") != "session_meta":
            continue
        payload = row.get("payload") if isinstance(row.get("payload"), dict) else {}
        if payload.get("id") == thread_id or payload.get("thread_id") == thread_id or row.get("thread_id") == thread_id:
            return True
    return False


def _uuid_v7_rollout_dates(thread_id: str) -> List[dt.date]:
    compact = thread_id.replace("-", "")
    if len(compact) != 32 or compact[12] != "7":
        return []
    try:
        epoch_ms = int(compact[:12], 16)
        utc = dt.datetime.fromtimestamp(epoch_ms / 1000, tz=dt.timezone.utc)
    except (OverflowError, OSError, ValueError):
        return []
    days = set()
    for seed in (utc.date(), utc.astimezone().date()):
        for offset in (-1, 0, 1):
            days.add(seed + dt.timedelta(days=offset))
    return sorted(days, reverse=True)


def _find_dated_rollout_file(thread_id: str, sessions_root: Path) -> Optional[Path]:
    for day in _uuid_v7_rollout_dates(thread_id):
        folder = sessions_root / str(day.year) / f"{day.month:02d}" / f"{day.day:02d}"
        try:
            matches = [
                path for path in folder.glob(f"rollout-*{thread_id}.jsonl")
                if path.is_file() and not path.is_symlink()
            ]
        except OSError:
            continue
        if matches:
            return matches[0]
    return None


def _find_rollout_file(thread_id: str, sessions_root: Optional[Path] = None) -> Optional[Path]:
    thread_id = str(thread_id or "").strip()
    if not THREAD_ID_RE.fullmatch(thread_id):
        return None
    root = sessions_root or _codex_sessions_root()
    dated = _find_dated_rollout_file(thread_id, root)
    if dated is not None:
        return dated
    candidates = _iter_rollout_files(root)
    for path in candidates:
        if thread_id in path.name:
            return path
    for path in candidates:
        if _rollout_meta_matches(path, thread_id):
            return path
    return None


def _read_rollout_bounded(path: Path, max_bytes: int = ROLLOUT_READ_MAX_BYTES) -> str:
    try:
        size = path.stat().st_size
        with path.open("rb") as stream:
            if size <= max_bytes:
                return stream.read().decode("utf-8", errors="replace")
            head_budget = (max_bytes * 3) // 4
            head_parts: List[bytes] = []
            head_read = 0
            while head_read < head_budget:
                line = stream.readline(head_budget - head_read)
                if not line:
                    break
                head_parts.append(line)
                head_read += len(line)
            tail_budget = max_bytes - head_budget
            stream.seek(max(0, size - tail_budget))
            tail = stream.read(tail_budget)
        head = b"".join(head_parts)
        return head.decode("utf-8", errors="replace") + "\n" + tail.decode("utf-8", errors="replace")
    except OSError:
        return ""


def _extract_rollout_turn_context_model(thread_id: str, turn_id: str) -> Tuple[str, str]:
    """Return configured model evidence only for the identified receiving turn."""
    if not thread_id or not turn_id:
        return "", ""
    path = _find_rollout_file(thread_id)
    if path is None:
        return "", ""
    model = ""
    for line in _read_rollout_bounded(path).splitlines():
        if '"turn_context"' not in line:
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if not isinstance(row, dict) or row.get("type") != "turn_context":
            continue
        containers = []
        if isinstance(row.get("payload"), dict):
            containers.append(row["payload"])
        if isinstance(row.get("turn_context"), dict):
            containers.append(row["turn_context"])
        containers.append(row)
        for container in containers:
            if (container.get("turn_id") or row.get("turn_id")) != turn_id:
                continue
            candidate = container.get("model")
            if isinstance(candidate, str) and candidate.strip():
                model = candidate.strip()
    if not model:
        return "", ""
    return model, f"rollout:{path}"


def write_temp_prompt(prompt_text: str, tag: str = "task") -> Path:
    """Writes prompt to var/agy-codex/prompts/ to prevent command-line truncation."""
    prompt_dir = VAR_DIR / "prompts"
    prompt_dir.mkdir(parents=True, exist_ok=True)
    ts = dt.datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    p_path = prompt_dir / f"prompt_{tag}_{ts}.txt"
    p_path.write_text(prompt_text, encoding="utf-8")
    return p_path


def _terminate_owned_process(proc: subprocess.Popen) -> None:
    """Terminate ONLY the owned spawned PID — no taskkill /T, no machine-wide codex kill."""
    try:
        proc.terminate()
    except Exception:
        pass
    try:
        proc.wait(timeout=5)
        return
    except Exception:
        pass
    try:
        proc.kill()
        proc.wait(timeout=5)
    except Exception:
        pass


def _stream_process_to_files(
    proc: subprocess.Popen,
    prompt_bytes: bytes,
    events_file: Path,
    stderr_file: Path,
    timeout_sec: int,
) -> Tuple[int, bool]:
    """Pipes stdin, streams stdout line-by-line into events_file (sanitized as written).

    Returns (exit_code, timed_out). On timeout only the owned proc PID is terminated;
    partial stdout lines already streamed remain in events.jsonl.
    """
    stderr_lines: List[str] = []
    with open(events_file, "w", encoding="utf-8", errors="replace") as events_f:

        def pump(stream: Any, sink: Any) -> None:
            try:
                for raw in iter(stream.readline, b""):
                    if not raw:
                        break
                    sink(_redact_line(raw.decode("utf-8", errors="replace")))
            except Exception:
                pass

        def write_event(line: str) -> None:
            events_f.write(line)
            events_f.flush()

        t_out = threading.Thread(target=pump, args=(proc.stdout, write_event), daemon=True)
        t_err = threading.Thread(target=pump, args=(proc.stderr, stderr_lines.append), daemon=True)
        t_out.start()
        t_err.start()

        try:
            if proc.stdin:
                proc.stdin.write(prompt_bytes)
                proc.stdin.close()
        except Exception:
            pass

        timed_out = False
        try:
            exit_code = proc.wait(timeout=timeout_sec)
        except subprocess.TimeoutExpired:
            timed_out = True
            _terminate_owned_process(proc)
            exit_code = proc.returncode if proc.returncode is not None else -1

        t_out.join(timeout=10)
        t_err.join(timeout=10)

    if stderr_lines:
        stderr_file.write_text("".join(stderr_lines), encoding="utf-8")
    return int(exit_code), timed_out


def _vision_proposal(action, prompt):
    prefixes = {
        "sol62-fallback": "# SOL 6.2 Fallback Task: ",
        "sol62-bundle-fallback": "# SOL 6.2 Consolidated Fallback Bundle: ",
    }
    prefix = prefixes.get(action)
    if not prefix or not prompt.startswith(prefix):
        return None
    header, _, _ = prompt.partition("\n\n")
    task_id = header.splitlines()[0][len(prefix):].strip()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,79}", task_id):
        return None
    scope = re.search(r"(?m)^- Access: edit \| Allowed Paths: ([^\r\n]+)", header)
    base = re.search(r"(?m)^- Base Commit: ([0-9a-fA-F]{40,64})\s*$", header)
    try:
        paths = []
        if scope:
            raw = scope[1]
            values = json.loads(raw) if action == "sol62-bundle-fallback" else raw.split(", ")
            if isinstance(values, list):
                paths = [p for p in values if isinstance(p, str)]
    except ValueError:
        return None
    return {"agent": f"sol62-fb-{task_id}"[:80], "taskId": task_id, "paths": paths,
            "baseCommit": base[1] if base else None}


def _vision_precheck(proposal):
    """Return (hard_block_verdict, advisory_note) distinguishing real overlaps from domain notices."""
    try:
        if __package__:
            from .central_exec_coordinator import shared_vision_decisions
        else:
            from central_exec_coordinator import shared_vision_decisions
        decisions = shared_vision_decisions([proposal], REPO_ROOT / "var" / "central-coord")
        if not decisions:
            return None, ""
        decision = decisions[0]
        verdict = str(decision.get("verdict") or "")
        conflicts = decision.get("conflicts") or []
        overlap_keys = ("exactPaths", "prefixOverlaps", "sameSymbols", "sharedConfigKeys", "importCollision")
        has_concrete_overlap = any(
            isinstance(c, dict) and any(c.get(k) for k in overlap_keys) for c in conflicts
        )
        if verdict in ("BLOCK_DUPLICATE", "BLOCK_STALE_BASE") or (not decision.get("ok") and has_concrete_overlap):
            return verdict or "BLOCKED", ""
        if not decision.get("ok") or verdict == "COORDINATE_NOTIFY":
            peers = []
            for c in conflicts[:4]:
                if not isinstance(c, dict):
                    continue
                who = str(c.get("agent") or c.get("with") or "").strip()
                doms = ",".join(str(d) for d in (c.get("entryDomains") or c.get("relationDomains") or []) if d)
                peers.append(f"{who}({doms})" if who and doms else (who or doms))
            note = f"verdict={verdict or 'ADVISORY'}; peers={', '.join(p for p in peers if p) or 'domain-notice'}"
            return None, note[:240]
    except (ImportError, OSError, ValueError, KeyError, TypeError):
        pass
    return None, ""


def _vision_digest(agent):
    script = REPO_ROOT / "scripts" / "shared_vision_hub.py"
    if not script.is_file():
        return ""
    try:
        proc = subprocess.run(
            [sys.executable, "-B", str(script), "digest", "--root", str(REPO_ROOT),
             "--for", agent, "--max-bytes", "700", "--json"],
            capture_output=True, encoding="utf-8", timeout=5, creationflags=_creationflags(),
        )
        if proc.returncode == 0 and isinstance(proc.stdout, str):
            digest = proc.stdout.strip()
            if len(digest.encode("utf-8")) < 700 and isinstance(json.loads(digest), dict):
                return digest
    except (OSError, subprocess.SubprocessError, ValueError, TypeError):
        pass
    return ""


def _vision_checkpoint(thread_id, proposal, session_dir, exit_code, timed_out):
    try:
        if __package__:
            from . import shared_vision_hub as hub
        else:
            import shared_vision_hub as hub
        thread_id = hub.require_id(thread_id, "thread")
        agent = hub.require_id(f"sol-thread-{thread_id}")
        store = hub.Store(REPO_ROOT / "var" / "shared-vision")
        data = {"threadId": thread_id, "artifactId": session_dir.name,
                "exitCode": exit_code, "timedOut": timed_out}
        if proposal:
            data.update(taskId=proposal["taskId"], baseCommit=proposal["baseCommit"])
        hub.cmd_update(store, argparse.Namespace(agent=agent, task_id=thread_id,
                                                  status="checkpointed", root=str(REPO_ROOT)))
        receipt, code = hub.cmd_checkpoint(store, argparse.Namespace(
            agent=agent, task_id=thread_id, status="checkpointed", note="SOL native thread",
            progress=None, data=json.dumps(data),
        ))
        if code == 0:
            checkpoint = receipt["checkpoint"]
            return {"checkpointId": checkpoint["checkpointId"], "taskId": checkpoint["taskId"],
                    "resumeHash": checkpoint["resumeHash"]}
    except Exception:
        # A vision write failure does not invalidate the native thread receipt.
        pass
    return None


def execute_codex_sol(
    prompt_text: str,
    action: str = "exec",
    model: Optional[str] = None,
    effort: Optional[str] = None,
    profile: Optional[str] = None,
    danger_mode: bool = False,
    timeout_sec: int = DEFAULT_TIMEOUT_SEC,
    role: str = "general",
    sandbox: str = "workspace-write",
    fleet_id: Optional[str] = None,
    attempt_id: int = 1,
    session_id: Optional[str] = None,
    subscription_only: bool = False,
    effort_goal: Optional[str] = None,
) -> Dict[str, Any]:
    """Resolve once per fresh thread. An omitted resume model inherits the native thread."""
    if (profile is None and not session_id and (model is None or model in SOL_MODELS)
            and (codex_home() / "sol.config.toml").is_file()):
        profile = "sol"
    automatic = model is None and not session_id
    if automatic:
        model = launch_codex_default(REPO_ROOT, profile)
    resolved_effort = _resolve_codex_effort(
        effort, prompt_text=prompt_text if effort_goal is None else effort_goal,
        model=model or DEFAULT_MODEL, role=role, sandbox=sandbox,
    )
    codex_exe = resolve_codex_exe()
    if not codex_exe:
        _emit_fleet_trace(
            fleet_id,
            run_id=f"missing-exe-{dt.datetime.now().strftime('%Y%m%d%H%M%S')}",
            attempt_id=attempt_id,
            role=role,
            requested_model=model,
            actual_model="",
            effort=resolved_effort,
            selected_tools=ROLE_TOOLS.get(role, ROLE_TOOLS["general"]),
            fallback_chain=[model],
            claim_gen=0,
            duration_ms=0,
            outcome="error",
            failure_reason="codex_executable_not_found",
        )
        return {
            "ok": False,
            "reason": "codex_executable_not_found",
            "model": model,
            "effort": resolved_effort,
        }

    launch_env = None
    auth_options: list[str] = []
    if subscription_only:
        from awx_codex_review_adapter import clean_environment

        launch_env = clean_environment()
        auth_options = [
            "-c", 'forced_login_method="chatgpt"',
            "-c", 'model_provider="openai"',
            "-c", 'chatgpt_base_url="https://chatgpt.com/backend-api/"',
            "-c", 'approval_policy="never"',
        ]
        try:
            login = subprocess.run(
                [str(codex_exe), *auth_options, "login", "status"], cwd=REPO_ROOT,
                env=launch_env, capture_output=True, encoding="utf-8", errors="replace",
                timeout=5, creationflags=_creationflags(),
            )
            observed = {login.stdout.strip(), login.stderr.strip()} - {""}
            if login.returncode != 0 or observed != {"Logged in using ChatGPT"}:
                return {"ok": False, "reason": "sol_oauth_unconfirmed", "providerAttempts": 0}
        except (OSError, subprocess.SubprocessError):
            return {"ok": False, "reason": "sol_oauth_unconfirmed", "providerAttempts": 0}
    elif automatic and model != DEFAULT_MODEL:
        try:
            login = subprocess.run([str(codex_exe), "login", "status"], cwd=REPO_ROOT,
                                   capture_output=True, encoding="utf-8", errors="replace",
                                   timeout=5, creationflags=_creationflags())
            observed = {login.stdout.strip(), login.stderr.strip()} - {""}
            if login.returncode != 0 or observed != {"Logged in using ChatGPT"}:
                model = DEFAULT_MODEL
        except (OSError, subprocess.SubprocessError):
            model = DEFAULT_MODEL

    # Capacity check
    active_count = get_active_codex_count()
    if active_count >= PC_CODEX_CAP:
        _emit_fleet_trace(
            fleet_id,
            run_id=f"cap-{dt.datetime.now().strftime('%Y%m%d%H%M%S')}",
            attempt_id=attempt_id,
            role=role,
            requested_model=model,
            actual_model="",
            effort=resolved_effort,
            selected_tools=ROLE_TOOLS.get(role, ROLE_TOOLS["general"]),
            fallback_chain=[model],
            claim_gen=active_count,
            duration_ms=0,
            outcome="cap_exceeded",
            failure_reason=f"pc_codex_cap_exceeded (active: {active_count}, cap: {PC_CODEX_CAP})",
        )
        return {
            "ok": False,
            "reason": f"pc_codex_cap_exceeded (active: {active_count}, cap: {PC_CODEX_CAP})",
            "model": model,
            "effort": resolved_effort,
        }

    proposal = _vision_proposal(action, prompt_text)
    advisory_note = ""
    if proposal and proposal["paths"] and sandbox != "read-only":
        verdict, advisory_note = _vision_precheck(proposal)
        if verdict:
            return {"ok": False, "reason": f"shared_vision:{verdict}",
                    "model": model, "effort": resolved_effort}
    digest = _vision_digest(proposal["agent"] if proposal else "sol")
    worker_prompt = f"{prompt_text}\n\nShared vision digest:\n{digest}" if digest else prompt_text
    if advisory_note:
        worker_prompt = f"{worker_prompt}\n\nShared vision advisory:\n{advisory_note}"

    # Prepare session artifact folder
    ts = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    safe_action = "".join(c if (c.isalnum() or c in "-_") else "-" for c in action.strip().lower())
    HANDOFF_ROOT.mkdir(parents=True, exist_ok=True)
    session_dir = Path(tempfile.mkdtemp(prefix=f"{ts}-{safe_action}-", dir=HANDOFF_ROOT))

    output_last_file = session_dir / "last_message.md"
    events_file = session_dir / "events.jsonl"
    stderr_file = session_dir / "stderr.log"
    prompt_file = session_dir / "prompt.txt"

    prompt_file.write_text(worker_prompt, encoding="utf-8")

    argv = build_codex_argv(
        codex_exe=codex_exe,
        model=model,
        effort=resolved_effort,
        output_last_file=output_last_file,
        profile=profile,
        danger_mode=danger_mode,
        sandbox=sandbox,
        session_id=session_id,
        prompt_hint=prompt_text,
        role=role,
    )
    argv[1:1] = auth_options

    start_time = dt.datetime.now()
    try:
        proc = subprocess.Popen(
            argv,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=str(REPO_ROOT),
            env=launch_env,
            creationflags=_creationflags(),
        )
        exit_code, timed_out = _stream_process_to_files(
            proc,
            worker_prompt.encode("utf-8"),
            events_file,
            stderr_file,
            timeout_sec,
        )
        duration = (dt.datetime.now() - start_time).total_seconds()

        last_message = ""
        if output_last_file.is_file():
            last_message = output_last_file.read_text(encoding="utf-8", errors="replace")
        event_thread, turn_id = _extract_event_ids(events_file)
        thread_id = event_thread or session_id
        checkpoint = _vision_checkpoint(thread_id, proposal, session_dir, exit_code, timed_out) if thread_id else None
        vision_receipt = {"visionCheckpoint": checkpoint} if checkpoint else {}
        stdout_observed_model = _extract_observed_model(events_file, turn_id)
        turn_context_model, turn_context_model_source = _extract_rollout_turn_context_model(thread_id, turn_id)
        observed_model = stdout_observed_model
        observed_model_source = "stdout_events" if observed_model else "not_observed"
        turn_failed_reason = _extract_unresolved_turn_failed(events_file)
        run_ok = exit_code == 0 and not timed_out and not turn_failed_reason
        failure_reason = turn_failed_reason or (f"exit_code_{exit_code}" if exit_code != 0 else "")

        model_receipt = {
            "requestedModel": model,
            "turnId": turn_id,
            "observedModel": observed_model,
            "observedModelSource": observed_model_source,
            "turnContextModel": turn_context_model,
            "turnContextModelSource": turn_context_model_source,
        }
        meta = {
            "ok": run_ok,
            "action": action,
            "profile": profile,
            "model": model,
            **model_receipt,
            "requestedEffort": effort,
            "effort": resolved_effort,
            "role": role,
            "sandbox": sandbox,
            "fleetId": fleet_id,
            "threadId": thread_id,
            "exitCode": exit_code,
            "timedOut": timed_out,
            "durationSec": round(duration, 2),
            "sessionDir": str(session_dir),
            "codexExe": str(codex_exe),
            "lastMessageChars": len(last_message),
            **vision_receipt,
        }
        if turn_failed_reason:
            meta["reason"] = turn_failed_reason
        (session_dir / "meta.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")

        if timed_out:
            _emit_fleet_trace(
                fleet_id,
                run_id=session_dir.name,
                attempt_id=attempt_id,
                role=role,
                requested_model=model,
                actual_model=observed_model,
                effort=resolved_effort,
                selected_tools=ROLE_TOOLS.get(role, ROLE_TOOLS["general"]),
                fallback_chain=[model],
                claim_gen=active_count + 1,
                duration_ms=int(duration * 1000),
                outcome="timeout",
                failure_reason=f"timeout_after_{timeout_sec}s",
                evidence_ref=str(session_dir),
            )
            return {
                "ok": False,
                "reason": f"timeout_after_{timeout_sec}s",
                "timedOut": True,
                "model": model,
                **model_receipt,
                "effort": resolved_effort,
                "threadId": thread_id,
                "exitCode": exit_code,
                "sessionDir": str(session_dir),
                "durationSec": round(duration, 2),
                **vision_receipt,
            }

        _emit_fleet_trace(
            fleet_id,
            run_id=session_dir.name,
            attempt_id=attempt_id,
            role=role,
            requested_model=model,
            actual_model=observed_model,
            effort=resolved_effort,
            selected_tools=ROLE_TOOLS.get(role, ROLE_TOOLS["general"]),
            fallback_chain=[model],
            claim_gen=active_count + 1,
            duration_ms=int(duration * 1000),
            outcome="ok" if run_ok else "error",
            failure_reason=failure_reason,
            evidence_ref=str(session_dir),
        )
        result = {
            "ok": run_ok,
            "model": model,
            **model_receipt,
            "effort": resolved_effort,
            "role": role,
            "fleetId": fleet_id,
            "attemptId": attempt_id,
            "threadId": thread_id,
            "exitCode": exit_code,
            "sessionDir": str(session_dir),
            "lastMessage": last_message,
            "durationSec": round(duration, 2),
            **vision_receipt,
        }
        if failure_reason:
            result["reason"] = failure_reason
        return result

    except Exception as e:
        duration = (dt.datetime.now() - start_time).total_seconds()
        _emit_fleet_trace(
            fleet_id,
            run_id=session_dir.name,
            attempt_id=attempt_id,
            role=role,
            requested_model=model,
            actual_model="",
            effort=resolved_effort,
            selected_tools=ROLE_TOOLS.get(role, ROLE_TOOLS["general"]),
            fallback_chain=[model],
            claim_gen=active_count + 1,
            duration_ms=int(duration * 1000),
            outcome="error",
            failure_reason=f"execution_error: {type(e).__name__} - {str(e)}",
            evidence_ref=str(session_dir),
        )
        return {
            "ok": False,
            "reason": f"execution_error: {type(e).__name__} - {str(e)}",
            "model": model,
            "effort": resolved_effort,
        }


def cmd_status() -> int:
    """Displays current Codex SOL 6.2 Ultra status and environment health."""
    codex_exe = resolve_codex_exe()
    active_count = get_active_codex_count()
    version_str = "unknown"
    if codex_exe:
        try:
            v_out = subprocess.check_output(
                [str(codex_exe), "--version"], text=True, encoding="utf-8", creationflags=_creationflags()
            ).strip()
            version_str = v_out
        except Exception as e:
            version_str = f"error checking version: {e}"

    cfg_file = Path.home() / ".codex" / "config.toml"
    cfg_exists = cfg_file.is_file()

    print("=== Antigravity Codex SOL 6.2 Ultra CLI Status ===")
    print(f"Codex Executable: {codex_exe or 'NOT_FOUND'}")
    print(f"Version:          {version_str}")
    print(f"Default Model:    {DEFAULT_MODEL}")
    print(f"Default Effort:   general={DEFAULT_EFFORT}, SOL workers=auto")
    if _dyn_alloc is not None:
        print(f"Catalog Efforts:  {', '.join(_dyn_alloc.read_supported_efforts(DEFAULT_MODEL))}")
    print(f"Active Processes: {active_count} / {PC_CODEX_CAP} (Capacity: {'OK' if active_count < PC_CODEX_CAP else 'FULL'})")
    print(f"User Config:      {cfg_file} ({'found' if cfg_exists else 'missing'})")
    print(f"Handoff Dir:      {HANDOFF_ROOT}")
    return 0 if codex_exe else 1


def cmd_exec(args: argparse.Namespace) -> int:
    """Executes a single prompt string."""
    prompt = args.prompt
    if not prompt:
        print("[ERROR] Prompt cannot be empty.")
        return 1

    res = execute_codex_sol(
        prompt_text=prompt,
        action="exec",
        model=args.model,
        effort=args.effort,
        profile=args.profile,
        danger_mode=args.danger,
        timeout_sec=args.timeout,
        role=args.role,
        sandbox=args.sandbox or _default_sandbox_for_role(args.role),
        fleet_id=args.fleet_id,
    )
    banner_model = str(res.get("model") or args.model or DEFAULT_MODEL).upper()
    if res["ok"]:
        print(f"[CODEX {banner_model} SUCCESS] Session: {res.get('sessionDir')}")
        print("\n--- Output ---")
        print(res.get("lastMessage", ""))
        return 0
    else:
        print(f"[CODEX {banner_model} FAILED] reason={res.get('reason')} exitCode={res.get('exitCode')}")
        return res.get("exitCode") or 1


def cmd_review(args: argparse.Namespace) -> int:
    """Review a target repository file using SOL 6.2."""
    file_path = Path(args.file)
    if not file_path.is_file():
        file_path = REPO_ROOT / args.file
    if not file_path.is_file():
        print(f"[ERROR] Target file not found: {args.file}")
        return 1

    content = file_path.read_text(encoding="utf-8", errors="replace")
    rel_path = file_path.relative_to(REPO_ROOT) if file_path.is_relative_to(REPO_ROOT) else file_path.name

    focus = args.focus or "Architectural soundness, concurrency safety, null checks, edge cases, and demo-1 compliance"
    prompt = f"""# SOL 6.2 Code Review Request
Target File: {rel_path}
Focus: {focus}

Rules:
- Read-only review. Do not modify the file.
- Provide concrete evidence: cite exact line numbers.
- Final verdict must be PASS, CAUTION, or BLOCK on the first line.

File Content:
```
{content}
```
"""
    res = execute_codex_sol(
        prompt_text=prompt,
        action=f"review-{sanitize_token(str(rel_path))}",
        model=args.model,
        effort=args.effort,
        effort_goal=focus,
        profile=args.profile,
        timeout_sec=args.timeout,
        role=args.role,
        sandbox=args.sandbox or _default_sandbox_for_role(args.role),
        fleet_id=args.fleet_id,
    )
    if res["ok"]:
        print(f"[CODEX SOL 6.2 REVIEW SUCCESS] Session: {res.get('sessionDir')}")
        print("\n--- Review Report ---")
        print(res.get("lastMessage", ""))
        return 0
    else:
        print(f"[CODEX SOL 6.2 REVIEW FAILED] reason={res.get('reason')} exitCode={res.get('exitCode')}")
        return res.get("exitCode") or 1


def cmd_exec_resume(args: argparse.Namespace) -> int:
    """Resumes an existing Codex SOL 6.2 Ultra thread non-interactively."""
    prompt = args.prompt
    if not prompt or not args.session_id:
        print("[ERROR] Both --session-id and prompt are required.")
        return 1
    res = execute_codex_sol(
        prompt_text=prompt,
        action="exec-resume",
        model=args.model,
        effort=args.effort,
        profile=args.profile,
        danger_mode=args.danger,
        timeout_sec=args.timeout,
        role=args.role,
        sandbox=args.sandbox or _default_sandbox_for_role(args.role),
        fleet_id=args.fleet_id,
        session_id=args.session_id,
    )
    if res["ok"]:
        print(f"[CODEX SOL 6.2 RESUME SUCCESS] Thread: {res.get('threadId')} Session: {res.get('sessionDir')}")
        print("\n--- Output ---")
        print(res.get("lastMessage", ""))
        return 0
    print(f"[CODEX SOL 6.2 RESUME FAILED] reason={res.get('reason')} threadId={res.get('threadId')} exitCode={res.get('exitCode')}")
    return res.get("exitCode") or 1


def sanitize_token(s: str) -> str:
    cleaned = "".join(c if c.isalnum() else "-" for c in s.strip().lower())
    return "-".join(p for p in cleaned.split("-") if p)[:25] or "target"


def main(argv: Optional[List[str]] = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    parser = argparse.ArgumentParser(description="Codex SOL 6.2 CLI bridge")
    subparsers = parser.add_subparsers(dest="subcommand", required=True)

    # status
    subparsers.add_parser("status", help="Show Codex CLI executable and configuration status")

    # exec
    p_exec = subparsers.add_parser("exec", help="Execute non-interactive prompt via Codex SOL 6.2")
    p_exec.add_argument("prompt", help="Prompt text to send to Codex")
    p_exec.add_argument("--model", help="Exact model override for a new thread")
    effort_help = f"Reasoning effort (default: auto for SOL 6.2 worker roles, {DEFAULT_EFFORT} for general)"
    p_exec.add_argument("--effort", choices=ALLOWED_EFFORTS, help=effort_help)
    p_exec.add_argument("--profile", help="Codex configuration profile")
    p_exec.add_argument("--danger", action="store_true", help="Bypass approvals and sandbox (full access)")
    p_exec.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT_SEC, help="Timeout in seconds")
    p_exec.add_argument("--role", default="general", choices=ALLOWED_ROLES, help="Fleet role label (default: general)")
    p_exec.add_argument("--sandbox", choices=ALLOWED_SANDBOXES, help="Codex sandbox (default: role-based, workspace-write unless sol-verifier)")
    p_exec.add_argument("--fleet-id", help="Fleet id — emits a redacted trace record via fleet_exec_trace")

    # review
    p_rev = subparsers.add_parser("review", help="Review a source file using Codex SOL 6.2")
    p_rev.add_argument("--file", required=True, help="Repo-relative file path to review")
    p_rev.add_argument("--focus", help="Specific review focus / question")
    p_rev.add_argument("--model", help="Exact model override for a new review thread")
    p_rev.add_argument("--effort", choices=ALLOWED_EFFORTS, help=effort_help)
    p_rev.add_argument("--profile", help="Codex configuration profile")
    p_rev.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT_SEC, help="Timeout in seconds")
    p_rev.add_argument("--role", default="sol-verifier", choices=ALLOWED_ROLES, help="Fleet role label (default: sol-verifier)")
    p_rev.add_argument("--sandbox", choices=ALLOWED_SANDBOXES, help="Codex sandbox (default: role-based, read-only for sol-verifier)")
    p_rev.add_argument("--fleet-id", help="Fleet id — emits a redacted trace record via fleet_exec_trace")

    p_res = subparsers.add_parser("exec-resume", help="Resume existing SOL 6.2 thread non-interactively")
    p_res.add_argument("prompt", help="Follow-up prompt text")
    p_res.add_argument("--session-id", required=True, help="Existing Codex thread/session ID")
    p_res.add_argument("--model", help="Exact model override for the resumed thread")
    p_res.add_argument("--effort", choices=ALLOWED_EFFORTS, help=effort_help)
    p_res.add_argument("--profile", help="Codex configuration profile")
    p_res.add_argument("--danger", action="store_true", help="Bypass approvals and sandbox")
    p_res.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT_SEC, help="Timeout in seconds")
    p_res.add_argument("--role", default="general", choices=ALLOWED_ROLES, help="Fleet role label")
    p_res.add_argument("--sandbox", choices=ALLOWED_SANDBOXES, help="Sandbox mode")
    p_res.add_argument("--fleet-id", help="Fleet id — emits redacted trace")

    args = parser.parse_args(argv)
    if args.subcommand == "status":
        return cmd_status()
    elif args.subcommand == "exec":
        return cmd_exec(args)
    elif args.subcommand == "exec-resume":
        return cmd_exec_resume(args)
    elif args.subcommand == "review":
        return cmd_review(args)
    return 1


if __name__ == "__main__":
    sys.exit(main())
