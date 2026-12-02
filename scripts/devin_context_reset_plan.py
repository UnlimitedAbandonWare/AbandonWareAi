"""Offline context-reset planner for Devin subagent runs (CT06).

Reads one run-status JSON object from a file path argument or stdin and
prints a decision JSON object to stdout. No network.

Decisions:
  {"action": "STOP_NO_RETRY"}  reason is usage_limit or code 401/403/429
                               (never retried; beats every other signal)
  {"action": "FRESH_SPEC", "replaces": <previousRunId>,
   "compressedContext": <<=1200 chars, built only from goal + evidence +
                               verified artifacts, exact hashes, eliminated
                               failed hypotheses (do-not-repeat), remaining
                               acceptance items and a replaces=<id> line>}
                               reason is context_pollution / wrong_assumption
                               or ATIF telemetry pollution (hot_loop_detected,
                               live_stalled / idle_seconds over threshold
                               while live, total_steps bloat, tool-repeat
                               streak, identical-error loop, scope-drift
                               marker, excessive unread token burn); ATIF
                               hits add "signals"
  {"action": "KEEP"}           anything else
"""

from __future__ import annotations

import json
import re
import sys

COMPRESSED_CONTEXT_LIMIT = 1200
_TRUNC_MARKER = "\n[truncated]"

STOP_TOKENS = {"usage_limit", "usagelimit"}
POLLUTION_TOKENS = {"context_pollution", "contextpollution",
                    "wrong_assumption", "wrongassumption",
                    "bad_assumption", "incorrect_assumption"}
STOP_CODES = {401, 403, 429}

# ATIF telemetry pollution thresholds (aligned with devin_fleet_rebalancer defaults)
ATIF_STALL_IDLE_SECONDS = 300.0
ATIF_STEP_BLOAT_LIMIT = 95
ATIF_TOOL_REPEAT_STREAK_LIMIT = 4
ATIF_IDENTICAL_ERROR_STREAK_LIMIT = 3
ATIF_UNREAD_TOKEN_BURN_LIMIT = 20000.0

_ATIF_NESTED_KEYS = ("telemetry", "atif", "atif_telemetry", "atifTelemetry")
_HOT_LOOP_KEYS = ("hot_loop_detected", "hotLoopDetected", "hot_loop", "hotLoop", "hotloop")
_LIVE_STALLED_KEYS = ("live_stalled", "liveStalled", "live_stall")
_STALLED_KEYS = ("stalled", "is_stalled", "isStalled")
_IDLE_KEYS = ("idle_seconds", "idleSeconds", "idle_sec", "idleSec")
_STEP_KEYS = ("total_steps", "totalSteps", "step_count", "stepCount", "steps",
              "step_total", "stepTotal")
_LIVE_FLAG_KEYS = ("live", "is_live", "isLive", "is_active", "isActive", "active")
_DEAD_FLAG_KEYS = ("terminal", "is_terminal", "isTerminal", "is_done", "isDone",
                   "exited", "finished")
_STATE_KEYS = ("state", "status", "runState", "run_state", "runStatus",
               "run_status", "phase")
_LIVE_STATE_VALUES = {"pending", "queued", "dispatching", "running", "active",
                      "live", "in_progress", "in-progress", "working"}
_DEAD_STATE_VALUES = {"done", "completed", "complete", "success", "succeeded",
                      "failed", "failure", "error", "exit", "exited",
                      "exited_unverified", "stopped", "cancelled", "canceled",
                      "blocked", "needs_confirm", "timeout", "terminated"}

# Quantitative pollution fields emitted by devin_atif_telemetry.parse_atif_file
_TOOL_STREAK_KEYS = ("tool_repeat_streak", "toolRepeatStreak",
                     "repeat_streak", "repeatStreak", "max_tool_repeat_streak",
                     "maxToolRepeatStreak")
_ERR_STREAK_KEYS = ("identical_error_streak", "identicalErrorStreak",
                    "error_streak", "errorStreak", "same_error_streak")
_ERR_LOOP_KEYS = ("identical_error_loop", "identicalErrorLoop",
                  "identical_error_loop_detected", "error_loop", "errorLoop")
_DRIFT_COUNT_KEYS = ("scope_drift_count", "scopeDriftCount",
                     "out_of_scope_writes", "outOfScopeWrites")
_DRIFT_PATH_KEYS = ("scope_drift_paths", "scopeDriftPaths",
                    "out_of_scope_paths", "outOfScopePaths")
_DRIFT_FLAG_KEYS = ("scope_drift", "scopeDrift", "scope_drift_detected",
                    "scopeDriftDetected")
_BURN_KEYS = ("unread_token_burn", "unreadTokenBurn",
              "token_burn", "tokenBurn", "read_burn", "readBurn")

_REASON_KEYS = (
    "reason",
    "error",
    "stopReason",
    "exitReason",
    "failureKind",
    "errorKind",
    "kind",
    "code",
    "statusCode",
    "httpStatus",
    "exitCode",
    "exit_code",
    "status",
)
_NESTED_KEYS = ("error", "status", "result", "failure")


def _iter_reason_values(obj):
    """Yield values of reason-like fields, top level plus one nested layer."""
    if not isinstance(obj, dict):
        return
    candidates = [obj]
    for key in _NESTED_KEYS:
        nested = obj.get(key)
        if isinstance(nested, dict):
            candidates.append(nested)
    for cand in candidates:
        for key in _REASON_KEYS:
            if key in cand:
                yield cand[key]


def _classify_signals(values):
    """Collect int status codes and normalized lowercase tokens."""
    codes = set()
    tokens = set()
    for v in values:
        if isinstance(v, bool) or v is None:
            continue
        if isinstance(v, int):
            codes.add(v)
            continue
        if not isinstance(v, str):
            continue
        s = v.strip().lower()
        tokens.add(s)
        if s.isdigit():
            codes.add(int(s))
        for num in ("401", "403", "429"):
            if num in s:
                codes.add(int(num))
        for t in STOP_TOKENS | POLLUTION_TOKENS:
            if t in s:
                tokens.add(t)
    return codes, tokens


def _evidence_lines(evidence):
    if isinstance(evidence, str):
        return [evidence]
    if isinstance(evidence, list):
        return [e for e in evidence if isinstance(e, str)]
    return []


def _atif_flag(value):
    """Coerce JSON-ish values to bool for ATIF flag fields."""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return False


def _atif_number(value):
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value.strip())
        except ValueError:
            return None
    return None


def _atif_candidates(payload):
    """Payload plus one nested telemetry/atif layer for field lookup."""
    if not isinstance(payload, dict):
        return []
    cands = [payload]
    for key in _ATIF_NESTED_KEYS:
        nested = payload.get(key)
        if isinstance(nested, dict):
            cands.append(nested)
    return cands


def _atif_first_number(cands, keys):
    for cand in cands:
        for key in keys:
            if key in cand:
                num = _atif_number(cand[key])
                if num is not None:
                    return num
    return None


def _atif_any_flag(cands, keys):
    for cand in cands:
        for key in keys:
            if key in cand and _atif_flag(cand[key]):
                return True
    return False


def _atif_max_number(cands, keys):
    best = None
    for cand in cands:
        for key in keys:
            if key in cand:
                num = _atif_number(cand[key])
                if num is not None and (best is None or num > best):
                    best = num
    return best


def _atif_first_list(cands, keys):
    for cand in cands:
        for key in keys:
            value = cand.get(key)
            if isinstance(value, list):
                return value
    return None


def _atif_is_live(cands):
    """Best-effort liveness: dead flags win, then live flags, then state strings."""
    for cand in cands:
        for key in _DEAD_FLAG_KEYS:
            if _atif_flag(cand.get(key)):
                return False
    for cand in cands:
        for key in _LIVE_FLAG_KEYS:
            value = cand.get(key)
            if isinstance(value, bool):
                return value
    for cand in cands:
        for key in _STATE_KEYS:
            value = cand.get(key)
            if isinstance(value, str):
                s = value.strip().lower()
                if s in _LIVE_STATE_VALUES:
                    return True
                if s in _DEAD_STATE_VALUES:
                    return False
    return False


def _atif_pollution_signals(payload):
    """ATIF telemetry pollution signals: hot loop, live stall, step bloat."""
    cands = _atif_candidates(payload)
    if not cands:
        return []
    signals = []
    if _atif_any_flag(cands, _HOT_LOOP_KEYS):
        signals.append("hot_loop_detected")

    live_stalled_seen = False
    live_stalled_val = False
    for cand in cands:
        for key in _LIVE_STALLED_KEYS:
            if key in cand and cand[key] is not None:
                live_stalled_seen = True
                live_stalled_val = live_stalled_val or _atif_flag(cand[key])
    if live_stalled_val:
        signals.append("live_stalled")
    elif not live_stalled_seen and _atif_is_live(cands):
        idle = _atif_first_number(cands, _IDLE_KEYS)
        if (idle is not None and idle > ATIF_STALL_IDLE_SECONDS) or _atif_any_flag(cands, _STALLED_KEYS):
            signals.append("live_stalled")

    steps = _atif_first_number(cands, _STEP_KEYS)
    if steps is not None and steps >= ATIF_STEP_BLOAT_LIMIT:
        signals.append(f"step_bloat_{int(steps)}")

    streak = _atif_max_number(cands, _TOOL_STREAK_KEYS)
    if streak is not None and streak >= ATIF_TOOL_REPEAT_STREAK_LIMIT:
        signals.append(f"tool_repeat_streak_{int(streak)}")

    err_streak = _atif_first_number(cands, _ERR_STREAK_KEYS)
    if (err_streak is not None and err_streak >= ATIF_IDENTICAL_ERROR_STREAK_LIMIT) \
            or _atif_any_flag(cands, _ERR_LOOP_KEYS):
        signals.append(f"identical_error_loop_{int(err_streak or 0)}")

    drift = _atif_first_number(cands, _DRIFT_COUNT_KEYS)
    if drift is None:
        drift_paths = _atif_first_list(cands, _DRIFT_PATH_KEYS)
        if drift_paths is not None:
            drift = float(len(drift_paths))
    if (drift is not None and drift >= 1) or _atif_any_flag(cands, _DRIFT_FLAG_KEYS):
        signals.append(f"scope_drift_{int(drift or 1)}")

    burn = _atif_first_number(cands, _BURN_KEYS)
    if burn is not None and burn >= ATIF_UNREAD_TOKEN_BURN_LIMIT:
        signals.append(f"unread_token_burn_{int(burn)}")
    return signals


_ARTIFACT_KEYS = ("verifiedArtifacts", "verified_artifacts", "artifacts",
                  "verified_artifact_hashes", "preservedPatches", "preserved_patches")
_HASH_KEYS = ("exactHashes", "exact_hashes", "hashes", "file_hashes",
              "fileHashes")
_HYP_KEYS = ("failedHypotheses", "failed_hypotheses", "eliminatedHypotheses",
             "eliminated_hypotheses", "doNotRepeat", "do_not_repeat",
             "failedApproaches", "failed_approaches")
_REMAIN_KEYS = ("remainingAcceptance", "remaining_acceptance",
                "acceptanceRemaining", "acceptance_remaining", "remaining")


_HEX_HASH_RE = re.compile(r"^[a-fA-F0-9]{12,64}$")


def _valid_hex_hash(value) -> str:
    s = str(value or "").strip()
    if s.lower().startswith("sha256:"):
        s = s[7:].strip()
    return s.lower() if _HEX_HASH_RE.fullmatch(s) else ""


def _sha256_from_line(text):
    parts = text.split("sha256=", 1)[-1].split(None, 1)
    return _valid_hex_hash(parts[0]) if parts else ""


def _artifact_line(item):
    """'path sha256=hex' only when verified and hash (if any) is valid hex."""
    if isinstance(item, str):
        s = item.strip()
        if "sha256=" in s and not _sha256_from_line(s):
            return ""
        return s
    if isinstance(item, dict):
        if item.get("verified") is False or str(item.get("status") or "").strip().lower() in (
            "unverified", "false", "failed", "pending", "unknown"
        ):
            return ""
        path = item.get("path") or item.get("file") or item.get("name") or ""
        raw_digest = item.get("sha256") or item.get("hash") or item.get("sha") \
            or item.get("digest") or ""
        if str(raw_digest).strip():
            valid_hex = _valid_hex_hash(raw_digest)
            if not valid_hex:
                return ""
            return f"{str(path).strip()} sha256={valid_hex}".strip()
        return str(path).strip()
    return ""


def _strict_hash_line(item):
    if isinstance(item, str):
        return item.strip() if "sha256=" in item and _sha256_from_line(item) else ""
    if isinstance(item, dict):
        if item.get("verified") is False:
            return ""
        path = str(item.get("path") or item.get("file") or item.get("name") or "").strip()
        valid_hex = _valid_hex_hash(
            item.get("sha256") or item.get("hash") or item.get("sha") or item.get("digest") or ""
        )
        return f"{path} sha256={valid_hex}" if (path and valid_hex) else ""
    return ""


def _hypothesis_line(item):
    if isinstance(item, str):
        return item.strip()
    if isinstance(item, dict):
        for key in ("hypothesis", "approach", "text", "reason", "item", "check", "command"):
            value = item.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    return ""


def _collect_lines(value, item_fn):
    if isinstance(value, str):
        value = [value]
    if isinstance(value, dict):
        line = item_fn(value)
        if line or any(key in value for key in ("path", "file", "name", "sha256", "verified")):
            return [line] if line else []
        items = [{"path": k, "sha256": v} for k, v in value.items()]
    elif isinstance(value, list):
        items = value
    else:
        return []
    return [l for l in (item_fn(i) for i in items) if l]


def _collect_fields(payload, keys, item_fn):
    return list(dict.fromkeys(line for key in keys
                              for line in _collect_lines(payload.get(key), item_fn)))


def collect_failed_approaches(*sources):
    return list(dict.fromkeys(line for source in sources if isinstance(source, dict)
                              for line in _collect_fields(source, _HYP_KEYS, _hypothesis_line)))


def _remaining_acceptance(payload):
    """Explicit remaining lists plus acceptance entries not yet PASS."""
    lines = _collect_fields(payload, _REMAIN_KEYS, _hypothesis_line)
    acc = payload.get("acceptance")
    if isinstance(acc, list):
        for item in acc:
            if not isinstance(item, dict):
                continue
            if str(item.get("result", "")).strip().upper() == "PASS":
                continue
            line = _hypothesis_line(item)
            if line and line not in lines:
                lines.append(line)
    return lines


def _labeled_value(value, label):
    lines = _collect_lines(value, _hypothesis_line)
    return [f"{label}={line}" for line in lines]


def _render_blocks(head, blocks, limit):
    """Reserve space for each block and its first item before adding details."""
    fixed_length = sum(len(line) + 1 for line in head) + sum(len(label) + 1 for label, _ in blocks)
    entries = []
    for index, (_, groups) in enumerate(blocks):
        for lines, exact in groups:
            for position, line in enumerate(lines[:6]):
                parts = line.splitlines()
                if exact and len(parts) > 1:
                    continue
                line = " ".join(parts).strip()
                line = "- " + (line if exact else line[:160])
                entries.append((index, position == 0, exact, line))
    if fixed_length + sum(len(line) + 1 for _, _, _, line in entries) <= limit + 1:
        chosen = {i: entry[3] for i, entry in enumerate(entries)}
        marker = ""
    else:
        room = limit + 1 - fixed_length - len(_TRUNC_MARKER)
        if room < 0:
            return "\n".join(head)[:limit]
        chosen = {}
        # Whole hash lines go first. Clipping a path or digest makes a hash unusable.
        for exact in (True, False):
            for i, (_, first, atomic, line) in enumerate(entries):
                if not first or atomic != exact:
                    continue
                minimum = line if exact else line[:56]
                if len(minimum) + 1 <= room:
                    chosen[i] = minimum
                    room -= len(minimum) + 1
        for i, (_, _, _, line) in enumerate(entries):
            cost = len(line) - len(chosen[i]) if i in chosen else len(line) + 1
            if cost <= room:
                chosen[i] = line
                room -= cost
        marker = _TRUNC_MARKER
    rendered = [[label] for label, _ in blocks]
    for i, (index, _, _, _) in enumerate(entries):
        if i in chosen:
            rendered[index].append(chosen[i])
    return "\n".join([*head, *(line for block in rendered for line in block)]) + marker


def build_compressed_context(payload, *, limit=COMPRESSED_CONTEXT_LIMIT):
    """Format supplied handoff fields within the shared 1,200-character cap."""
    if not isinstance(payload, dict):
        return ""
    limit = max(0, min(limit, COMPRESSED_CONTEXT_LIMIT))
    head = []
    prev = payload.get("previousRunId") or payload.get("replaces")
    if prev:
        head.append("replaces=" + " ".join(str(prev).split())[:160])
    goal = payload.get("goal")
    if isinstance(goal, str) and goal.strip():
        head.append("GOAL: " + " ".join(goal.split())[:160])
    alternative = payload.get("alternative")
    if isinstance(alternative, str) and alternative.strip():
        head.append("Alternative: " + " ".join(alternative.split())[:120])

    cause = _collect_lines(payload.get("cause"), _hypothesis_line)
    evidence = [line.strip() for line in _evidence_lines(payload.get("evidence")) if line.strip()]
    candidates = (
        ("BASE:", ((_labeled_value(payload.get("baseCommit"), "baseCommit"), True),
                    (_labeled_value(payload.get("target"), "target"), False))),
        ("CAUSE:" if cause else "EVIDENCE:", ((cause, False), (evidence, False))),
        ("HASHES:", ((_collect_fields(payload, _HASH_KEYS, _strict_hash_line), True),)),
        ("ARTIFACTS:", ((_collect_fields(payload, _ARTIFACT_KEYS, _artifact_line), True),)),
        ("DO-NOT-REPEAT:", ((collect_failed_approaches(payload), False),)),
        ("REMAINING:", ((_remaining_acceptance(payload), False),
                         (_labeled_value(payload.get("nextCheck"), "nextCheck"), False))),
        ("ACCEPTANCE:", ((_collect_lines(payload.get("acceptance"), _hypothesis_line), False),)),
    )
    blocks = [(label, groups) for label, groups in candidates if any(lines for lines, _ in groups)]
    return _render_blocks(head, blocks, limit)


def reallocation_recommendation(payload, reason):
    access = str(payload.get("access") or "").strip().lower().replace("_", "-")
    role = str(payload.get("role") or "").strip().lower()
    if access in ("edit", "write", "verify", "verification") or role in ("verify", "sol-verifier", "verifier"):
        target = "SOL62_FALLBACK"
    elif access in ("read-only", "readonly"):
        target = "ANTIGRAVITY_READONLY"
    elif payload.get("allowed_paths"):
        target = "SOL62_FALLBACK"
    else:
        target = "DEFER_COOLDOWN"
    return {"target": target, "retryAllowed": False, "reason": reason}


def decide(payload):
    codes, tokens = _classify_signals(_iter_reason_values(payload))
    blocked_codes = codes & STOP_CODES
    if blocked_codes or tokens & STOP_TOKENS:
        reason = f"http_{min(blocked_codes)}" if blocked_codes else "usage_limit"
        return {"action": "STOP_NO_RETRY",
                "reallocationRecommendation": reallocation_recommendation(payload, reason)}
    atif_signals = _atif_pollution_signals(payload)
    if tokens & POLLUTION_TOKENS or atif_signals:
        out = {
            "action": "FRESH_SPEC",
            "replaces": payload.get("previousRunId") or payload.get("replaces"),
            "compressedContext": build_compressed_context(payload),
        }
        if atif_signals:
            out["signals"] = atif_signals
        return out
    return {"action": "KEEP"}


def main(argv):
    src = argv[1] if len(argv) > 1 else "-"
    if src == "-":
        raw = sys.stdin.read()
    else:
        with open(src, "r", encoding="utf-8") as f:
            raw = f.read()
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        print(f"invalid JSON input: {exc}", file=sys.stderr)
        return 2
    if not isinstance(payload, dict):
        print("input JSON must be an object", file=sys.stderr)
        return 2
    print(json.dumps(decide(payload), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
