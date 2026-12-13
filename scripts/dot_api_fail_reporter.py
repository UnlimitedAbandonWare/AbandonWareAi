#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""dot_api_fail_reporter - API(LLM/search/external) failure -> dot(Codex) alert feed.

Fail-Loud contract: when an API call fails, dot must surface the failure explicitly
(`[API 실패: <provider>/<name>] <reason> (status: <code>)`) instead of a paraphrased
apology, a deflection, or silence.

Pipeline:
  Java FailurePatternJsonlWriter.appendApiFailDotFeed  ->  feed (API_FAIL_FOR_DOT.jsonl)
  logs/failure-pattern.jsonl (FailurePattern events)   ->  this script `scan` -> feed
  feed -> scripts/memsync.py tick -> data/agent-handoff/MEMORY_FOR_DOT.md -> dot

Commands
  scan     [--pattern-jsonl PATH] [--feed PATH] [--dry-run]   convert new failure-pattern events into feed alerts
  emit     --provider P --name N --reason R --status S [--feed PATH]   append one alert (manual/test hook)
  selftest                                                    end-to-end fixture check in a temp dir (no repo writes)

Dedupe: one alert per (kind|source|key) per bucketed minute; state in
  data/agent-handoff/shared-memory/api_fail_reporter.state.json (byte-offset tail).
Secrets: categorical fields only; memsync-style redaction is applied to every field.
Env overrides: MEMSYNC_REPO (repo root), DOT_API_FAIL_FEED (feed path).
"""
import argparse, datetime as dt, hashlib, json, os, re, sys, tempfile, time

KST = dt.timezone(dt.timedelta(hours=9))
HERE = os.path.dirname(os.path.abspath(__file__))


def _default_repo():
    env = os.environ.get("MEMSYNC_REPO")
    if env:
        return env
    cand = os.path.dirname(HERE)
    if os.path.isdir(os.path.join(cand, "data", "agent-handoff")):
        return cand
    return r"C:\AbandonWare\demo-1\demo-1\src"


SECRET_RE = re.compile(
    r"(?i)(authorization\s*[:=]\s*\S+(?:\s+\S+)?|bearer\s+[A-Za-z0-9._\-]{8,}"
    r"|\b(?:sk|pk|rk|xai|ghp|gho|github_pat|AKIA)[-_][A-Za-z0-9_\-]{12,}"
    r"|\b[\w\-]*(?:api[_-]?key|secret|token|password|passwd)\b\s*[:=]\s*\S+"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----)")


def redact(s):
    return SECRET_RE.sub("[REDACTED]", s or "")


def field(s, fallback):
    v = re.sub(r"[\r\n]+", " ", s or "").strip()
    if not v:
        return fallback
    v = redact(v)[:160].strip()
    return v or fallback


FAILURE_CATEGORIES = (
    "AUTH_FAILURE",
    "PERMISSION_DENIED",
    "BILLING_QUOTA_EXHAUSTED",
    "PROVIDER_RATE_LIMIT",
    "PROVIDER_TOKEN_LIMIT",
    "LOCAL_BUDGET_BLOCKED",
    "LOCAL_WAIT_TIMEOUT",
    "DNS_OR_CONNECTION_FAILURE",
    "RESPONSE_SCHEMA_MISMATCH",
    "EXECUTION_CANCELLED",
    "SSE_TRANSPORT_CLOSED",
    "CONTENT_OR_EVIDENCE_QUALITY_FAILURE",
    "PLUGIN_OR_MCP_INIT_FAILURE",
)


def classify_failure_category(kind, provider, name, reason, status):
    combined = " ".join(str(x or "").lower() for x in (kind, provider, name, reason, status))
    if any(t in combined for t in ("mcp", "plugin_init", "plugin-init", "stdio_broken", "tool_registry")):
        return "PLUGIN_OR_MCP_INIT_FAILURE"
    if any(t in combined for t in ("sse_closed", "sse_transport", "transport_disconnected", "broken_pipe", "client_abort")):
        return "SSE_TRANSPORT_CLOSED"
    if any(t in combined for t in ("user_cancelled", "execution_cancelled", "cancellation", "cancelled", "interrupted")):
        return "EXECUTION_CANCELLED"
    if any(t in combined for t in ("401", "invalid_api_key", "auth_invalid", "unauthorized", "missing_key")):
        return "AUTH_FAILURE"
    if any(t in combined for t in ("402", "insufficient_quota", "billing_blocked", "quota_exhausted", "zero_balance")):
        return "BILLING_QUOTA_EXHAUSTED"
    if any(t in combined for t in ("403", "permission_denied", "plan_gate", "forbidden", "developer_tool_forbidden", "developer-tool-forbidden")):
        return "PERMISSION_DENIED"
    if any(t in combined for t in ("tpm", "token_limit", "context_length_exceeded", "max_tokens_exceeded")):
        return "PROVIDER_TOKEN_LIMIT"
    if any(t in combined for t in ("429", "rate_limit", "rate-limit", "rate_limited", "too_many_requests")):
        return "PROVIDER_RATE_LIMIT"
    if any(t in combined for t in ("budget_skip", "budget_exhausted", "local_budget", "period-cap", "day-cap", "session-cap", "cap-exceeded")):
        return "LOCAL_BUDGET_BLOCKED"
    if any(t in combined for t in ("unknownhost", "dns", "connection_refused", "connection_reset", "connect_failed", "socket_exception", "network_error")):
        return "DNS_OR_CONNECTION_FAILURE"
    if any(t in combined for t in ("invalid_response", "invalid_json", "schema_mismatch", "wrong_model", "choice_outside_criteria", "invalid_prob")):
        return "RESPONSE_SCHEMA_MISMATCH"
    if any(t in combined for t in ("naver_trace_timeout", "hard timeout", "wait_expired", "deadline", "timed_out", "timeout")):
        return "LOCAL_WAIT_TIMEOUT"
    if str(kind or "").upper() == "CIRCUIT_OPEN":
        return "DNS_OR_CONNECTION_FAILURE"
    return "CONTENT_OR_EVIDENCE_QUALITY_FAILURE"


def is_telegram_held(repo=None):
    base = repo or _default_repo()
    guard = os.path.join(base, "var", "post-boot-recovery", "restart-guard-state.json")
    try:
        data = json.loads(rd(guard) or "{}")
    except ValueError:
        return False
    bridge = (data.get("targets") or {}).get("grok-telegram-bridge") or data.get("grok-telegram-bridge") or {}
    state = str(bridge.get("state") or "").upper()
    reason = str(bridge.get("lastFailureReason") or bridge.get("reason") or "").lower()
    return "HOLD" in state or "429" in reason or "rate_limit" in reason


def compute_incident_id(provider, name, category):
    token = "%s|%s|%s" % (field(provider, "unknown").lower(),
                          field(name, "unnamed").lower(),
                          field(category, "CONTENT_OR_EVIDENCE_QUALITY_FAILURE").upper())
    return "inc-" + hashlib.sha256(token.encode("utf-8")).hexdigest()[:12]


def fail_loud(provider, name, reason, status):
    return "[API 실패: %s/%s] %s (status: %s)" % (
        field(provider, "unknown"), field(name, "unnamed"),
        field(reason, "unknown_error"), field(status, "unknown_status"))


def alert(provider, name, reason, status, src, ts_ms=None, category=None, repo=None):
    prov = field(provider, "unknown")
    nm = field(name, "unnamed")
    rsn = field(reason, "unknown_error")
    st = field(status, "unknown_status")
    cat = category or classify_failure_category("", prov, nm, rsn, st)
    inc_id = compute_incident_id(prov, nm, cat)
    tg_status = "SKIPPED_HOLD_429" if is_telegram_held(repo) else "LOCAL_REPORTER_NO_DIRECT_SEND"
    return {
        "tsEpochMillis": int(ts_ms if ts_ms is not None else time.time() * 1000),
        "kind": "API_FAIL",
        "incidentId": inc_id,
        "provider": prov,
        "name": nm,
        "category": cat,
        "reason": rsn,
        "status": st,
        "telegramStatus": tg_status,
        "deliveryState": "STAGED_LOCAL_OUTBOX",
        "dotReceiptStatus": "UNCONFIRMED",
        "dotConfirmed": False,
        "src": field(src, "reporter"),
    }


def alert_line(a):
    return "%s (%s/%s)" % (a["reason"], a["provider"], a["name"])


# ---------------------------------------------------------------- io
def rd(path):
    try:
        with open(path, "rb") as f:
            return f.read().decode("utf-8", "replace")
    except OSError:
        return ""


def tail_new(path, off):
    """Complete lines since byte offset off; first call backfills last 48KB."""
    try:
        size = os.path.getsize(path)
    except OSError:
        return "", 0
    if off is None or off > size:
        off = max(0, size - 48 * 1024)
    with open(path, "rb") as f:
        f.seek(off)
        data = f.read()
    cut = data.rfind(b"\n")
    if cut < 0:
        return "", off
    return data[: cut + 1].decode("utf-8", "replace"), off + cut + 1


def load_state(path):
    try:
        return json.loads(rd(path) or "{}")
    except ValueError:
        return {}


def save_state(path, st):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(json.dumps(st, ensure_ascii=False, indent=1).encode("utf-8"))
    os.replace(tmp, path)


def append_feed(feed_path, alerts):
    if not alerts:
        return 0
    os.makedirs(os.path.dirname(feed_path), exist_ok=True)
    with open(feed_path, "ab") as f:
        for a in alerts:
            f.write((json.dumps(a, ensure_ascii=False) + "\n").encode("utf-8"))
    return len(alerts)


# ---------------------------------------------------------------- scan
def normalize_pattern_event(e, repo=None):
    """FailurePatternEvent JSON -> alert, or None when the event is not an API-adjacent failure."""
    kind = str(e.get("kind") or "")
    source = field(e.get("source"), "unknown")
    key = field(e.get("key"), "unknown")
    msg = field(e.get("message"), "")
    provider = source
    if kind in ("CIRCUIT_OPEN", "NAVER_TRACE_TIMEOUT"):
        reason = "circuit_open" if kind == "CIRCUIT_OPEN" else "provider_timeout"
        status = "circuit_open" if kind == "CIRCUIT_OPEN" else "timeout"
    elif kind.startswith("SEARCH") or kind in ("EVIDENCE_INSUFFICIENT", "WEB_STARVATION", "DISAMBIG_FALLBACK"):
        reason = kind.lower()
        status = "starvation"
    else:
        return None
    cat = classify_failure_category(kind, provider, key, reason + " " + msg, status)
    if cat in ("EXECUTION_CANCELLED", "SSE_TRANSPORT_CLOSED"):
        return None
    return alert(provider, key or "pattern", reason,
                 status, "failure-pattern.jsonl", e.get("tsEpochMillis"),
                 category=cat, repo=repo)


def dedupe_key(a):
    cat = a.get("category") or classify_failure_category("", a.get("provider"), a.get("name"), a.get("reason"), a.get("status"))
    inc = a.get("incidentId") or compute_incident_id(a.get("provider"), a.get("name"), cat)
    window_bucket = int(a.get("tsEpochMillis") or 0) // 300000
    return hashlib.sha1(("%s|%s" % (inc, window_bucket)).encode("utf-8")).hexdigest()[:12]


def cmd_scan(ns):
    repo = _default_repo()
    feed = ns.feed or os.environ.get("DOT_API_FAIL_FEED") or os.path.join(
        repo, "data", "agent-handoff", "API_FAIL_FOR_DOT.jsonl")
    pattern = ns.pattern_jsonl or os.path.join(repo, "logs", "failure-pattern.jsonl")
    state_path = os.path.join(repo, "data", "agent-handoff", "shared-memory",
                              "api_fail_reporter.state.json")
    st = load_state(state_path)
    text, new_off = tail_new(pattern, st.get("offset"))
    alerts, seen = [], set(st.get("seen", []))
    existing_feed_text, _ = tail_new(feed, None)
    for existing_line in existing_feed_text.splitlines():
        existing_line = existing_line.strip()
        if not existing_line:
            continue
        try:
            existing_row = json.loads(existing_line)
        except ValueError:
            continue
        if isinstance(existing_row, dict) and existing_row.get("kind") == "API_FAIL":
            seen.add(dedupe_key(existing_row))
    scanned = 0
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            e = json.loads(line)
        except ValueError:
            continue
        scanned += 1
        a = normalize_pattern_event(e)
        if a is None:
            continue
        k = dedupe_key(a)
        if k in seen:
            continue
        seen.add(k)
        alerts.append(a)
    if ns.dry_run:
        for a in alerts:
            print("DRY %s" % fail_loud(a["provider"], a["name"], a["reason"], a["status"]))
        print("scan: events=%d new_alerts=%d (dry-run, nothing written)" % (scanned, len(alerts)))
        return 0
    n = append_feed(feed, alerts)
    st["offset"] = new_off
    st["seen"] = sorted(seen)[-2000:]
    save_state(state_path, st)
    print("scan: events=%d new_alerts=%d feed=%s" % (scanned, n, feed))
    return 0


def cmd_emit(ns):
    repo = _default_repo()
    feed = ns.feed or os.environ.get("DOT_API_FAIL_FEED") or os.path.join(
        repo, "data", "agent-handoff", "API_FAIL_FOR_DOT.jsonl")
    a = alert(ns.provider, ns.name, ns.reason, ns.status, "manual-emit")
    append_feed(feed, [a])
    print("emitted: %s -> %s" % (fail_loud(a["provider"], a["name"], a["reason"], a["status"]), feed))
    return 0


def cmd_selftest():
    with tempfile.TemporaryDirectory(prefix="api-fail-selftest-") as d:
        feed = os.path.join(d, "API_FAIL_FOR_DOT.jsonl")
        pattern = os.path.join(d, "failure-pattern.jsonl")
        with open(pattern, "wb") as f:
            f.write((json.dumps({"tsEpochMillis": 1731000000000, "kind": "CIRCUIT_OPEN",
                                 "source": "llm", "key": "openai/gpt-x",
                                 "cooldownMs": 60000, "cooldownPolicy": "llm_short",
                                 "logger": "t", "level": "WARN", "message": "breaker open"}) + "\n").encode("utf-8"))
            f.write((json.dumps({"tsEpochMillis": 1731000060000, "kind": "SEARCH_ZERO_RESULT",
                                 "source": "web", "key": "naver", "cooldownMs": 0,
                                 "cooldownPolicy": "default", "logger": "t", "level": "WARN",
                                 "message": "zero result"}) + "\n").encode("utf-8"))
        emit_feed_args = argparse.Namespace(feed=feed, provider="openai", name="gpt-x",
                                            reason="insufficient_quota", status="401")
        assert cmd_emit(emit_feed_args) == 0
        scan_args = argparse.Namespace(feed=feed, pattern_jsonl=pattern, dry_run=False)
        os.environ["MEMSYNC_REPO"] = d  # repo layout: data/agent-handoff created by append_feed
        try:
            assert cmd_scan(scan_args) == 0
        finally:
            os.environ.pop("MEMSYNC_REPO", None)
        lines = [json.loads(l) for l in rd(feed).splitlines() if l.strip()]
        kinds = [a["kind"] for a in lines]
        assert kinds == ["API_FAIL"] * 3, kinds
        assert any(a["status"] == "401" for a in lines)
        assert any(a["status"] == "circuit_open" for a in lines)
        assert any(a["status"] == "starvation" for a in lines)
        for a in lines:
            line = fail_loud(a["provider"], a["name"], a["reason"], a["status"])
            assert line.startswith("[API 실패:") and "(status:" in line
    print("selftest PASS")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="dot_api_fail_reporter")
    ap.add_argument("--dry-run", action="store_true",
                    help="top-level alias for `scan --dry-run`")
    sub = ap.add_subparsers(dest="cmd")
    a = sub.add_parser("scan")
    a.add_argument("--pattern-jsonl"); a.add_argument("--feed"); a.add_argument("--dry-run", action="store_true")
    a = sub.add_parser("emit")
    a.add_argument("--provider", required=True); a.add_argument("--name", required=True)
    a.add_argument("--reason", required=True); a.add_argument("--status", required=True)
    a.add_argument("--feed")
    sub.add_parser("selftest")
    ns = ap.parse_args(argv)
    if ns.cmd in (None, "scan"):
        return cmd_scan(ns if ns.cmd else argparse.Namespace(
            feed=None, pattern_jsonl=None, dry_run=getattr(ns, "dry_run", False)))
    if ns.cmd == "emit":
        return cmd_emit(ns)
    if ns.cmd == "selftest":
        return cmd_selftest()
    return 1


if __name__ == "__main__":
    sys.exit(main())
