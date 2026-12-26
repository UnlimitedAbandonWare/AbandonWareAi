"""Summarize caller-supplied tool events without scanning sessions or running probes."""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timezone
from math import ceil, isfinite
import re


def _label(value):
    return value if isinstance(value, str) and re.fullmatch(r"[\w.:-]{1,96}", value) else ""


def _identity(row):
    server = _label(row.get("server"))
    name = _label(row.get("toolName") or row.get("id"))
    if server == "awx_mcp_toolbox":
        if __package__:
            from .awx_mcp_toolbox import TOOL_ALIASES
        else:
            from awx_mcp_toolbox import TOOL_ALIASES
        name = TOOL_ALIASES.get(name, name)
    return (_label(row.get("client")), server, _label(row.get("capability")), name)


def _observed(value):
    try:
        stamp = datetime.fromisoformat(value)
        return stamp.astimezone(timezone.utc).isoformat() if stamp.tzinfo else ""
    except (TypeError, ValueError, OverflowError):
        return ""


def _record(event, call):
    if event["event"] == "adopted":
        call["adopted"] |= event.get("accepted") is True
        return
    if event["event"] == "call" and not call["called"]:
        call["called"] = True
        call["retry"] = event.get("retry") is True or call["attempt"] > 1
    ok = event.get("ok")
    if type(ok) is bool:
        call["outcomes"].add(ok)
    latency = event.get("elapsedMs")
    if type(latency) in (int, float) and 0 <= latency <= 86_400_000 and isfinite(latency):
        call["latency"] = max(latency, call.get("latency", 0))
    call["time"] = max(call["time"], _observed(event.get("observedAt")))


def summarize_tool_usage(events):
    """Each call needs an explicit call event. Result-only and mention rows never create calls."""
    counts = defaultdict(Counter)
    calls, order = {}, []
    for index, event in enumerate(events):
        if not isinstance(event, dict):
            continue
        kind = event.get("event")
        identity = _identity(event)
        if not identity[-1]:
            continue
        if kind in ("mention", "recommendation"):
            counts[identity][kind] += 1
            continue
        if kind not in ("call", "result", "adopted"):
            continue
        request = (_label(event.get("sessionId")), _label(event.get("requestId")))
        attempt = event.get("attempt", 1)
        if type(attempt) is not int or attempt < 1:
            continue
        call_id = _label(event.get("callId")) or index
        key = (identity, request, call_id, attempt)
        call = calls.setdefault(key, dict(attempt=attempt, called=False, adopted=False, outcomes=set(), time=""))
        if not call["called"] and kind == "call":
            order.append(key)
        _record(event, call)

    last, times, latencies, pairs = {}, {}, defaultdict(list), defaultdict(Counter)
    for key in order:
        identity, request, call_id, _ = key
        call = calls[key]
        row = counts[identity]
        row["calls"] += 1
        row["retries"] += int(call["retry"])
        row["adopted"] += int(call["adopted"])
        if len(call["outcomes"]) == 1:
            row["known"] += 1
            row["successes"] += int(True in call["outcomes"])
            if call["adopted"] and True in call["outcomes"] and all(request) and isinstance(call_id, str):
                row["adoptedSuccesses"] += 1
        if "latency" in call:
            latencies[identity].append(call["latency"])
        times[identity] = max(times.get(identity, ""), call["time"])
        if request[1]:
            group = (request, identity[:3])
            previous = last.get(group)
            if previous and previous != identity:
                pairs[previous][identity[-1]] += 1
            last[group] = identity
    return [_summary(key, counts[key], latencies[key], times.get(key), pairs[key]) for key in sorted(counts)]


def _summary(identity, counts, latency, last, pairs):
    latency.sort()
    known = counts["known"]
    return dict(zip(("client", "server", "capability", "id"), identity),
                calls=counts["calls"], known=known, successes=counts["successes"],
                successRate=counts["successes"] / known if known else None,
                adopted=counts["adopted"], adoptedSuccesses=counts["adoptedSuccesses"],
                retries=counts["retries"], mentions=counts["mention"],
                recommendations=counts["recommendation"], lastObservedAt=last or None,
                p50Ms=latency[ceil(len(latency)*.5)-1] if latency else None,
                p95Ms=latency[ceil(len(latency)*.95)-1] if latency else None, next=dict(pairs))


def usage_index(history):
    """Prefer a prepared summary. The normal route performs no extra filesystem work."""
    rows = history.get("toolUsage")
    if rows is None and isinstance(history.get("toolEvents"), list):
        rows = summarize_tool_usage(history["toolEvents"])
    return {_identity(row): row for row in rows if isinstance(row, dict)} if isinstance(rows, list) else {}


def usage_rank(index, candidate, capability, task):
    if candidate.get("probe_status") != "available" or candidate.get("configured") is not True:
        return ()
    key = _identity(dict(candidate, capability=capability, client=candidate.get("client") or task.get("client")))
    row = index.get(key, {})
    sample = (row.get("successes"), row.get("known"), row.get("calls"))
    if not all(type(n) is int for n in sample):
        return ()
    wins, known, calls = sample
    if not (3 <= known <= calls and known / 2 < wins <= known):
        return ()
    previous = task.get("previousTool")
    pair = 0
    if previous and task.get("requestId"):
        src = index.get((*key[:3], _label(previous)), {})
        following = src.get("next")
        pair = following.get(key[-1], 0) if isinstance(following, dict) else 0
    # Preserve availability, score and established history comparisons first.
    adopted = row.get("adoptedSuccesses")
    confirmed = adopted if type(adopted) is int and 0 <= adopted <= wins else 0
    return (wins / known, pair if type(pair) is int and pair >= 0 else 0, known, confirmed)
