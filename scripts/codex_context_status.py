#!/usr/bin/env python3
"""codex_context_status.py — context/token budget status for Codex sessions
and system-prompt footprint measurement.

Resumed from 0913h0 + 0924d0/0924c0 (weekly directive P5):
  codex_context_status.py --json --detailed + budget threshold auto-stop,
  and before/after token measurement for system-prompt -> skill moves.

Actions:
  status  --session <rollout.jsonl> | --latest | --input <metrics.json>
          [--budget-tokens N] [--json] [--detailed]
      Reports the ACTIVE context window: last_token_usage of the newest
      token_count event after the last `compacted` record, else a char
      estimate (utf-8 chars/4) of the post-compaction tail, else the
      whole-file estimate when no compaction occurred. Cumulative
      lifetime tokens are reported separately as cumulativeTokens so
      multi-compaction rollover never inflates the active window.
      --input accepts a pre-computed {"chars": N, "events": M} JSON for
      callers that already measured elsewhere.
      Session files also report sessionState (live | completed | stale)
      classified by mtime age vs --live-window-sec / --stale-after-sec
      (completed = no longer live, not yet stale); --input reports null.
      --concise emits only the fixed CONCISE_KEYS subset for reliable
      one-line parsing by dispatch/preflight callers.
  footprint --files <f1> [f2 ...] | --defaults
      Token estimate of the system-prompt file set (default: AGENTS.md +
      .windsurf/rules/*.md). Use before and after a compression pass and
      diff the JSON for the required measurement report.
  compare --before <footprint.json> --after <footprint.json>
      Emits {beforeTokens, afterTokens, deltaPct, targetMet} where
      targetMet = deltaPct >= --target-pct (default 30).

Exit codes: 0 ok, 2 usage/io, 4 over-budget or compression target missed.
Never prints message contents — counts and estimates only.
"""
from __future__ import annotations

import argparse
import glob
import json
import os
from pathlib import Path
import sys
import time

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, OSError):
    pass

SCHEMA = "awx.codex-context-status.v1"
ROOT = Path(__file__).resolve().parents[1]
CHARS_PER_TOKEN = 4
DEFAULT_BUDGET = 180_000
WARN_PCT = 80
ACTION_OK, ACTION_COMPRESS, ACTION_STOP = "ok", "compress", "stop"
STATE_LIVE, STATE_COMPLETED, STATE_STALE = "live", "completed", "stale"
LIVE_WINDOW_SEC = 300
STALE_AFTER_SEC = 86400
CONCISE_KEYS = ("schemaVersion", "status", "reason", "session",
                "sessionState", "sessionAgeSec", "events",
                "estimatedTokens", "cumulativeTokens", "compactionCount",
                "activeWindowSource", "budgetTokens", "budgetUsedPct",
                "recommendedAction", "overBudget")


def estimate_tokens(chars: int) -> int:
    return max(0, int(chars) // CHARS_PER_TOKEN)


def codex_sessions_dir() -> Path:
    home = os.environ.get("CODEX_HOME") or str(
        Path(os.environ.get("USERPROFILE") or Path.home()) / ".codex")
    return Path(home) / "sessions"


def latest_rollout(base: Path) -> Path | None:
    files = [p for p in base.rglob("rollout-*.jsonl") if p.is_file()]
    return max(files, key=lambda p: p.stat().st_mtime) if files else None


def _nonneg_int(value) -> int | None:
    return value if type(value) is int and value >= 0 else None


def _record_type(rec: dict):
    return (rec.get("type") or (rec.get("payload") or {}).get("type"))


def _token_count_info(rec: dict) -> dict | None:
    """API-reported usage carried by event_msg/token_count records."""
    payload = rec.get("payload")
    if (rec.get("type") != "event_msg" or not isinstance(payload, dict)
            or payload.get("type") != "token_count"):
        return None
    info = payload.get("info")
    if not isinstance(info, dict):
        return None
    last_usage = info.get("last_token_usage")
    total_usage = info.get("total_token_usage")
    return {
        "last": (_nonneg_int(last_usage.get("total_tokens"))
                 if isinstance(last_usage, dict) else None),
        "total": (_nonneg_int(total_usage.get("total_tokens"))
                  if isinstance(total_usage, dict) else None),
        "window": _nonneg_int(info.get("model_context_window")),
    }


def _scan_session_records(path: Path, detailed: bool) -> dict:
    """Single-pass JSONL scan isolating post-compaction live window state."""
    events, chars, active_chars, post_snapshot_chars, compactions = 0, 0, 0, 0, 0
    by_type, biggest = {}, []
    window_usage, lifetime_total, context_window = None, None, None
    with path.open("r", encoding="utf-8", errors="replace") as fh:
        for raw in fh:
            line = raw.strip()
            if not line:
                continue
            events += 1
            chars += len(line)
            rec = None
            try:
                rec = json.loads(line)
                etype = _record_type(rec)
            except ValueError:
                etype = "unparsed"
            by_type[etype or "unknown"] = by_type.get(etype or "unknown", 0) + 1
            if detailed:
                biggest.append(len(line))
            if etype == "compacted":
                compactions += 1
                active_chars = len(line)
                post_snapshot_chars = 0
                window_usage = None
            elif rec is not None:
                if etype == "response_item":
                    active_chars += len(line)
                    post_snapshot_chars += len(line)
                usage = _token_count_info(rec)
                if usage is not None:
                    if usage["last"] is not None:
                        window_usage = usage
                        post_snapshot_chars = 0
                    if usage["total"] is not None:
                        lifetime_total = usage["total"]
                    if usage["window"] is not None:
                        context_window = usage["window"]
    return {
        "events": events, "chars": chars, "active_chars": active_chars,
        "post_snapshot_chars": post_snapshot_chars,
        "compactions": compactions, "by_type": by_type, "biggest": biggest,
        "window_usage": window_usage, "lifetime_total": lifetime_total,
        "context_window": context_window,
    }


def measure_session(path: Path, detailed: bool) -> dict:
    """Measure cumulative file stats plus the post-compaction live window."""
    scan = _scan_session_records(path, detailed)
    window_usage = scan["window_usage"]
    if window_usage is not None and window_usage["last"] is not None:
        tail_tokens = estimate_tokens(scan["post_snapshot_chars"])
        active_tokens = window_usage["last"] + tail_tokens
        source = "token-count+tail-chars" if tail_tokens > 0 else "token-count"
    elif scan["compactions"]:
        active_tokens = estimate_tokens(scan["active_chars"])
        source = "post-compaction-chars"
    else:
        active_tokens, source = estimate_tokens(scan["chars"]), "full-file-chars"
    lifetime_total = scan["lifetime_total"]
    out = {
        "session": str(path),
        "bytes": path.stat().st_size,
        "events": scan["events"],
        "chars": scan["chars"],
        "estimatedTokens": active_tokens,
        "cumulativeTokens": (lifetime_total if lifetime_total is not None
                             else estimate_tokens(scan["chars"])),
        "compactionCount": scan["compactions"],
        "activeWindowSource": source,
        "activeWindowChars": scan["active_chars"],
        "modelContextWindow": scan["context_window"],
        "eventTypes": dict(sorted(scan["by_type"].items(),
                                  key=lambda kv: -kv[1])),
    }
    if detailed:
        biggest = sorted(scan["biggest"], reverse=True)
        out["largestEventsChars"] = biggest[:10]
    return out


def session_freshness(path: Path, live_window: int,
                      stale_after: int) -> dict:
    age = max(0, int(time.time() - path.stat().st_mtime))
    if age <= live_window:
        state = STATE_LIVE
    elif age <= stale_after:
        state = STATE_COMPLETED
    else:
        state = STATE_STALE
    return {"sessionAgeSec": age, "sessionState": state}


def budget_view(measured: dict, budget: int) -> dict:
    """Keep estimate decisions independent of rounded display percentages."""
    used = measured["estimatedTokens"]
    pct = 100.0 * used / budget if budget else None
    if pct is None:
        action = ACTION_OK
    elif pct >= 100:
        action = ACTION_STOP
    elif pct >= 80:
        action = ACTION_COMPRESS
    else:
        action = ACTION_OK
    view = {"budgetTokens": budget,
            "budgetUsedPct": round(pct, 1) if pct is not None else None,
            "warnThresholdPct": WARN_PCT,
            "warnAtTokens": int(budget * WARN_PCT / 100) if budget else None,
            "overBudget": bool(pct is not None and pct >= 100),
            "recommendedAction": action}
    if action == ACTION_COMPRESS:
        view["earlyWarning"] = True
        view["recommendSkill"] = "demo1-session-state-checkpoint"
        view["warnMessage"] = ("early warning: persist a state.md via "
                               "demo1-session-state-checkpoint before the "
                               "180k budget is hit")
    return view


def _active_policy_expected(expected: dict) -> bool:
    """Validate the caller's independently established observation expectations."""
    binding_fields = {"taskId", "instructionRefSha256", "revision", "sourceSha256",
                      "adapter", "adapterVersion", "executableSha256", "threadId", "windowId"}
    expected_fields = {"binding", "effectiveWindowTokens", "effectiveWindowSource",
                       "observationSource", "nextInputEstimate", "reservedOutput"}
    if not isinstance(expected, dict) or set(expected) != expected_fields:
        return False
    binding = expected["binding"]
    if not isinstance(binding, dict) or set(binding) != binding_fields:
        return False
    if type(binding["revision"]) is not int or not 0 < binding["revision"] <= 2**53 - 1:
        return False
    for key in binding_fields - {"revision"}:
        value = binding[key]
        if not isinstance(value, str) or not value.strip() or len(value) > 256:
            return False
        if any(ord(char) < 32 for char in value):
            return False
    for key in ("instructionRefSha256", "sourceSha256", "executableSha256"):
        value = binding[key]
        if len(value) != 64 or any(char not in "0123456789abcdef" for char in value):
            return False
    for key in ("effectiveWindowTokens", "nextInputEstimate", "reservedOutput"):
        value = expected[key]
        if type(value) is not int or not 0 <= value <= 2**53 - 1:
            return False
    if expected["effectiveWindowTokens"] == 0:
        return False
    return all(isinstance(expected[key], str) and expected[key].strip()
               and len(expected[key]) <= 512
               for key in ("effectiveWindowSource", "observationSource"))


def active_window_policy(observation: dict | None, expected: dict, *, now_ms: int,
                         max_age_ms: int = 60000, phase: str = "normal") -> dict:
    """Evaluate caller-bound active-window telemetry without granting authority.

    The caller must independently establish the expected binding, verified window
    and observation source. A summary's own claims cannot establish that trust.
    This pure policy never reads sessions, changes budgets, launches or kills.
    Thresholds80/90/60 are task policy, not a provider limit or service guarantee.
    """
    unknown = {"schemaVersion": "awx.codex-active-context-policy.v1",
               "status": "UNKNOWN", "reasonCode": "active-window-unavailable",
               "validationScope": "caller-bound-observation", "ratio": None,
               "projectedTokens": None, "effectiveWindowTokens": None,
               "observedAtMs": None, "startNewWorkPackage": None,
               "recommendedAction": "soft-warning-small-work-package",
               "nextPhase": phase if phase in ("normal", "after-compaction") else None}
    if (phase not in ("normal", "after-compaction") or type(now_ms) is not int
            or not 0 < now_ms <= 2**53 - 1 or type(max_age_ms) is not int or max_age_ms <= 0):
        return {**unknown, "reasonCode": "invalid-policy-input"}
    if observation is None:
        return unknown
    if not _active_policy_expected(expected):
        return {**unknown, "reasonCode": "unverified-window-or-binding"}
    fields = {"schemaVersion", "binding", "measurementKind", "unit", "source",
              "observedAtMs", "currentContextTokens"}
    if not isinstance(observation, dict) or set(observation) != fields:
        return {**unknown, "reasonCode": "invalid-observation-shape"}
    if (observation["schemaVersion"] != "awx.codex-active-window-observation.v1"
            or observation["measurementKind"] != "active-window"
            or observation["unit"] != "tokens"
            or observation["source"] != expected["observationSource"]):
        return {**unknown, "reasonCode": "unsupported-observation-source"}
    if (not _active_policy_expected({**expected, "binding": observation["binding"]})
            or observation["binding"] != expected["binding"]):
        return {**unknown, "reasonCode": "observation-binding-mismatch"}
    current, observed_at = observation["currentContextTokens"], observation["observedAtMs"]
    if any(type(value) is not int or not 0 <= value <= 2**53 - 1
           for value in (current, observed_at)):
        return {**unknown, "reasonCode": "invalid-observation-number"}
    if observed_at > now_ms or now_ms - observed_at > max_age_ms:
        return {**unknown, "reasonCode": "stale-or-future-observation"}
    projected = current + expected["nextInputEstimate"] + expected["reservedOutput"]
    window = expected["effectiveWindowTokens"]
    action, start, next_phase = "continue", True, "normal"
    # Integer comparisons keep exact boundaries independent of display rounding.
    if phase == "after-compaction" and 100 * projected > 60 * window:
        action, start, next_phase = "wait-for-compaction-headroom", False, phase
    elif phase == "normal" and 100 * projected >= 90 * window:
        action, start = "finish-atomic-work-before-split", False
    elif phase == "normal" and 100 * projected >= 80 * window:
        action = "refresh-card-at-boundary"
    return {**unknown, "status": "KNOWN", "reasonCode": "active-window-bound",
            "ratio": projected / window, "projectedTokens": projected,
            "effectiveWindowTokens": window, "observedAtMs": observed_at,
            "startNewWorkPackage": start, "recommendedAction": action,
            "nextPhase": next_phase}


def cmd_status(args) -> tuple[dict, int]:
    if args.input:
        data = json.loads(Path(args.input).read_text(encoding="utf-8-sig"))
        chars = int(data.get("chars", 0))
        tokens = estimate_tokens(chars)
        measured = {
            "session": None,
            "bytes": chars,
            "events": int(data.get("events", 0)),
            "chars": chars,
            "estimatedTokens": tokens,
            "cumulativeTokens": tokens,
            "compactionCount": None,
            "activeWindowSource": "input-chars",
            "activeWindowChars": chars,
            "modelContextWindow": None,
            "eventTypes": data.get("eventTypes") or {},
            "sessionAgeSec": None,
            "sessionState": None,
        }
    else:
        if args.latest:
            session = latest_rollout(codex_sessions_dir())
            if session is None:
                return {"schemaVersion": SCHEMA, "status": "error",
                        "reason": "no-rollout-found"}, 2
        elif args.session:
            session = Path(args.session)
        else:
            return {"schemaVersion": SCHEMA, "status": "error",
                    "reason": "session-or-latest-or-input-required"}, 2
        if not session.is_file():
            return {"schemaVersion": SCHEMA, "status": "error",
                    "reason": f"session-missing:{session.name}"}, 2
        measured = measure_session(session, bool(args.detailed))
        measured.update(session_freshness(
            session, int(args.live_window_sec), int(args.stale_after_sec)))

    budget = int(args.budget_tokens or DEFAULT_BUDGET)
    result = {"schemaVersion": SCHEMA, "status": "ok", **measured,
              **budget_view(measured, budget)}
    return result, 4 if result["overBudget"] else 0


def footprint(files: list[Path]) -> dict:
    rows, total_chars = [], 0
    for path in files:
        if not path.is_file():
            rows.append({"file": str(path), "missing": True})
            continue
        chars = len(path.read_text(encoding="utf-8", errors="replace"))
        total_chars += chars
        rows.append({"file": str(path), "chars": chars,
                     "estimatedTokens": estimate_tokens(chars)})
    return {"schemaVersion": SCHEMA, "files": rows,
            "totalChars": total_chars,
            "estimatedTokens": estimate_tokens(total_chars)}


def cmd_footprint(args) -> tuple[dict, int]:
    if args.defaults:
        files = [ROOT / "AGENTS.md"]
        files += [Path(p) for p in
                  sorted(glob.glob(str(ROOT / ".windsurf" / "rules" / "*.md")))]
    else:
        files = [Path(f) for f in (args.files or [])]
        if not files:
            return {"schemaVersion": SCHEMA, "status": "error",
                    "reason": "files-or-defaults-required"}, 2
    return footprint(files), 0


def cmd_compare(args) -> tuple[dict, int]:
    before = json.loads(Path(args.before).read_text(encoding="utf-8-sig"))
    after = json.loads(Path(args.after).read_text(encoding="utf-8-sig"))
    b, a = int(before["estimatedTokens"]), int(after["estimatedTokens"])
    delta = round(100.0 * (b - a) / b, 1) if b else 0.0
    target = float(args.target_pct)
    result = {"schemaVersion": SCHEMA, "beforeTokens": b, "afterTokens": a,
              "deltaPct": delta, "targetPct": target,
              "targetMet": delta >= target}
    return result, 0 if result["targetMet"] else 4


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    p = sub.add_parser("status")
    p.add_argument("--session")
    p.add_argument("--latest", action="store_true")
    p.add_argument("--input")
    p.add_argument("--budget-tokens", type=int, default=DEFAULT_BUDGET)
    p.add_argument("--json", action="store_true", help="output is always JSON")
    p.add_argument("--detailed", action="store_true")
    p.add_argument("--concise", action="store_true",
                   help="emit only the fixed CONCISE_KEYS subset")
    p.add_argument("--live-window-sec", type=int, default=LIVE_WINDOW_SEC)
    p.add_argument("--stale-after-sec", type=int, default=STALE_AFTER_SEC)
    p = sub.add_parser("footprint")
    p.add_argument("--files", nargs="*")
    p.add_argument("--defaults", action="store_true")
    p = sub.add_parser("compare")
    p.add_argument("--before", required=True)
    p.add_argument("--after", required=True)
    p.add_argument("--target-pct", type=float, default=30.0)
    args = parser.parse_args(argv)

    try:
        if args.action == "status":
            result, code = cmd_status(args)
        elif args.action == "footprint":
            result, code = cmd_footprint(args)
        else:
            result, code = cmd_compare(args)
    except (OSError, ValueError, KeyError, TypeError) as error:
        result, code = {"schemaVersion": SCHEMA, "status": "error",
                        "reason": str(error)}, 2
    if args.action == "status" and getattr(args, "concise", False):
        result = {k: result[k] for k in CONCISE_KEYS if k in result}
    print(json.dumps(result, ensure_ascii=True))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
