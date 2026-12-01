#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Stand-in decisions for the existing Devin host queue.

devin_dispatch already waits out account_cooldown_wait / model_cooldown_wait.
tf_fallback already returns provider_limit_no_replay and does not relaunch
that quota. This module does not start Devin, Codex, or any provider call.
It picks a stand-in lane, stores a short context pack, and admits a Devin
return only after the provider time, one start at a time.

Edit claims stay on central_exec_coordinator. Overlap here guards only the
handoff ledger (same prefix rule as central_exec_coordinator.overlap).
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
from pathlib import Path
import sys
from typing import Any, Dict, List, Optional, Tuple

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, OSError):
    pass

REPO = Path(__file__).resolve().parents[1]
DEFAULT_TRACE = REPO / "data" / "agent-handoff" / "complement-trace"
HOST_COOLDOWN = Path(r"C:\Users\nninn\grokbot-tools\devin-dispatch\ratelimit-cooldown.json")
DEVIN_CAP = 10
SOL_CAP = 2
GROK_CAP = 4
MCP_CAP = 8
SCHEMA = "agent-complement/v1"
_BLOCK = (".env", "auth.json", ".secrets", "secret", "token", "credential")


def fresh_state() -> Dict[str, Any]:
    return {
        "schema": SCHEMA,
        "cooldownUntilUtc": None,
        "authHold": False,
        "recovery": False,
        "healthyReturns": 0,
        "probeRunId": None,
        "devinLive": 0,
        "solLive": 0,
        "grokLive": 0,
        "mcpLive": 0,
        "devinCalls": 0,
        "active": [],
        "seenRuns": [],
    }


def _copy(state: Dict[str, Any]) -> Dict[str, Any]:
    return json.loads(json.dumps(state))


def _parse(text: Optional[str]) -> Optional[dt.datetime]:
    if not text:
        return None
    raw = str(text).strip().replace("Z", "+00:00")
    parsed = dt.datetime.fromisoformat(raw)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    return parsed.astimezone(dt.timezone.utc)


def _iso(when: dt.datetime) -> str:
    return when.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _event_now(event: Dict[str, Any]) -> dt.datetime:
    parsed = _parse(event.get("now"))
    return parsed or dt.datetime.now(dt.timezone.utc)


def _clip(text: Any, limit: int) -> str:
    raw = " ".join(str(text or "").split())
    if len(raw) <= limit:
        return raw
    return raw[: limit - 1] + "…"


def _canon(path_text: str) -> Optional[str]:
    text = str(path_text or "").strip().replace("\\", "/")
    if not text or text.startswith("/") or ":" in text:
        return None
    parts = [p for p in text.split("/") if p not in ("", ".")]
    if not parts or any(p == ".." or p.lower() == ".git" for p in parts):
        return None
    lowered = "/".join(parts).lower()
    if any(flag in lowered for flag in _BLOCK):
        return None
    return lowered


def _overlap(left: str, right: str) -> bool:
    return left == right or left.startswith(right + "/") or right.startswith(left + "/")


def _task_files(task: Dict[str, Any]) -> Tuple[List[str], int]:
    kept: List[str] = []
    dropped = 0
    for item in task.get("files") or []:
        canon = _canon(item)
        if not canon:
            dropped += 1
            continue
        if canon not in kept:
            kept.append(canon)
        if len(kept) >= 8:
            break
    return kept, dropped


def _collides(state: Dict[str, Any], files: List[str]) -> Optional[str]:
    for row in state["active"]:
        for owned in row.get("files") or []:
            for wanted in files:
                if _overlap(owned, wanted):
                    return row["id"]
    return None


def _difficulty(task: Dict[str, Any], files: List[str]) -> str:
    named = str(task.get("difficulty") or "").lower()
    if named in ("low", "medium", "high"):
        return named
    if str(task.get("access") or "") == "edit" and len(files) >= 3:
        return "high"
    if task.get("mcpOk"):
        return "medium"
    return "low"


def compress_context(task: Dict[str, Any], files: List[str], dropped: int) -> Dict[str, Any]:
    opens = [_clip(item, 120) for item in (task.get("open") or []) if str(item).strip()][:6]
    pack = {
        "goal": _clip(task.get("goal"), 400),
        "files": files,
        "progress": _clip(task.get("progress"), 240),
        "verify": _clip(task.get("verify"), 240),
        "open": opens,
        "redactedFiles": dropped,
        "originRun": _clip(task.get("runId") or task.get("originRun"), 80),
    }
    pack["contextIncomplete"] = not (pack["goal"] and pack["files"])
    return pack


def allowed_live(state: Dict[str, Any], now: dt.datetime) -> int:
    if state.get("authHold"):
        return 0
    if state.get("recovery") and not state.get("cooldownUntilUtc"):
        return 0
    until = _parse(state.get("cooldownUntilUtc"))
    if until and now < until:
        return 0
    if not state.get("recovery"):
        return DEVIN_CAP
    if state.get("probeRunId") and int(state.get("healthyReturns") or 0) == 0:
        return int(state.get("devinLive") or 0)
    return min(DEVIN_CAP, 1 + int(state.get("healthyReturns") or 0))


def _lane_order(difficulty: str, mcp_ok: bool) -> List[str]:
    if difficulty == "high":
        order = ["sol", "mcp", "grok-cli"]
    elif difficulty == "medium":
        order = ["mcp", "grok-cli", "sol"]
    else:
        order = ["grok-cli", "mcp", "sol"]
    if not mcp_ok:
        order = [lane for lane in order if lane != "mcp"]
    return order


def _lane_room(state: Dict[str, Any], lane: str) -> bool:
    if lane == "sol":
        return int(state["solLive"]) < SOL_CAP
    if lane == "grok-cli":
        return int(state["grokLive"]) < GROK_CAP
    if lane == "mcp":
        return int(state["mcpLive"]) < MCP_CAP
    return False


def _base(action: str, reason: str, now: dt.datetime, **extra: Any) -> Dict[str, Any]:
    row = {
        "schema": SCHEMA,
        "action": action,
        "reason": reason,
        "atUtc": _iso(now),
        "devinCall": False,
        "lane": None,
    }
    row.update(extra)
    return row


def _hold_reason(state: Dict[str, Any], now: dt.datetime) -> str:
    if state.get("authHold"):
        return "auth_no_retry"
    if state.get("recovery") and not state.get("cooldownUntilUtc"):
        return "retry_after_unstated"
    until = _parse(state.get("cooldownUntilUtc"))
    if until and now < until:
        return "cooldown"
    if state.get("probeRunId") and int(state.get("healthyReturns") or 0) == 0:
        return "probe_unconfirmed"
    if int(state.get("devinLive") or 0) >= DEVIN_CAP:
        return "global_cap"
    return "recovery_width"


def _admit(state: Dict[str, Any], event: Dict[str, Any], kind: str) -> Dict[str, Any]:
    now = _event_now(event)
    if int(state["devinLive"]) >= allowed_live(state, now) or int(state["devinLive"]) >= DEVIN_CAP:
        reason = _hold_reason(state, now)
        until = state.get("cooldownUntilUtc")
        return _base("queue_devin", reason, now, untilUtc=until, devinLive=state["devinLive"],
                     allowedLive=allowed_live(state, now))
    state["devinLive"] = int(state["devinLive"]) + 1
    state["devinCalls"] = int(state["devinCalls"]) + 1
    probe = kind == "return_probe" and int(state.get("healthyReturns") or 0) == 0
    run_id = _clip(event.get("runId") or ("probe" if probe else "admit"), 80)
    if probe:
        state["probeRunId"] = run_id
    action = "return_probe" if probe else ("return_expand" if kind == "return_probe" else kind)
    return _base(action, action, now, devinCall=True, lane="devin", runId=run_id,
                 devinLive=state["devinLive"], allowedLive=allowed_live(state, now))


def _activate(state: Dict[str, Any], lane: str, files: List[str], run_id: str) -> str:
    handoff_id = "ho-%s-%s" % (lane, len(state["active"]) + 1)
    state["active"].append({"id": handoff_id, "lane": lane, "files": files, "runId": run_id})
    if lane == "sol":
        state["solLive"] = int(state["solLive"]) + 1
    elif lane == "grok-cli":
        state["grokLive"] = int(state["grokLive"]) + 1
    elif lane == "mcp":
        state["mcpLive"] = int(state["mcpLive"]) + 1
    return handoff_id


def _provider_limit(state: Dict[str, Any], event: Dict[str, Any]) -> Dict[str, Any]:
    now = _event_now(event)
    run_id = _clip(event.get("runId") or "", 80)
    if run_id and run_id in state["seenRuns"]:
        return _base("duplicate_hold", "duplicate_run", now, runId=run_id)
    if run_id:
        state["seenRuns"].append(run_id)
    kind = "auth" if str(event.get("kind") or "") == "auth" else "rate_limit"
    if kind == "rate_limit":
        until = _parse(event.get("retryAfterUtc"))
        if until:
            state["cooldownUntilUtc"] = _iso(until)
        state["recovery"] = True
    elif event.get("accountScope"):
        state["authHold"] = True
    if event.get("releaseLive") and int(state["devinLive"]) > 0:
        state["devinLive"] = int(state["devinLive"]) - 1
    task = dict(event.get("task") or {})
    task["runId"] = run_id
    files, dropped = _task_files(task)
    owner = _collides(state, files)
    if owner:
        return _base("collision_hold", "path_overlap", now, runId=run_id, conflictsWith=owner,
                     limitKind=kind, untilUtc=state.get("cooldownUntilUtc"))
    difficulty = _difficulty(task, files)
    chosen = None
    for lane in _lane_order(difficulty, bool(task.get("mcpOk"))):
        if _lane_room(state, lane):
            chosen = lane
            break
    pack = compress_context(task, files, dropped)
    if not chosen:
        return _base("standin_saturated", "lanes_full", now, runId=run_id, pack=pack,
                     limitKind=kind, untilUtc=state.get("cooldownUntilUtc"), difficulty=difficulty)
    handoff_id = _activate(state, chosen, files, run_id)
    action = "handoff_no_replay" if kind == "auth" else "handoff"
    return _base(action, kind, now, lane=chosen, handoffId=handoff_id, runId=run_id,
                 pack=pack, difficulty=difficulty, limitKind=kind,
                 untilUtc=state.get("cooldownUntilUtc"), devinLive=state["devinLive"])


def _probe_result(state: Dict[str, Any], event: Dict[str, Any]) -> Dict[str, Any]:
    now = _event_now(event)
    if not state.get("probeRunId"):
        return _base("probe_ignored", "no_open_probe", now)
    state["probeRunId"] = None
    if int(state["devinLive"]) > 0:
        state["devinLive"] = int(state["devinLive"]) - 1
    if not event.get("healthy"):
        return _base("probe_unhealthy", "probe_unhealthy", now, devinLive=state["devinLive"],
                     allowedLive=allowed_live(state, now))
    state["healthyReturns"] = int(state["healthyReturns"]) + 1
    return _base("probe_healthy", "probe_healthy", now, devinLive=state["devinLive"],
                 healthyReturns=state["healthyReturns"], allowedLive=allowed_live(state, now))


def _run_healthy(state: Dict[str, Any], event: Dict[str, Any]) -> Dict[str, Any]:
    now = _event_now(event)
    state["healthyReturns"] = int(state["healthyReturns"]) + 1
    if int(state["devinLive"]) > 0:
        state["devinLive"] = int(state["devinLive"]) - 1
    return _base("run_healthy", "run_healthy", now, healthyReturns=state["healthyReturns"],
                 allowedLive=allowed_live(state, _event_now(event)), devinLive=state["devinLive"])


def _release(state: Dict[str, Any], event: Dict[str, Any]) -> Dict[str, Any]:
    now = _event_now(event)
    target = str(event.get("id") or "")
    kept = []
    released = None
    for row in state["active"]:
        if row["id"] == target and released is None:
            released = row
            continue
        kept.append(row)
    state["active"] = kept
    if released:
        lane = released["lane"]
        key = {"sol": "solLive", "grok-cli": "grokLive", "mcp": "mcpLive"}.get(lane)
        if key and int(state[key]) > 0:
            state[key] = int(state[key]) - 1
    return _base("released" if released else "release_miss", "release", now, id=target)


def apply_event(state: Dict[str, Any], event: Dict[str, Any]) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    state = _copy(state)
    kind = str(event.get("type") or "")
    now = _event_now(event)
    if kind == "provider_limit":
        decision = _provider_limit(state, event)
    elif kind == "admit":
        decision = _admit(state, event, "admit")
    elif kind == "return_probe":
        decision = _admit(state, event, "return_probe")
    elif kind == "probe_result":
        decision = _probe_result(state, event)
    elif kind == "run_healthy":
        decision = _run_healthy(state, event)
    elif kind == "auth_cleared":
        state["authHold"] = False
        decision = _base("auth_cleared", "auth_cleared", now)
    elif kind == "release":
        decision = _release(state, event)
    elif kind == "set_live":
        state["devinLive"] = max(0, int(event.get("devinLive") or 0))
        decision = _base("set_live", "host_count", now, devinLive=state["devinLive"])
    else:
        decision = _base("ignored", "unknown_event", now)
    decision["devinCalls"] = int(state["devinCalls"])
    decision["allowedLive"] = allowed_live(state, now)
    return state, decision


def _check(ok: bool, name: str, decision: Dict[str, Any], failed: List[str]) -> None:
    if not ok:
        failed.append(name + ":" + str(decision.get("action")) + "/" + str(decision.get("reason")))


def run_cycle(t0: Optional[dt.datetime] = None) -> Dict[str, Any]:
    """Synthetic 429 cycle. No provider call is made."""
    t0 = t0 or dt.datetime(2026, 11, 29, 0, 0, tzinfo=dt.timezone.utc)
    until = t0 + dt.timedelta(seconds=300)
    state = fresh_state()
    state["devinLive"] = 10
    failed: List[str] = []
    steps: List[Dict[str, Any]] = []

    def fire(event: Dict[str, Any], name: str, pred) -> Dict[str, Any]:
        nonlocal state
        state, decision = apply_event(state, event)
        steps.append({"name": name, "action": decision["action"], "reason": decision["reason"],
                       "lane": decision.get("lane"), "devinCall": decision["devinCall"]})
        _check(pred(decision, state), name, decision, failed)
        return decision

    high = {"goal": "keep the queue moving while Devin is cooling",
            "files": ["scripts/agent_complement_admit.py"], "difficulty": "high",
            "progress": "dispatcher already pauses on account cooldown",
            "verify": "unit cycle, no live provider", "open": ["wire tf no-replay hook"],
            "mcpOk": True}
    fire({"type": "admit", "now": _iso(t0), "runId": "extra"},
         "global_cap", lambda d, s: d["action"] == "queue_devin" and d["reason"] == "global_cap" and not d["devinCall"])
    fire({"type": "provider_limit", "now": _iso(t0), "kind": "rate_limit", "runId": "run-high",
          "retryAfterUtc": _iso(until), "releaseLive": True, "task": high},
         "handoff_sol", lambda d, s: d["action"] == "handoff" and d["lane"] == "sol" and not d["devinCall"]
         and d["pack"]["goal"] and d["pack"]["files"] and d["pack"]["progress"] and d["pack"]["verify"] and d["pack"]["open"])
    fire({"type": "provider_limit", "now": _iso(t0), "kind": "rate_limit", "runId": "run-med",
          "retryAfterUtc": _iso(until), "task": {"goal": "read a local receipt", "files": ["scripts/devin_fleet_orchestrate.py"],
                                                 "difficulty": "medium", "mcpOk": True, "progress": "queued", "verify": "not_run", "open": ["pulse"]}},
         "handoff_mcp", lambda d, s: d["lane"] == "mcp" and not d["devinCall"])
    fire({"type": "provider_limit", "now": _iso(t0), "kind": "rate_limit", "runId": "run-low",
          "retryAfterUtc": _iso(until), "task": {"goal": "summarize the trace", "files": ["docs/PROJECT_STATUS.md"],
                                                 "difficulty": "low", "progress": "notes only", "verify": "not_run", "open": ["one line"]}},
         "handoff_grok", lambda d, s: d["lane"] == "grok-cli" and not d["devinCall"])
    fire({"type": "provider_limit", "now": _iso(t0), "kind": "rate_limit", "runId": "run-high-2",
          "retryAfterUtc": _iso(until), "task": dict(high, files=["scripts/test_agent_complement_admit.py"])},
         "second_sol", lambda d, s: d["lane"] == "sol" and s["solLive"] == SOL_CAP)
    fire({"type": "provider_limit", "now": _iso(t0), "kind": "rate_limit", "runId": "run-high-3",
          "retryAfterUtc": _iso(until), "task": dict(high, files=["scripts/agy_fleet_mcp.py"])},
         "sol_ceiling", lambda d, s: d["lane"] != "sol" and d["lane"] != "devin" and not d["devinCall"])
    fire({"type": "provider_limit", "now": _iso(t0), "kind": "rate_limit", "runId": "run-clash",
          "retryAfterUtc": _iso(until), "task": dict(high)},
         "collision", lambda d, s: d["action"] == "collision_hold" and not d["devinCall"])
    fire({"type": "provider_limit", "now": _iso(t0), "kind": "auth", "runId": "run-auth",
          "accountScope": False, "task": {"goal": "do not replay the 401", "files": ["scripts/agy_devin.py"],
                                          "difficulty": "low", "progress": "auth stopped", "verify": "not_run", "open": ["classify"]}},
         "auth_no_replay", lambda d, s: d["action"] == "handoff_no_replay" and not d["devinCall"])
    held_calls = int(state["devinCalls"])
    fire({"type": "set_live", "now": _iso(t0), "devinLive": 0},
         "fleet_stopped", lambda d, s: s["devinLive"] == 0)
    fire({"type": "return_probe", "now": _iso(t0 + dt.timedelta(seconds=10)), "runId": "probe-1"},
         "early_return", lambda d, s: d["reason"] == "cooldown" and not d["devinCall"] and s["devinCalls"] == held_calls)
    fire({"type": "return_probe", "now": _iso(until + dt.timedelta(seconds=1)), "runId": "probe-1"},
         "one_probe", lambda d, s: d["action"] == "return_probe" and d["devinCall"] and s["devinCalls"] == held_calls + 1 and s["devinLive"] == 1)
    fire({"type": "return_probe", "now": _iso(until + dt.timedelta(seconds=2)), "runId": "probe-2"},
         "second_blocked", lambda d, s: d["reason"] == "probe_unconfirmed" and not d["devinCall"])
    fire({"type": "probe_result", "now": _iso(until + dt.timedelta(seconds=30)), "healthy": True},
         "healthy", lambda d, s: d["action"] == "probe_healthy" and d["allowedLive"] == 2 and s["devinLive"] == 0)
    fire({"type": "return_probe", "now": _iso(until + dt.timedelta(seconds=31)), "runId": "expand-1"},
         "expand_one", lambda d, s: d["devinCall"] and s["devinLive"] == 1)
    fire({"type": "return_probe", "now": _iso(until + dt.timedelta(seconds=32)), "runId": "expand-2"},
         "expand_two", lambda d, s: d["devinCall"] and s["devinLive"] == 2)
    fire({"type": "return_probe", "now": _iso(until + dt.timedelta(seconds=33)), "runId": "expand-3"},
         "width_holds", lambda d, s: d["reason"] == "recovery_width" and not d["devinCall"] and s["devinLive"] == 2)
    return {
        "ok": not failed,
        "failed": failed,
        "steps": steps,
        "devinCallsDuringHold": held_calls,
        "final": {"devinLive": state["devinLive"], "allowedLive": allowed_live(state, until + dt.timedelta(seconds=33)),
                  "solLive": state["solLive"], "healthyReturns": state["healthyReturns"], "devinCalls": state["devinCalls"]},
    }


def host_cooldown_until(path: Path = HOST_COOLDOWN) -> Optional[str]:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    account = data.get("account") if isinstance(data, dict) else None
    if isinstance(account, dict) and account.get("active") and account.get("cooldownUntilUtc"):
        return str(account["cooldownUntilUtc"])
    if isinstance(data, dict) and data.get("active") and data.get("cooldownUntilUtc"):
        return str(data["cooldownUntilUtc"])
    return None


class TraceStore:
    """File-backed state. Callers outside tests should use record()."""

    def __init__(self, root: Path):
        self.root = root
        self.state_path = root / "state.json"
        self.trace_path = root / "trace.jsonl"
        self.lock_path = root / ".lock"

    def _read(self) -> Dict[str, Any]:
        if not self.state_path.is_file():
            return fresh_state()
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return fresh_state()
        if data.get("schema") != SCHEMA:
            return fresh_state()
        return data

    def update(self, event: Dict[str, Any]) -> Dict[str, Any]:
        self.root.mkdir(parents=True, exist_ok=True)
        if not self.lock_path.exists():
            self.lock_path.write_bytes(b" ")
        with open(self.lock_path, "r+b") as handle:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
            try:
                state, decision = apply_event(self._read(), event)
                self.state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
                with self.trace_path.open("a", encoding="utf-8") as trace:
                    trace.write(json.dumps(decision, ensure_ascii=False) + "\n")
                return decision
            finally:
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)


def prepare_record_event(event: Dict[str, Any], cooldown_path: Path = HOST_COOLDOWN) -> Dict[str, Any]:
    event = dict(event)
    event.setdefault("type", "provider_limit")
    if event.get("type") == "provider_limit" and event.get("kind", "rate_limit") != "auth":
        event.setdefault("kind", "rate_limit")
        if not event.get("retryAfterUtc"):
            until = host_cooldown_until(cooldown_path)
            if until and _parse(until) and _parse(until) > dt.datetime.now(dt.timezone.utc):
                event["retryAfterUtc"] = until
    event.setdefault("now", _iso(dt.datetime.now(dt.timezone.utc)))
    return event


def cmd_cycle(out: Path) -> int:
    report = run_cycle()
    out.mkdir(parents=True, exist_ok=True)
    dest = out / "cycle-report.json"
    dest.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"ok": report["ok"], "failed": report["failed"], "report": str(dest),
                      "final": report["final"]}, ensure_ascii=False))
    return 0 if report["ok"] else 2


def cmd_record(event_file: Path, root: Path) -> int:
    event = json.loads(event_file.read_text(encoding="utf-8-sig"))
    if not isinstance(event, dict):
        print(json.dumps({"ok": False, "reason": "event_not_object"}))
        return 2
    decision = TraceStore(root).update(prepare_record_event(event))
    public = {k: decision.get(k) for k in ("action", "reason", "lane", "devinCall", "handoffId", "untilUtc", "runId")}
    print(json.dumps({"ok": True, "decision": public}, ensure_ascii=False))
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Devin rate-limit stand-in admitter")
    sub = parser.add_subparsers(dest="action", required=True)
    cycle = sub.add_parser("cycle")
    cycle.add_argument("--out", default=str(DEFAULT_TRACE))
    record = sub.add_parser("record")
    record.add_argument("--event-file", required=True)
    record.add_argument("--root", default=str(DEFAULT_TRACE))
    args = parser.parse_args(argv)
    if args.action == "cycle":
        return cmd_cycle(Path(args.out))
    if args.action == "record":
        return cmd_record(Path(args.event_file), Path(args.root))
    return 2


if __name__ == "__main__":
    sys.exit(main())
