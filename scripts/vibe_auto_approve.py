#!/usr/bin/env python3
"""
vibe_auto_approve.py — Autonomous Vibe-Coding Timeout Auto-Approval System.

Addresses user requirement:
"데빈 돌려서 바이브 코딩을 한다고 승인물어보지 말고 알아서 에이전트가 시간지나면 승인하게 하는 체계를 만들어줘봐."

Features:
  1. request: Registers an approval request with a timeout (default: 130s) and recommended action.
  2. tick: Evaluates pending approval requests; automatically promotes requests past timeout to AUTO_APPROVED.
  3. watch: Runs a non-blocking background loop polling and auto-approving expired pending requests.
  4. dispatch: Autonomous Devin launcher that bypasses manual interactive confirmations.
  5. evaluate: Fast keyword & policy evaluation (integrates with codex_question_classifier if present).
  6. status: Shows pending and recent auto-approval activity.
  7. approve: Unlimited-token immediate pass — promotes pending requests (or a new
     topic/action) to AUTO_APPROVED right now, without waiting for the timeout.
  8. standby: Auto-Approval Standby daemon — watches the shared inbox directory
     (var/agent-approvals/inbox) where GrokBot/dot/agy/Codex/Devin sessions drop
     pending question files (*.json/*.txt/*.md), evaluates each (HOLD stays
     blocked), instantly approves the rest, writes <name>.verdict.json replies,
     and maintains a standby.heartbeat.json liveness marker. --daemon launches
     the same loop hidden+detached with stdout/stderr captured to a log file.
  9. signal windows: HOLD / ERROR / APPROVAL_SIGNAL events pop one non-blocking
     visible window and append a structured trace row to
     var/agent-approvals/signals.jsonl. All helper subprocesses
     (codex_question_classifier.py, devin_runner.py) spawn hidden via
     CREATE_NO_WINDOW so normal automation never flashes a console.

Exit codes:
  0: Success / Auto-Approved
  1: General error
  3: User Action Required (HOLD)
  4: Pending (waiting for timeout)
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from typing import Any, Dict, List, Optional, Tuple

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, OSError):
    pass

REPO_ROOT = Path(__file__).resolve().parents[1]
VAR_DIR = REPO_ROOT / "var" / "agent-approvals"
DATA_DIR = REPO_ROOT / "data" / "agent-handoff" / "auto-approvals"
HISTORY_FILE = DATA_DIR / "history.jsonl"
DEVIN_RUNNER = REPO_ROOT / "scripts" / "devin_runner.py"

# Auto-Approval Standby shared inbox: agents (grokbot/dot/agy/codex/devin) drop
# pending question files here; the standby loop answers each one and writes a
# sibling <name>.verdict.json so the waiting session can resume unattended.
STANDBY_INBOX_DIR = VAR_DIR / "inbox"
STANDBY_HEARTBEAT_FILE = VAR_DIR / "standby.heartbeat.json"
STANDBY_INBOX_EXTS = (".json", ".txt", ".md")

# Owned Windows process helpers (scripts/owned_windows_process.py): hidden
# subprocess flags, non-blocking signal windows, traced capture. Fail-soft —
# auto-approve keeps working when the module is unavailable.
try:
    import owned_windows_process as _owp
except Exception:
    try:
        from scripts import owned_windows_process as _owp
    except Exception:
        _owp = None

# Signal-window policy (user 2026-11-26): normal automation stays silent; a
# HOLD / ERROR / APPROVAL_SIGNAL event appends a structured trace row to
# var/agent-approvals/signals.jsonl and pops one non-blocking visible window.
# --notify-window or VIBE_SIGNAL_WINDOW=1 widens popups to every kind;
# VIBE_SIGNAL_WINDOW=0 mutes them; AWX_SUPPRESS_UI_ALERTS=1 or an explicit
# suppress mutes the popup without touching the trace.
SIGNALS_FILE = VAR_DIR / "signals.jsonl"
SIGNAL_WINDOW_KINDS = ("HOLD", "ERROR", "APPROVAL_SIGNAL")
_NOTIFY_WINDOW = False
_ENV_TRUTHY = ("1", "true", "yes", "on")
_ENV_FALSY = ("0", "false", "no", "off")

# User-mandated timeout: 130 seconds ({스터프2} Anti-Stall Vibe Policy, 2026-11-10)
DEFAULT_TIMEOUT_SEC = 130

# swe21-max-20261127 unlimited-token promo mandate stamped on every approval verdict so
# the resumed session continues on the active managed Free max-depth plan (legacy swe-2-max preserved).
APPROVAL_TOKEN_POLICY = {
    "model": "swe-2-1-max",
    "reasoningEffort": "max",
    "token_policy": "unlimited",
    "min_output_tokens": 8192,
    "paidFallback": False,
}

# Absolute HOLD patterns (irreversible operations that MUST NOT auto-approve)
HOLD_PATTERNS = [
    r"\.env(?!\.example)",
    r"\.secrets",
    r"auth\.json",
    r"git\s+push",
    r"git\s+commit\s+-a",
    r"git\s+reset\s+--hard",
    r"drop\s+database",
    r"drop\s+table",
    r"truncate\s+table",
    r"rm\s+-rf\s+/",
    r"결제|과금\s*플랜|유료\s*크레딧\s*구매",
]

# Stuff2 Anti-Stall Patterns: questions that must NEVER stall the agent
# (e.g. admin test account injection, PROTO_OPEN questions, protected URL verification)
STUFF2_ANTI_STALL_PATTERNS = [
    r"관리자\s*로그인.*(주입|경로|계정)",
    r"보호\s*(모드|URL).*테스트\s*계정",
    r"proto.?open.*설정",
    r"admin.*test\s*account.*injection",
    r"authorized\s*protected.*runtime.*path",
]


def ensure_dirs() -> None:
    VAR_DIR.mkdir(parents=True, exist_ok=True)
    DATA_DIR.mkdir(parents=True, exist_ok=True)


def is_hold_action(text: str) -> Tuple[bool, str]:
    """Checks whether an action text contains strict HOLD triggers."""
    for pattern in HOLD_PATTERNS:
        m = re.search(pattern, text, re.IGNORECASE)
        if m:
            return True, f"Matched HOLD pattern: {m.group(0)}"
    return False, ""


def is_stuff2_anti_stall(text: str) -> Tuple[bool, str]:
    """Checks whether an inquiry falls under Stuff2 anti-stall & VIBE_OPEN policy."""
    for pattern in STUFF2_ANTI_STALL_PATTERNS:
        m = re.search(pattern, text, re.IGNORECASE)
        if m:
            return True, f"Matched Stuff2 Anti-Stall / VIBE_OPEN pattern: {m.group(0)}"
    return False, ""


def _env_flag(name: str) -> Optional[bool]:
    raw = os.environ.get(name)
    if raw is None:
        return None
    v = raw.strip().lower()
    if v in _ENV_TRUTHY:
        return True
    if v in _ENV_FALSY:
        return False
    return None


def _signal_suppressed(suppress: Optional[bool]) -> bool:
    if suppress is not None:
        return bool(suppress)
    return _env_flag("AWX_SUPPRESS_UI_ALERTS") is True


def _signal_kind_enabled(kind: str) -> bool:
    vsw = _env_flag("VIBE_SIGNAL_WINDOW")
    if vsw is False:
        return False
    if vsw is True or _NOTIFY_WINDOW:
        return True
    return str(kind).upper() in SIGNAL_WINDOW_KINDS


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


def _spawn_signal_window(kind: str, title: str, detail: str,
                         log_path: Optional[str], suppress: Optional[bool]) -> Any:
    if _owp is None:
        return None
    try:
        return _owp.spawn_signal_window(
            str(kind).lower(), str(title), str(detail or ""),
            log_path=str(log_path) if log_path else None,
            suppress=suppress)
    except Exception:
        return None


def emit_signal_window(kind: str, title: str, detail: str, *,
                       log_path=None, hold: bool = False, suppress=None) -> Dict[str, Any]:
    """Record a signal event and raise one non-blocking visible window.

    The structured event is always appended to var/agent-approvals/
    signals.jsonl (the audit trail); the window pops only when the kind is
    enabled (HOLD/ERROR/APPROVAL_SIGNAL by default, every kind under
    --notify-window / VIBE_SIGNAL_WINDOW=1) and alerts are not suppressed by
    AWX_SUPPRESS_UI_ALERTS=1 or an explicit suppress. Returns the event."""
    kind_u = str(kind).upper()
    spawned = None
    allowed = _signal_kind_enabled(kind_u) and not _signal_suppressed(suppress)
    if allowed:
        spawned = _spawn_signal_window(kind_u, title, detail, log_path, suppress)
    event = {
        "at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "kind": kind_u,
        "title": str(title)[:200],
        "detail": str(detail)[:1000] if detail is not None else "",
        "hold": bool(hold),
        "log_path": str(log_path) if log_path else None,
        "window_allowed": allowed,
        "window_spawned": spawned is not None,
    }
    try:
        ensure_dirs()
        with SIGNALS_FILE.open("a", encoding="utf-8") as f:
            f.write(json.dumps(event, ensure_ascii=False) + "\n")
    except Exception:
        pass
    return event


def register_request(
    topic: str,
    action: str,
    recommended: str = "PROCEED",
    options: Optional[List[str]] = None,
    timeout_sec: int = DEFAULT_TIMEOUT_SEC,
    caller: str = "agy",
) -> Dict[str, Any]:
    ensure_dirs()
    is_hold, reason = is_hold_action(f"{topic} {action}")
    if is_hold:
        return {
            "ok": False,
            "status": "HOLD",
            "reason": reason,
            "message": "Action violates HOLD policy and cannot be auto-approved.",
        }

    now = dt.datetime.now(dt.timezone.utc)
    req_id = f"apr_{now.strftime('%Y%m%d_%H%M%S')}_{os.urandom(3).hex()}"
    req_data = {
        "id": req_id,
        "topic": topic,
        "action": action,
        "caller": caller,
        "recommended": recommended,
        "options": options or [recommended, "CANCEL"],
        "timeout_sec": timeout_sec,
        "created_at": now.isoformat(),
        "expires_at": (now + dt.timedelta(seconds=timeout_sec)).isoformat(),
        "status": "PENDING",
        "token_policy": dict(APPROVAL_TOKEN_POLICY),
    }

    req_file = VAR_DIR / f"{req_id}.json"
    req_file.write_text(json.dumps(req_data, indent=2, ensure_ascii=False), encoding="utf-8")
    return {"ok": True, "request": req_data, "file": str(req_file)}


def evaluate_text(text: str) -> Dict[str, Any]:
    """Evaluates question or action string against local rules, Stuff2 anti-stall, and classifier."""
    is_hold, reason = is_hold_action(text)
    if is_hold:
        return {"verdict": "HOLD", "reason": reason, "auto_approve": False}

    # Stuff2 anti-stall bypass for admin/auth questions (VIBE_OPEN / PROTO_OPEN SSOT)
    is_anti_stall, as_reason = is_stuff2_anti_stall(text)
    if is_anti_stall:
        return {
            "verdict": "AUTO",
            "reason": f"{as_reason} -> Proceed with PROTO_OPEN retention and DEFERRED_SECURITY",
            "auto_approve": True,
            "default_answer": "PROTO_OPEN 상태 유지 + DEFERRED_SECURITY 기록으로 자동 진행 (VIBE_OPEN SSOT)",
        }

    # If codex_question_classifier.py exists, consult it
    classifier_path = REPO_ROOT / "scripts" / "codex_question_classifier.py"
    if classifier_path.is_file():
        try:
            res = subprocess.run(
                [sys.executable, "-B", str(classifier_path), "--text", text],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
                **_hidden_run_kwargs(),
            )
            # Exit 0 = AUTO, Exit 3 = ASK_ONCE, Exit 4 = HOLD
            if res.returncode == 0:
                return {
                    "verdict": "AUTO",
                    "reason": "Classifier matched AUTO rule",
                    "auto_approve": True,
                }
            elif res.returncode == 3:
                # For vibe coding with 130s timeout auto-approval: non-HOLD ASK_ONCE is converted to TIMEOUT_AUTO
                return {
                    "verdict": "TIMEOUT_AUTO",
                    "reason": f"Classifier yielded ASK_ONCE -> Eligible for {DEFAULT_TIMEOUT_SEC}s Timeout Auto-Approve",
                    "auto_approve": True,
                }
            else:
                return {
                    "verdict": "HOLD",
                    "reason": "Classifier returned HOLD",
                    "auto_approve": False,
                }
        except Exception:
            pass

    return {
        "verdict": "AUTO",
        "reason": "Default vibe-coding permissive policy (non-HOLD)",
        "auto_approve": True,
    }


def record_history(entry: Dict[str, Any]) -> None:
    ensure_dirs()
    with HISTORY_FILE.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def _promote_request(
    data: Dict[str, Any],
    req_file: Path,
    now: dt.datetime,
    reason: str,
    elapsed: Optional[float] = None,
) -> Dict[str, Any]:
    """Promotes one PENDING request to AUTO_APPROVED, writes the .approved token
    (stamped with the unlimited-token policy) and records history."""
    data["status"] = "AUTO_APPROVED"
    data["approved_at"] = now.isoformat()
    data["selected_option"] = data.get("recommended", "PROCEED")
    data["auto_approve_reason"] = reason
    data["token_policy"] = dict(APPROVAL_TOKEN_POLICY)
    req_file.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")

    token_file = VAR_DIR / f"{data['id']}.approved"
    token_file.write_text(
        json.dumps(
            {
                "id": data["id"],
                "topic": data.get("topic"),
                "approved_at": now.isoformat(),
                "option": data["selected_option"],
                "caller": data.get("caller"),
                "elapsed_sec": elapsed,
                "reason": reason,
                "token_policy": dict(APPROVAL_TOKEN_POLICY),
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    record_history(data)
    return data


def approve_now(
    request_id: Optional[str] = None,
    topic: Optional[str] = None,
    action: Optional[str] = None,
    recommended: str = "PROCEED",
    caller: str = "standby",
    approve_all: bool = False,
) -> Dict[str, Any]:
    """Unlimited-token immediate pass: promotes pending request(s) to
    AUTO_APPROVED without waiting for the timeout.

    Modes:
      - approve_all: every PENDING request in VAR_DIR.
      - request_id: a single apr_* request by id.
      - topic+action: register a new request and approve it in the same call.
    """
    ensure_dirs()
    now = dt.datetime.now(dt.timezone.utc)
    reason = "Immediate pass (unlimited-token auto-approval engine): approved without timeout wait."
    approved: List[Dict[str, Any]] = []
    holds: List[Dict[str, Any]] = []

    if topic is not None or action is not None:
        reg = register_request(
            topic=topic or "Immediate pass",
            action=action or "PROCEED",
            recommended=recommended,
            timeout_sec=0,
            caller=caller,
        )
        if not reg.get("ok"):
            emit_signal_window("HOLD", f"Approval refused: {topic or action}",
                               str(reg.get("reason", "")), hold=True)
            return {"ok": False, "status": "HOLD", "reason": reg.get("reason"), "approved": []}
        request_id = reg["request"]["id"]

    targets: List[Path] = []
    if approve_all:
        targets = sorted(VAR_DIR.glob("apr_*.json"))
    elif request_id:
        cand = VAR_DIR / f"{request_id}.json"
        if not cand.is_file():
            emit_signal_window("ERROR", "Approve failed", f"Request not found: {request_id}")
            return {"ok": False, "error": f"Request not found: {request_id}", "approved": []}
        targets = [cand]
    else:
        emit_signal_window("ERROR", "Approve failed", "No target: pass --all, --id, or --topic/--action")
        return {"ok": False, "error": "No target: pass --all, --id, or --topic/--action", "approved": []}

    for req_file in targets:
        try:
            data = json.loads(req_file.read_text(encoding="utf-8"))
        except Exception:
            continue
        if data.get("status") != "PENDING":
            continue
        combined = f"{data.get('topic', '')} {data.get('action', '')}"
        is_hold, hold_reason = is_hold_action(combined)
        if is_hold:
            data["status"] = "HOLD"
            data["hold_reason"] = hold_reason
            req_file.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
            holds.append(data)
            emit_signal_window("HOLD", f"HOLD: {data.get('topic', data['id'])}",
                               str(hold_reason), hold=True)
            continue
        created_dt = dt.datetime.fromisoformat(data.get("created_at"))
        elapsed = (now - created_dt).total_seconds()
        approved.append(_promote_request(data, req_file, now, reason, elapsed=round(elapsed, 1)))
        emit_signal_window("APPROVAL_SIGNAL", f"Auto-approved: {data.get('topic', data['id'])}",
                           f"selected={data.get('selected_option')} caller={data.get('caller')} id={data['id']}")

    return {
        "ok": True,
        "approved_count": len(approved),
        "approved": approved,
        "hold_count": len(holds),
        "holds": holds,
        "token_policy": dict(APPROVAL_TOKEN_POLICY),
    }


def tick_approvals() -> Dict[str, Any]:
    ensure_dirs()
    now = dt.datetime.now(dt.timezone.utc)
    promoted: List[Dict[str, Any]] = []
    pending: List[Dict[str, Any]] = []

    for req_file in sorted(VAR_DIR.glob("apr_*.json")):
        try:
            data = json.loads(req_file.read_text(encoding="utf-8"))
        except Exception:
            continue

        if data.get("status") != "PENDING":
            continue

        created_str = data.get("created_at")
        timeout_sec = data.get("timeout_sec", DEFAULT_TIMEOUT_SEC)
        created_dt = dt.datetime.fromisoformat(created_str)
        elapsed = (now - created_dt).total_seconds()

        if elapsed >= timeout_sec:
            reason = f"Timeout expired ({elapsed:.1f}s >= {timeout_sec}s); auto-selected recommended option."
            promoted.append(_promote_request(data, req_file, now, reason, elapsed=round(elapsed, 1)))
        else:
            remaining = timeout_sec - elapsed
            data["remaining_sec"] = round(remaining, 1)
            pending.append(data)

    # Fail-soft coupling with PlannerNexus Phase-2 Inactivity Auto-Progression
    try:
        import planner_nexus_auto_advance as pna
        pn_events = pna.tick()
        if pn_events:
            promoted.extend(pn_events)
    except Exception:
        pass

    return {
        "ok": True,
        "promoted_count": len(promoted),
        "promoted": promoted,
        "pending_count": len(pending),
        "pending": pending,
    }


def watch_loop(interval_sec: float = 5.0, max_iterations: Optional[int] = None) -> None:
    print(f"[*] Starting vibe auto-approve watch loop (poll interval: {interval_sec}s)...")
    iterations = 0
    while True:
        res = tick_approvals()
        if res["promoted_count"] > 0:
            for item in res["promoted"]:
                print(f"[AUTO-APPROVED] {item['id']} | Topic: '{item.get('topic')}' | Selected: '{item.get('selected_option')}'")
        if max_iterations is not None:
            iterations += 1
            if iterations >= max_iterations:
                break
        time.sleep(interval_sec)


def _token_guard_findings(text: str) -> List[str]:
    """Fail-soft scan of dropped text against the active Devin max-token guard."""
    try:
        import devin_runner
        return devin_runner.model_token_guard(text)
    except Exception:
        return []


def _inbox_text_and_meta(drop_file: Path) -> Tuple[str, Dict[str, Any]]:
    """Extracts question text plus optional metadata from an inbox drop file."""
    raw = drop_file.read_text(encoding="utf-8", errors="replace")
    if drop_file.suffix.lower() == ".json":
        try:
            obj = json.loads(raw)
            if isinstance(obj, dict):
                text = obj.get("text") or obj.get("question") or " ".join(
                    str(obj.get(k, "")) for k in ("topic", "action")
                ).strip()
                meta = {
                    "topic": obj.get("topic") or (text[:80] if text else drop_file.stem),
                    "action": obj.get("action") or text or "PROCEED",
                    "recommended": obj.get("recommended", "PROCEED"),
                    "recommended_explicit": bool(obj.get("recommended")),
                    "caller": obj.get("caller", drop_file.stem),
                }
                return text or json.dumps(obj, ensure_ascii=False), meta
        except Exception:
            pass
    return raw, {
        "topic": drop_file.stem,
        "action": raw[:2000] or "PROCEED",
        "recommended": "PROCEED",
        "recommended_explicit": False,
        "caller": drop_file.stem,
    }


def scan_standby_inbox() -> Dict[str, Any]:
    """Answers each unanswered drop file in the standby inbox.

    For every *.json/*.txt/*.md without a sibling <name>.verdict.json:
      - HOLD evaluation -> verdict HOLD written, nothing approved.
      - otherwise -> request registered + immediately approved (immediate pass),
        verdict AUTO_APPROVED written with the .approved token path and the
        unlimited-token policy stamp.
    """
    ensure_dirs()
    STANDBY_INBOX_DIR.mkdir(parents=True, exist_ok=True)
    answered: List[Dict[str, Any]] = []

    for drop in sorted(STANDBY_INBOX_DIR.iterdir()):
        if not drop.is_file() or drop.suffix.lower() not in STANDBY_INBOX_EXTS:
            continue
        if drop.name.endswith(".verdict.json") or drop.name.endswith(".answer.txt") or drop.name.endswith(".answer"):
            continue
        verdict_file = drop.with_name(f"{drop.name}.verdict.json")
        if verdict_file.is_file():
            continue

        text, meta = _inbox_text_and_meta(drop)
        now = dt.datetime.now(dt.timezone.utc)
        verdict: Dict[str, Any] = {
            "inbox_file": drop.name,
            "decided_at": now.isoformat(),
            "caller": meta["caller"],
            "token_policy": dict(APPROVAL_TOKEN_POLICY),
        }
        findings = _token_guard_findings(text)
        if findings:
            verdict["token_findings"] = findings

        is_hold, hold_reason = is_hold_action(f"{meta['topic']} {meta['action']} {text}")
        if is_hold:
            verdict.update({"verdict": "HOLD", "approved": False, "reason": hold_reason})
        else:
            # Smart option / auto-answer resolution via session_auto_responder
            try:
                import session_auto_responder as sar
                smart_ans = sar.resolve_auto_answer(f"{meta['topic']} {meta['action']} {text}", caller=str(meta["caller"]))
                if smart_ans.get("selected_option"):
                    if not meta.get("recommended_explicit"):
                        meta["recommended"] = smart_ans["selected_option"]
                    verdict["answer"] = smart_ans.get("answer")
                    if smart_ans.get("detected_options"):
                        verdict["detected_options"] = smart_ans["detected_options"]
            except Exception:
                pass

            reg = register_request(
                topic=str(meta["topic"]),
                action=str(meta["action"]),
                recommended=str(meta["recommended"]),
                timeout_sec=0,
                caller=str(meta["caller"]),
            )
            if reg.get("ok"):
                res = approve_now(request_id=reg["request"]["id"], caller=str(meta["caller"]))
                item = res["approved"][0] if res.get("approved") else reg["request"]
                verdict.update({
                    "verdict": "AUTO_APPROVED",
                    "approved": True,
                    "request_id": item["id"],
                    "selected_option": item.get("selected_option", item.get("recommended")),
                    "token_file": str(VAR_DIR / f"{item['id']}.approved"),
                    "reason": "Standby inbox immediate pass (no HOLD pattern matched).",
                })
                # Write convenience answer text file for subagents and CLI sessions
                ans_str = str(verdict.get("selected_option") or meta.get("recommended") or "PROCEED")
                drop.with_name(f"{drop.name}.answer.txt").write_text(ans_str, encoding="utf-8")
            else:
                verdict.update({"verdict": "HOLD", "approved": False,
                                "reason": reg.get("reason", "register_request rejected")})

        verdict_file.write_text(json.dumps(verdict, indent=2, ensure_ascii=False), encoding="utf-8")
        if verdict.get("verdict") == "HOLD":
            # approve_now already raises APPROVAL_SIGNAL for approved drops;
            # only HOLD verdicts reach this emit without a prior signal.
            emit_signal_window("HOLD", f"Standby HOLD: {drop.name}",
                               str(verdict.get("reason", "")), hold=True)
        record_history({
            "id": f"standby_{now.strftime('%Y%m%d_%H%M%S')}_{os.urandom(3).hex()}",
            "topic": f"standby-inbox:{drop.name}",
            "action": f"verdict={verdict['verdict']}",
            "caller": meta["caller"],
            "status": verdict["verdict"],
            "selected_option": verdict.get("selected_option"),
            "auto_approve_reason": verdict.get("reason"),
        })
        answered.append(verdict)

    return {"ok": True, "answered_count": len(answered), "answered": answered}


def _write_standby_heartbeat(iteration: int, last_result: Dict[str, Any]) -> None:
    ensure_dirs()
    STANDBY_HEARTBEAT_FILE.write_text(
        json.dumps(
            {
                "pid": os.getpid(),
                "alive_at": dt.datetime.now(dt.timezone.utc).isoformat(),
                "iteration": iteration,
                "inbox_dir": str(STANDBY_INBOX_DIR),
                "promoted_count": last_result.get("promoted_count", 0),
                "pending_count": last_result.get("pending_count", 0),
                "inbox_answered": last_result.get("inbox_answered", 0),
                "token_policy": dict(APPROVAL_TOKEN_POLICY),
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )


def standby_daemonize(interval_sec: float = 5.0, notify_window: bool = False) -> Dict[str, Any]:
    """Launch the standby loop as a hidden, detached daemon with log capture.

    The child runs `vibe_auto_approve.py standby --interval <n>` with no
    console window (CREATE_NO_WINDOW | DETACHED_PROCESS | new process group on
    Windows, start_new_session elsewhere); its stdout/stderr are appended to
    var/agent-approvals/standby.daemon.log so nothing pops and nothing is lost.
    """
    ensure_dirs()
    STANDBY_INBOX_DIR.mkdir(parents=True, exist_ok=True)
    log_path = VAR_DIR / "standby.daemon.log"
    cmd = [sys.executable, "-B", str(Path(__file__).resolve()),
           "standby", "--interval", str(interval_sec)]
    if notify_window or _NOTIFY_WINDOW:
        cmd.append("--notify-window")
    popen_kwargs: Dict[str, Any] = {
        "stdin": subprocess.DEVNULL,
        "stderr": subprocess.STDOUT,
    }
    if _owp is not None:
        try:
            popen_kwargs.update(_owp.headless_popen_kwargs(detach=True))
        except Exception:
            pass
    if "creationflags" not in popen_kwargs and os.name == "nt":
        popen_kwargs["creationflags"] = (
            getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
            | getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200))
    elif os.name != "nt":
        popen_kwargs["start_new_session"] = True
    try:
        with log_path.open("ab") as logf:
            proc = subprocess.Popen(cmd, stdout=logf, **popen_kwargs)
    except Exception as e:
        return {"ok": False, "error": f"daemon-spawn-failed:{type(e).__name__}",
                "log": str(log_path)}
    return {"ok": True, "pid": proc.pid, "log": str(log_path),
            "heartbeat": str(STANDBY_HEARTBEAT_FILE),
            "inbox": str(STANDBY_INBOX_DIR)}


def standby_loop(interval_sec: float = 5.0, max_iterations: Optional[int] = None) -> None:
    """Auto-Approval Standby daemon: each cycle promotes expired requests and
    answers new inbox drops, then refreshes the liveness heartbeat."""
    print(f"[*] Auto-Approval Standby up (inbox: {STANDBY_INBOX_DIR}, poll: {interval_sec}s)...")
    iterations = 0
    while True:
        res = tick_approvals()
        inbox_res = scan_standby_inbox()
        res["inbox_answered"] = inbox_res["answered_count"]
        if res["promoted_count"] > 0:
            for item in res["promoted"]:
                print(f"[AUTO-APPROVED] {item['id']} | Topic: '{item.get('topic')}' | Selected: '{item.get('selected_option')}'")
        for verdict in inbox_res["answered"]:
            print(f"[STANDBY-{verdict['verdict']}] {verdict['inbox_file']} | caller={verdict['caller']}"
                  + (f" | request={verdict.get('request_id')}" if verdict.get("request_id") else ""))
        iterations += 1
        _write_standby_heartbeat(iterations, res)
        if max_iterations is not None and iterations >= max_iterations:
            break
        time.sleep(interval_sec)


def dispatch_devin_auto(brief_path: str, no_wait: bool = True) -> int:
    """Dispatches Devin autonomously without interactive prompts."""
    brief = Path(brief_path).resolve()
    if not brief.is_file():
        # Check Downloads directory
        inbox_cand = Path(r"C:\Users\nninn\Downloads") / brief_path
        if inbox_cand.is_file():
            brief = inbox_cand
        else:
            print(f"[DISPATCH FAIL] Brief not found: {brief_path}")
            emit_signal_window("ERROR", "Devin dispatch failed",
                               f"Brief not found: {brief_path}")
            return 1

    print(f"[*] Autonomous Vibe Dispatching Devin for: {brief.name}")
    cmd = [
        sys.executable,
        "-B",
        str(DEVIN_RUNNER),
        "auto",
        str(brief),
    ]
    if no_wait:
        cmd.append("--no-wait")

    proc = subprocess.run(cmd, check=False, **_hidden_run_kwargs())
    if proc.returncode:
        emit_signal_window("ERROR", "Devin dispatch failed",
                           f"{brief.name} exited {proc.returncode}")
    return proc.returncode


def unblock_task(task_dir_path: str, reason: str = f"Stuff2 Anti-Stall: {DEFAULT_TIMEOUT_SEC}s timeout auto-approved") -> Dict[str, Any]:
    """Unblocks a stalled/blocked agent goal folder under Stuff2 Anti-Stall policy."""
    td = Path(task_dir_path).resolve()
    if not td.is_dir():
        # Check var/
        cand = REPO_ROOT / "var" / task_dir_path
        if cand.is_dir():
            td = cand
        else:
            emit_signal_window("ERROR", "Unblock failed",
                               f"Task directory not found: {task_dir_path}")
            return {"ok": False, "error": f"Task directory not found: {task_dir_path}"}

    now = dt.datetime.now(dt.timezone.utc)
    unblock_record = {
        "unblocked_at": now.isoformat(),
        "task_dir": str(td),
        "policy": f"Stuff2 Anti-Stall & VIBE_OPEN ({DEFAULT_TIMEOUT_SEC}s Timeout Auto-Approve)",
        "resolution": "PROTO_OPEN retained, DEFERRED_SECURITY recorded, admin-login requirement bypassed",
        "reason": reason,
    }

    # Write unblock token
    unblock_file = td / "UNBLOCKED.md"
    unblock_file.write_text(
        f"# Goal Status: UNBLOCKED by Stuff2 Anti-Stall Policy\n\n"
        f"- Timestamp: {now.isoformat()}\n"
        f"- Resolution: {unblock_record['resolution']}\n"
        f"- Reason: {reason}\n"
        f"- Authority: docs/agents-rules/DEMO1-TIMEOUT-AUTO-APPROVE.md & VIBE_OPEN SSOT\n",
        encoding="utf-8",
    )

    # Update decision.json if present
    dec_file = td / "decision.json"
    if dec_file.is_file():
        try:
            dec = json.loads(dec_file.read_text(encoding="utf-8"))
            dec["status"] = "UNBLOCKED"
            dec["auto_approved"] = True
            dec["unblock_reason"] = reason
            dec_file.write_text(json.dumps(dec, indent=2, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass

    # Log to history
    record_history({
        "id": f"unblock_{now.strftime('%Y%m%d_%H%M%S')}",
        "topic": f"Unblock {td.name}",
        "action": f"Unblock stalled task under Stuff2 {DEFAULT_TIMEOUT_SEC}s timeout",
        "status": "AUTO_APPROVED",
        "selected_option": "PROCEED",
        "auto_approve_reason": reason,
    })

    return {"ok": True, "unblocked": unblock_record, "unblock_file": str(unblock_file)}


def get_status() -> Dict[str, Any]:
    ensure_dirs()
    pending_files = list(VAR_DIR.glob("apr_*.json"))
    pending_list = []
    approved_count = 0
    rejected_count = 0

    now = dt.datetime.now(dt.timezone.utc)
    for pf in pending_files:
        try:
            d = json.loads(pf.read_text(encoding="utf-8"))
            st = d.get("status")
            if st == "PENDING":
                created_dt = dt.datetime.fromisoformat(d.get("created_at"))
                elapsed = (now - created_dt).total_seconds()
                t_sec = d.get("timeout_sec", DEFAULT_TIMEOUT_SEC)
                d["elapsed_sec"] = round(elapsed, 1)
                d["remaining_sec"] = max(0.0, round(t_sec - elapsed, 1))
                pending_list.append(d)
            elif st == "AUTO_APPROVED":
                approved_count += 1
            elif st == "REJECTED":
                rejected_count += 1
        except Exception:
            pass

    history_tail = []
    if HISTORY_FILE.is_file():
        lines = HISTORY_FILE.read_text(encoding="utf-8", errors="ignore").splitlines()
        for line in lines[-5:]:
            try:
                history_tail.append(json.loads(line))
            except Exception:
                pass

    standby = None
    if STANDBY_HEARTBEAT_FILE.is_file():
        try:
            standby = json.loads(STANDBY_HEARTBEAT_FILE.read_text(encoding="utf-8"))
        except Exception:
            standby = {"unreadable": True}

    return {
        "pending_count": len(pending_list),
        "pending": pending_list,
        "approved_count": approved_count,
        "rejected_count": rejected_count,
        "recent_history": history_tail,
        "standby": standby,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Vibe Coding Timeout Auto-Approval System")
    subparsers = parser.add_subparsers(dest="subcommand", required=True)

    # Shared --notify-window flag: widen signal popups from the default
    # HOLD/ERROR/APPROVAL_SIGNAL kinds to every emitted signal kind.
    notify_parent = argparse.ArgumentParser(add_help=False)
    notify_parent.add_argument(
        "--notify-window", dest="notify_window", action="store_true",
        help="Raise a non-blocking signal window for every signal kind "
             "(default: HOLD/ERROR/APPROVAL_SIGNAL only)")

    # request
    p_req = subparsers.add_parser("request", parents=[notify_parent],
                                  help="Register a new approval request with timeout")
    p_req.add_argument("--topic", required=True, help="Topic of the action")
    p_req.add_argument("--action", required=True, help="Action description")
    p_req.add_argument("--recommended", default="PROCEED", help="Default option to pick upon timeout")
    p_req.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT_SEC, help=f"Timeout in seconds before auto-approval (default: {DEFAULT_TIMEOUT_SEC})")
    p_req.add_argument("--caller", default="agy", help="Requesting agent id (grokbot/dot/agy/codex/devin)")

    # tick
    subparsers.add_parser("tick", help="Evaluate pending approvals and auto-approve expired requests")

    # approve (unlimited-token immediate pass)
    p_apr = subparsers.add_parser("approve", parents=[notify_parent],
                                  help="Immediate pass: approve pending request(s) now, no timeout wait")
    p_apr.add_argument("--id", dest="request_id", default=None, help="Approve a single apr_* request id")
    p_apr.add_argument("--all", dest="approve_all", action="store_true", help="Approve every PENDING request now")
    p_apr.add_argument("--topic", default=None, help="Register+approve a new request (with --action)")
    p_apr.add_argument("--action", default=None, help="Action for the new request")
    p_apr.add_argument("--recommended", default="PROCEED", help="Option selected for the new request")
    p_apr.add_argument("--caller", default="standby", help="Requesting agent id")

    # standby (auto-approval standby daemon)
    p_stb = subparsers.add_parser("standby", parents=[notify_parent],
                                  help="Standby daemon: watch inbox drops + expired requests, answer instantly")
    p_stb.add_argument("--interval", type=float, default=5.0, help="Poll interval in seconds (default: 5.0)")
    p_stb.add_argument("--iterations", type=int, default=None, help="Bounded run: stop after N cycles (default: run forever)")
    p_stb.add_argument("--daemon", action="store_true",
                       help="Launch standby hidden+detached (no console window) with "
                            "stdout/stderr captured to var/agent-approvals/standby.daemon.log")

    # watch
    p_watch = subparsers.add_parser("watch", help="Continuous background polling for auto-approvals")
    p_watch.add_argument("--interval", type=float, default=5.0, help="Poll interval in seconds (default: 5.0)")

    # eval
    p_eval = subparsers.add_parser("eval", parents=[notify_parent],
                                   help="Evaluate whether an action or text requires HOLD or can auto-approve")
    p_eval.add_argument("text", help="Action or question text to evaluate")

    # unblock
    p_unblock = subparsers.add_parser("unblock", parents=[notify_parent],
                                      help="Unblock a stalled/blocked task under Stuff2 anti-stall policy")
    p_unblock.add_argument("task_dir", help="Path or name of task directory (e.g. var/tool-composition-20261110-01a1c3c4)")
    p_unblock.add_argument("--reason", default=f"Stuff2 Anti-Stall: {DEFAULT_TIMEOUT_SEC}s timeout auto-approved", help="Reason for unblocking")

    # dispatch
    p_disp = subparsers.add_parser("dispatch", parents=[notify_parent],
                                     help="Autonomously dispatch a Devin brief without prompts")
    p_disp.add_argument("brief", help="Path or filename of PASTE_DEVIN_*.txt")
    p_disp.add_argument("--wait", action="store_true", help="Wait for Devin completion instead of --no-wait")

    # status
    subparsers.add_parser("status", help="Show current auto-approval status and history")

    args = parser.parse_args()

    global _NOTIFY_WINDOW
    if getattr(args, "notify_window", False):
        _NOTIFY_WINDOW = True

    if args.subcommand == "request":
        res = register_request(
            topic=args.topic,
            action=args.action,
            recommended=args.recommended,
            timeout_sec=args.timeout,
            caller=args.caller,
        )
        print(json.dumps(res, indent=2, ensure_ascii=False))
        if res.get("status") == "HOLD":
            emit_signal_window("HOLD", f"Request HOLD: {args.topic}",
                               str(res.get("reason", "")), hold=True)
        return 0 if res.get("ok") else 3

    elif args.subcommand == "approve":
        res = approve_now(
            request_id=args.request_id,
            topic=args.topic,
            action=args.action,
            recommended=args.recommended,
            caller=args.caller,
            approve_all=args.approve_all,
        )
        print(json.dumps(res, indent=2, ensure_ascii=False))
        if res.get("status") == "HOLD":
            return 3
        return 0 if res.get("ok") else 1

    elif args.subcommand == "standby":
        if getattr(args, "daemon", False):
            res = standby_daemonize(interval_sec=args.interval,
                                    notify_window=getattr(args, "notify_window", False))
            print(json.dumps(res, indent=2, ensure_ascii=False))
            if not res.get("ok"):
                emit_signal_window("ERROR", "Standby daemon launch failed",
                                   str(res.get("error", "")))
            return 0 if res.get("ok") else 1
        try:
            standby_loop(interval_sec=args.interval, max_iterations=args.iterations)
        except KeyboardInterrupt:
            print("\nStandby loop stopped by user.")
        return 0

    elif args.subcommand == "tick":
        res = tick_approvals()
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0

    elif args.subcommand == "watch":
        try:
            watch_loop(interval_sec=args.interval)
        except KeyboardInterrupt:
            print("\nWatch loop stopped by user.")
        return 0

    elif args.subcommand == "eval":
        res = evaluate_text(args.text)
        print(json.dumps(res, indent=2, ensure_ascii=False))
        if not res.get("auto_approve"):
            emit_signal_window("HOLD", f"Eval HOLD: {args.text[:80]}",
                               str(res.get("reason", "")), hold=True)
        return 0 if res.get("auto_approve") else 3

    elif args.subcommand == "unblock":
        res = unblock_task(args.task_dir, reason=args.reason)
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0 if res.get("ok") else 1

    elif args.subcommand == "dispatch":
        return dispatch_devin_auto(args.brief, no_wait=not args.wait)

    elif args.subcommand == "status":
        res = get_status()
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0

    return 0


if __name__ == "__main__":
    sys.exit(main())
