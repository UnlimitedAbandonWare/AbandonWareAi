#!/usr/bin/env python3
"""grok_agy_hook.py — Grok CLI 1.0.88 native hook: Antigravity (agy) lifecycle bridge.

Registered by .grok/hooks/agy-workflow-hooks.json for SessionStart,
UserPromptSubmit, PreToolUse, PostToolUse and Stop. The event arrives as one
JSON object on stdin; the hook always exits 0 (fail-open).

Behaviour per event:
  * Skip: exits silently (no stdout, no ledger write) when the event cwd or the
    hook's own cwd contains "grok-telegram" (separate Grok lane), or when
    AWX_AGY_WORKER_ORIGIN=devin (a Devin worker already is the agy lane).
  * SessionStart: prints observe-only {"systemMessage": ...}; only the
    top-level systemMessage is read for this event.
  * UserPromptSubmit: observe-only ledger append; stdout stays empty (an
    allowing hook's stdout is discarded anyway).
  * PreToolUse: observe-only ledger append; stdout stays empty (silent allow).
  * PostToolUse: prints {"hookSpecificOutput": {"hookEventName": "PostToolUse",
    "additionalContext": ...}} once per small set of returned-but-unsynthesized
    Devin batches. A backlog larger than NOTIFIED_CAP is one digest per
    fingerprint, not a rotating "fold each" order. Otherwise silent.
  * Stop: with GROK_AGY_STOP_GATE=1 and a genuine main-agent turn end
    (reason == "end_turn", no subagentType, stopHookActive falsy), a small
    unsynthesized set or a running fleet blocks once. A large synthesis
    backlog is checkpointed and does not block. Never blocks the session-end
    observe fire.

A "completed Devin batch" is data/agent-handoff/devin-sub/<task>/result.json
that parses and carries a "status"; it "needs synthesis" while the folder holds
none of: synthesis.json, synthesis.md, synthesized.marker, SYNTHESIZED. Only
results modified inside PENDING_MAX_AGE_S are surfaced.

Ledger: var/grok-agy-hooks/events.jsonl (rotated past EVENTS_CAP_BYTES) and
var/grok-agy-hooks/state.json (pending-scan cache + already-notified ids).

Test/debug env overrides: GROK_AGY_HOOK_LEDGER_DIR, GROK_AGY_HOOK_DEVIN_SUB.
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_LEDGER_DIR = ROOT / "var" / "grok-agy-hooks"
DEFAULT_DEVIN_SUB = ROOT / "data" / "agent-handoff" / "devin-sub"
DEFAULT_HANDOFF_DIR = ROOT / "data" / "agent-handoff"

HOOK_INPUT_LIMIT = 1024 * 1024
EVENTS_CAP_BYTES = 512 * 1024
MANIFEST_MAX_BYTES = 2 * 1024 * 1024
SCAN_TTL_S = 300
PENDING_MAX_AGE_S = 7 * 24 * 3600
PENDING_REPORT_MAX = 8
NOTIFIED_CAP = 500
SYNTH_STOP_BLOCK_MAX = 12
SYNTH_BACKLOG_DEFER = 24
FLEET_SIG_CAP = 64
SYNTH_MARKERS = ("synthesis.json", "synthesis.md", "synthesized.marker", "SYNTHESIZED")
_AUTH_BLOCK_RE = re.compile(r"\b(401|403|429)\b|rate_limit|auth|stop_no_retry", re.I)

_EVENT_ALIASES = {
    "sessionstart": "SessionStart",
    "session_start": "SessionStart",
    "userpromptsubmit": "UserPromptSubmit",
    "user_prompt_submit": "UserPromptSubmit",
    "pretooluse": "PreToolUse",
    "pre_tool_use": "PreToolUse",
    "posttooluse": "PostToolUse",
    "post_tool_use": "PostToolUse",
    "stop": "Stop",
}


def ledger_dir() -> Path:
    return Path(os.environ.get("GROK_AGY_HOOK_LEDGER_DIR") or DEFAULT_LEDGER_DIR)


def devin_sub_dir() -> Path:
    return Path(os.environ.get("GROK_AGY_HOOK_DEVIN_SUB") or DEFAULT_DEVIN_SUB)


def handoff_dir() -> Path:
    return Path(os.environ.get("GROK_AGY_HOOK_HANDOFF_DIR") or DEFAULT_HANDOFF_DIR)


def context_json_path() -> Path:
    override = os.environ.get("GROK_AGY_HOOK_CONTEXT_JSON")
    return Path(override) if override else (handoff_dir() / "grok-agy-context" / "latest.json")


def utcnow() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def read_event() -> dict:
    try:
        raw = sys.stdin.buffer.read(HOOK_INPUT_LIMIT + 1)
        if not raw or len(raw) > HOOK_INPUT_LIMIT:
            return {}
        event = json.loads(raw)
        return event if isinstance(event, dict) else {}
    except Exception:
        return {}


def event_name(event: dict) -> str:
    for key in ("hook_event_name", "hookEventName"):
        value = event.get(key)
        if isinstance(value, str) and value:
            name = _EVENT_ALIASES.get(value.lower())
            if name:
                return name
    env_name = os.environ.get("GROK_HOOK_EVENT", "")
    return _EVENT_ALIASES.get(env_name.lower(), "")


def event_cwd(event: dict) -> str:
    for key in ("cwd", "workspaceRoot", "workspace_root"):
        value = event.get(key)
        if isinstance(value, str) and value:
            return value
    return os.getcwd()


def skipped(event: dict) -> bool:
    if (os.environ.get("AWX_AGY_WORKER_ORIGIN") or "").strip().lower() == "devin":
        return True
    haystacks = (event_cwd(event), os.getcwd())
    return any("grok-telegram" in (h or "").lower() for h in haystacks)


def log_event(event: dict, name: str, note: str = "") -> None:
    try:
        directory = ledger_dir()
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / "events.jsonl"
        try:
            if path.stat().st_size > EVENTS_CAP_BYTES:
                path.replace(directory / "events.1.jsonl")
        except OSError:
            pass
        record = {
            "ts": utcnow(),
            "event": name or "unknown",
            "session": event.get("sessionId") or event.get("session_id") or "",
            "prompt": event.get("promptId") or "",
            "tool": event.get("toolName") or event.get("tool_name") or "",
            "note": note[:200],
        }
        with path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(record, ensure_ascii=False) + "\n")
    except OSError:
        pass


def load_state() -> dict:
    try:
        state = json.loads((ledger_dir() / "state.json").read_text(encoding="utf-8"))
        return state if isinstance(state, dict) else {}
    except (OSError, ValueError):
        return {}


def save_state(state: dict) -> None:
    try:
        directory = ledger_dir()
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / "state.json"
        temp = path.with_name("state.json.tmp")
        temp.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
        temp.replace(path)
    except OSError:
        pass


def completed_unsynthesized_batches() -> list:
    """devin-sub/<task>/result.json carrying a status and no synthesis marker."""
    base = devin_sub_dir()
    cutoff = time.time() - PENDING_MAX_AGE_S
    pending = []
    try:
        children = sorted(p for p in base.iterdir() if p.is_dir())
    except OSError:
        return pending
    for child in children:
        try:
            result_path = child / "result.json"
            if not result_path.is_file() or result_path.stat().st_mtime < cutoff:
                continue
            if any((child / marker).exists() for marker in SYNTH_MARKERS):
                continue
            result = json.loads(result_path.read_text(encoding="utf-8", errors="replace"))
        except (OSError, ValueError):
            continue
        if isinstance(result, dict) and result.get("status"):
            pending.append(child.name)
    return pending


def pending_synthesis(force: bool = False) -> tuple:
    """(pending ids, state) — refreshes the scan at most every SCAN_TTL_S."""
    state = load_state()
    scanned_at = state.get("scanned_at") or 0
    if not force and isinstance(scanned_at, (int, float)) and time.time() - scanned_at < SCAN_TTL_S:
        cached = state.get("pending")
        if isinstance(cached, list):
            return [str(item) for item in cached], state
    pending = completed_unsynthesized_batches()
    state["pending"] = pending
    state["scanned_at"] = time.time()
    save_state(state)
    return pending, state


def _sample_ids(pending: list) -> str:
    shown = pending[:PENDING_REPORT_MAX]
    suffix = f" (+{len(pending) - len(shown)} more)" if len(pending) > len(shown) else ""
    return f"{', '.join(shown)}{suffix}"


def _backlog_digest(pending: list) -> str:
    if not pending:
        return "0"
    return f"{len(pending)}:{pending[0]}:{pending[-1]}"


def _remember_backlog(state: dict, pending: list) -> None:
    """Checkpoint count + sample. A later session resumes from this, not a rescan order."""
    state["backlog_checkpoint"] = {
        "count": len(pending),
        "sample": pending[:PENDING_REPORT_MAX],
        "resume": "consume only when a later user goal names synthesis",
        "ts": utcnow(),
    }


def _fresh_pending(pending: list, state: dict) -> tuple:
    """(fresh ids, backlog_mode). Above NOTIFIED_CAP, notify once per digest.

    A deferred backlog that only drifts a little stays quiet. Re-announce when
    the count moves by 5% or more, or when the fingerprint is new.
    """
    if len(pending) > NOTIFIED_CAP:
        prev = state.get("backlog_checkpoint")
        prev_count = prev.get("count") if isinstance(prev, dict) else None
        if isinstance(prev_count, int) and prev_count > SYNTH_BACKLOG_DEFER:
            if abs(len(pending) - prev_count) * 20 <= prev_count:
                return [], True
        digest = _backlog_digest(pending)
        if state.get("backlog_digest") == digest:
            return [], True
        return list(pending), True
    notified = state.get("notified")
    notified = notified if isinstance(notified, list) else []
    return [task for task in pending if task not in notified], False


def synthesis_text(pending: list) -> str:
    ids = _sample_ids(pending)
    if len(pending) > SYNTH_BACKLOG_DEFER:
        return (
            f"synth_backlog={len(pending)} deferred (sample {ids}). "
            "A result.json is a returned result, not acceptance. "
            "Do not fold each batch and do not re-analyze this backlog. "
            "Continue the current user goal. Resume only if a later goal names synthesis; "
            "checkpoint is this count plus the sample."
        )
    return (
        f"{len(pending)} completed Devin batch(es) returned a result without a synthesis marker: "
        f"{ids}. A result file is not acceptance. "
        "Synthesize only when that batch is the current goal; otherwise checkpoint and continue."
    )


def _fleet_advice(fleets: list) -> str:
    idle = any(f.get("registered_not_running") for f in fleets)
    moving = any(f.get("active_non_terminal") and not f.get("registered_not_running") for f in fleets)
    if idle and moving:
        return (
            "reg is registration, run is execution, acc is acceptance. "
            "Advance running lanes; a pending registration is not done."
        )
    if idle:
        return "pending/registered is not execution; continue the current goal or checkpoint."
    return "pulse/advance existing manifests via agy_fleet."


def context_pack_status() -> str:
    """Read-only age digest of grok-agy-context/latest.json."""
    path = context_json_path()
    try:
        if not path.is_file() or path.stat().st_size > MANIFEST_MAX_BYTES:
            return "context_pack=missing"
        doc = json.loads(path.read_text(encoding="utf-8", errors="replace"))
        ts = str(doc.get("generatedAtUtc") or "").strip() if isinstance(doc, dict) else ""
        if not ts:
            return "context_pack=unknown"
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        age_s = max(0, int(time.time() - dt.timestamp()))
        return f"context_pack={age_s // 60}m" if age_s >= 60 else f"context_pack={age_s}s"
    except Exception:
        return "context_pack=missing"


def _read_continuity_token(manifest_path: Path, doc: dict) -> tuple[str, bool]:
    """Return (continuity_tag, is_inactive) for sibling state.md under codex-autonomy."""
    if manifest_path.parent.parent.name != "codex-autonomy":
        return "", False
    state_md = manifest_path.parent / "state.md"
    try:
        if not state_md.is_file() or state_md.stat().st_size > 256 * 1024:
            return "", False
        raw = state_md.read_text(encoding="utf-8", errors="replace")
        idx = raw.find("{")
        if idx < 0:
            return "", False
        cont = json.loads(raw[idx:])
        if not isinstance(cont, dict) or cont.get("schemaVersion") != "awx.task-continuity.v1":
            return "", False
        c_ref = str(cont.get("instructionRef") or "").strip()
        m_ref = str(doc.get("instructionRef") or "").strip()
        if c_ref and m_ref and c_ref != m_ref:
            return "cont=unmatched", False
        status = str(cont.get("taskStatus") or "active").strip().lower() or "active"
        rev = cont.get("revision") if cont.get("revision") is not None else "?"
        inactive = status in ("paused", "cancelled", "canceled", "completed", "done")
        return f"cont=bound:{status}:r{rev}", inactive
    except Exception:
        return "cont=unreadable", False


def _inspect_manifest(path: Path) -> dict | None:
    try:
        if not path.is_file() or path.stat().st_size > MANIFEST_MAX_BYTES:
            return None
        doc = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError):
        return None
    if not isinstance(doc, dict) or doc.get("schema") != "devin-fleet-progress/v1":
        return None
    jobs = doc.get("jobs")
    if not isinstance(jobs, dict) or not jobs:
        return None
    total = len(jobs)
    acc = sum(1 for j in jobs.values() if isinstance(j, dict) and (j.get("stage") == "PASS" or j.get("accepted") is True))
    run = sum(1 for j in jobs.values() if isinstance(j, dict) and j.get("state") == "RUNNING")
    pend = sum(1 for j in jobs.values() if isinstance(j, dict) and j.get("state") in ("PENDING", "READY"))
    done = sum(1 for j in jobs.values() if isinstance(j, dict) and (j.get("stage") == "PASS" or j.get("state") == "DONE"))
    reg = sum(1 for j in jobs.values() if isinstance(j, dict) and j.get("run_id"))
    blocked_auth = (
        total > 0
        and done < total
        and run == 0
        and pend == 0
        and all(
            isinstance(j, dict)
            and (
                j.get("stage") == "PASS"
                or j.get("state") == "DONE"
                or bool(_AUTH_BLOCK_RE.search(f"{j.get('stage','')} {j.get('state','')} {j.get('reason','')}"))
            )
            for j in jobs.values()
        )
    )
    cont_token, cont_inactive = _read_continuity_token(path, doc)
    active_non_terminal = (done < total) and not blocked_auth and not cont_inactive
    parts = [f"run={run}", f"pend={pend}", f"reg={reg}", f"acc={acc}/{total}"]
    if cont_token:
        parts.append(cont_token)
    summary = f"{path.name}({','.join(parts)})"
    sig = f"{path.name}:{total}:{acc}:{run}:{pend}:{reg}:{done}:{cont_token}:{int(active_non_terminal)}"
    return {
        "name": path.name,
        "summary": summary,
        "sig": sig,
        "active": done < total,
        "active_non_terminal": active_non_terminal,
        "registered_not_running": reg > 0 and run == 0 and pend > 0,
    }


def scan_fleet_manifests() -> list[dict]:
    base = handoff_dir()
    candidates = []
    for pattern in (base / "devin-fleet", base / "codex-autonomy"):
        try:
            if pattern.name == "devin-fleet" and pattern.is_dir():
                candidates.extend(sorted(pattern.glob("*.fleet-progress.json")))
            elif pattern.name == "codex-autonomy" and pattern.is_dir():
                candidates.extend(sorted(pattern.glob("*/*.fleet-progress.json")))
        except OSError:
            continue
    rows = []
    for path in candidates:
        info = _inspect_manifest(path)
        if info:
            rows.append(info)
    return rows


def handle_session_start(event: dict) -> None:
    log_event(event, "SessionStart")
    pending, state = pending_synthesis()
    session = str(event.get("sessionId") or event.get("session_id") or "")
    if session:
        now = time.time()
        seen = state.get("session_started")
        seen = seen if isinstance(seen, dict) else {}
        seen = {k: v for k, v in seen.items() if isinstance(v, (int, float)) and now - v < 60}
        if session in seen:
            return
        seen[session] = now
        state["session_started"] = dict(list(seen.items())[-64:])
        save_state(state)
    gate = "on" if os.environ.get("GROK_AGY_STOP_GATE") == "1" else "off"
    budget_key = hashlib.sha256(session.encode("utf-8")).hexdigest()[:24] if session else ""
    session = session or "?"
    mode = "deferred" if len(pending) > SYNTH_BACKLOG_DEFER else "actionable"
    if mode == "deferred":
        _remember_backlog(state, pending)
        save_state(state)
    fleets = [f for f in scan_fleet_manifests() if f["active"]]
    fleet_part = f"fleet_active={len(fleets)}"
    if fleets:
        fleet_part += " [" + ", ".join(f["summary"] for f in fleets[:3]) + "]"
    message = (
        f"agy-hooks: grok native lifecycle active (session {str(session)[:8]}, "
        f"stop_gate={gate}, ledger=var/grok-agy-hooks/, "
        f"pending_devin_synthesis={len(pending)}:{mode}, "
        f"{context_pack_status()}, {fleet_part}, "
        f"orchestration_session_key={budget_key or 'unavailable'})"
    )
    print(json.dumps({"systemMessage": message}))


def handle_user_prompt_submit(event: dict) -> None:
    log_event(event, "UserPromptSubmit")


def handle_pre_tool_use(event: dict) -> None:
    log_event(event, "PreToolUse")


def handle_post_tool_use(event: dict) -> None:
    pending, state = pending_synthesis()
    fresh, backlog = _fresh_pending(pending, state)
    fleets = scan_fleet_manifests()
    prev_sigs = state.get("fleet_signatures")
    prev_sigs = prev_sigs if isinstance(prev_sigs, dict) else {}
    changed_fleets = [f for f in fleets if prev_sigs.get(f["name"]) != f["sig"]]
    log_event(event, "PostToolUse", note=f"pending={len(pending)} fresh={len(fresh)} fleets={len(changed_fleets)}")
    if not fresh and not changed_fleets:
        return
    if fresh:
        if backlog:
            state["backlog_digest"] = _backlog_digest(pending)
            _remember_backlog(state, pending)
        else:
            notified = state.get("notified")
            notified = notified if isinstance(notified, list) else []
            state["notified"] = (notified + fresh)[-NOTIFIED_CAP:]
    if changed_fleets:
        merged = dict(prev_sigs)
        for f in fleets:
            merged[f["name"]] = f["sig"]
        state["fleet_signatures"] = dict(list(merged.items())[-FLEET_SIG_CAP:])
    save_state(state)
    chunks = []
    if fresh:
        chunks.append(synthesis_text(pending if backlog else fresh))
    if changed_fleets:
        shown = "; ".join(f["summary"] for f in changed_fleets[:4])
        chunks.append(f"fleet state transition: {shown} — {_fleet_advice(changed_fleets)}")
    print(json.dumps({
        "hookSpecificOutput": {
            "hookEventName": "PostToolUse",
            "additionalContext": " ".join(chunks),
        }
    }))


def handle_stop(event: dict) -> None:
    reason = event.get("reason")
    log_event(event, "Stop", note=f"reason={reason}")
    if reason != "end_turn":
        return
    if event.get("subagentType"):
        return
    if os.environ.get("GROK_AGY_STOP_GATE") != "1":
        return
    stop_active = event.get("stopHookActive")
    if stop_active is None:
        stop_active = event.get("stop_hook_active")
    if stop_active:
        return
    pending, state = pending_synthesis(force=True)
    if pending and len(pending) <= SYNTH_STOP_BLOCK_MAX:
        print(json.dumps({
            "decision": "block",
            "reason": synthesis_text(pending) + " (GROK_AGY_STOP_GATE=1; unset it to finish now.)",
        }))
        return
    if pending and len(pending) > SYNTH_STOP_BLOCK_MAX:
        _remember_backlog(state, pending)
        if len(pending) > NOTIFIED_CAP:
            state["backlog_digest"] = _backlog_digest(pending)
        save_state(state)
    actionable = [f for f in scan_fleet_manifests() if f["active_non_terminal"]]
    if not actionable:
        return
    sig = "|".join(f["sig"] for f in actionable)
    if state.get("stop_fleet_sig") == sig:
        return
    state["stop_fleet_sig"] = sig
    save_state(state)
    print(json.dumps({
        "decision": "block",
        "reason": "Active fleet work remaining: " + "; ".join(f["summary"] for f in actionable[:4])
                  + ". Pulse/advance existing run IDs before stopping (GROK_AGY_STOP_GATE=1).",
    }))


def main() -> int:
    event = read_event()
    if skipped(event):
        return 0
    name = event_name(event)
    handlers = {
        "SessionStart": handle_session_start,
        "UserPromptSubmit": handle_user_prompt_submit,
        "PreToolUse": handle_pre_tool_use,
        "PostToolUse": handle_post_tool_use,
        "Stop": handle_stop,
    }
    handler = handlers.get(name)
    if handler:
        handler(event)
    else:
        log_event(event, name or "unknown")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:
        try:
            print(f"grok_agy_hook fail-open: {type(error).__name__}", file=sys.stderr)
        except Exception:
            pass
        sys.exit(0)
