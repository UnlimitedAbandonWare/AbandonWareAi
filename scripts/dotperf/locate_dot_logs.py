#!/usr/bin/env python3
# locate_dot_logs.py — DOT/Codex turn-record locator + scorer adapter (dotperf 2/12)
#
# Purpose: find where DOT turns are durably recorded, and expose a uniform
# row->event adapter the dot scorer (scripts/dotperf/dot_scorer.py) can consume.
#
# Stores probed (all read-only, sqlite opened with mode=ro&immutable=1):
#   ~/.codex/sessions/**/rollout-*.jsonl      legacy per-thread rollout files
#   ~/.codex/thread_history_1.sqlite          projection built FROM rollouts
#   ~/.codex/state_5.sqlite                   thread registry + migration state
#   ~/.codex/sqlite/codex.db                  Electron/app-server thread catalog
#   ~/.codex/logs_2.sqlite                    live app/core span+event log  <== post-11-02 truth
#
# Usage:
#   python -B scripts/dotperf/locate_dot_logs.py --selftest          hermetic PASS/FAIL
#   python -B scripts/dotperf/locate_dot_logs.py --report            freshness table
#   python -B scripts/dotperf/locate_dot_logs.py --events --since 2026-11-02
#
# Events yielded by iter_events(): {kind, ts, thread_id, turn_id, target,
#   level, total_usage_tokens, context_window_limit, context_window_reached}
# kind in {turn_span, token_usage, log} — turn_span = a session turn span line,
# token_usage = 'post sampling token usage' per-turn usage line, log = other.
import argparse, datetime, json, os, re, sqlite3, sys

CODEX = os.path.expanduser(r"~\.codex")
LOGS_DB = os.path.join(CODEX, "logs_2.sqlite")
STATE_DB = os.path.join(CODEX, "state_5.sqlite")
HIST_DB = os.path.join(CODEX, "thread_history_1.sqlite")
APP_DB = os.path.join(CODEX, "sqlite", "codex.db")
SESSIONS = os.path.join(CODEX, "sessions")

RE_TURN_ID = re.compile(r"turn\.id=\"?([0-9a-f-]{36})\"?")
RE_THREAD_ID = re.compile(r"thread_id=([0-9a-f-]{36})|conversation\.id=([0-9a-f-]{36})")
RE_USAGE = re.compile(
    r"post sampling token usage turn_id=([0-9a-f-]{36}) "
    r"total_usage_tokens=(\d+).*?"
    r"full_context_window_limit=Some\((\d+)\).*?"
    r"full_context_window_limit_reached=(\w+)")
RE_MODEL = re.compile(r"model=(gpt-[\w.-]+)")

def _ro(path):
    return sqlite3.connect("file:" + path.replace("\\", "/") + "?mode=ro&immutable=1",
                           uri=True, timeout=10)

def _epoch(s):  # 'YYYY-MM-DD' local -> epoch seconds
    return int(datetime.datetime.fromisoformat(s).timestamp())

def iter_events(db_path, since_ts=0, limit=None):
    """Yield normalized events from logs_2.sqlite `logs` rows, newest last."""
    con = _ro(db_path)
    sql = ("SELECT id, ts, level, target, thread_id, feedback_log_body FROM logs "
           "WHERE ts>=? ORDER BY ts, id")
    if limit:
        sql += f" LIMIT {int(limit)}"
    n = 0
    for rid, ts, level, target, tid, body in con.execute(sql, (since_ts,)):
        body = body or ""
        ev = {"kind": "log", "ts": ts, "thread_id": tid, "turn_id": None,
              "target": target, "level": level, "rowid": rid}
        m = RE_USAGE.search(body)
        if m:
            ev.update(kind="token_usage", turn_id=m.group(1),
                      total_usage_tokens=int(m.group(2)),
                      context_window_limit=int(m.group(3)),
                      context_window_reached=(m.group(4) == "true"))
        elif "codex.turn_input" in body or "session_task.turn" in body:
            mt = RE_TURN_ID.search(body)
            mh = RE_THREAD_ID.search(body)
            mm = RE_MODEL.search(body)
            ev.update(kind="turn_span",
                      turn_id=mt.group(1) if mt else None,
                      thread_id=tid or (mh.group(1) or mh.group(2) if mh else None),
                      model=mm.group(1) if mm else None)
        yield ev
        n += 1
    con.close()

def iter_rollout_events(path):
    """Legacy adapter: rollout jsonl line -> event (pre-11-02 threads only)."""
    for i, line in enumerate(open(path, encoding="utf-8", errors="replace")):
        kind = "rollout_line"
        if '"type":"turn_context"' in line or '"turn_context"' in line:
            kind = "turn_context"
        elif '"function_call"' in line:
            kind = "function_call"
        yield {"kind": kind, "ordinal": i, "source": os.path.basename(path)}

def report():
    """Print store-freshness table; the locate answer for the kb doc."""
    out = {"cut": "local epoch seconds"}
    stores = {"rollout_jsonl_latest": None, "logs_2.max_ts": None,
              "state_5.threads.max_updated": None, "thread_history.items.max_ms": None,
              "codexdb.catalog.max_updated": None}
    try:
        latest = max(
            (os.path.getmtime(os.path.join(r, f))
             for r, _, fs in os.walk(SESSIONS) for f in fs if f.endswith(".jsonl")),
            default=None)
        stores["rollout_jsonl_latest"] = latest
    except Exception:
        pass
    try:
        c = _ro(LOGS_DB)
        stores["logs_2.max_ts"] = c.execute("SELECT MAX(ts) FROM logs").fetchone()[0]
        c.close()
    except Exception as e:
        stores["logs_2.max_ts"] = "ERR:" + str(e)[:60]
    try:
        c = _ro(STATE_DB)
        stores["state_5.threads.max_updated"] = c.execute(
            "SELECT MAX(updated_at) FROM threads").fetchone()[0]
        c.close()
    except Exception as e:
        stores["state_5.threads.max_updated"] = "ERR:" + str(e)[:60]
    try:
        c = _ro(HIST_DB)
        stores["thread_history.items.max_ms"] = c.execute(
            "SELECT MAX(created_at_ms) FROM thread_items").fetchone()[0]
        c.close()
    except Exception as e:
        stores["thread_history.items.max_ms"] = "ERR:" + str(e)[:60]
    try:
        c = _ro(APP_DB)
        stores["codexdb.catalog.max_updated"] = c.execute(
            "SELECT MAX(source_updated_at) FROM local_thread_catalog").fetchone()[0]
        c.close()
    except Exception as e:
        stores["codexdb.catalog.max_updated"] = "ERR:" + str(e)[:60]
    for k, v in stores.items():
        if isinstance(v, (int, float)):
            div = 1000.0 if v > 1e11 else 1.0
            out[k] = datetime.datetime.fromtimestamp(v / div).isoformat()
        else:
            out[k] = v
    print(json.dumps(out, indent=1))
    return out

def selftest():
    """Hermetic: synthetic sqlite + fixture body lines; no ~/.codex access."""
    import tempfile
    tmp = tempfile.mkdtemp()
    db = os.path.join(tmp, "logs_test.sqlite")
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE logs(id INTEGER PRIMARY KEY, ts REAL, ts_nanos INT,"
                " level TEXT, target TEXT, feedback_log_body TEXT, module_path TEXT,"
                " file TEXT, line INT, thread_id TEXT, process_uuid TEXT, estimated_bytes INT)")
    body_turn = ('session_loop{thread_id=aaaaaaaa-1111-2222-3333-444444444444}:'
                 'submission_dispatch{codex.op="turn_input"}:'
                 'codex.turn_input{conversation.id=aaaaaaaa-1111-2222-3333-444444444444 '
                 'turn.id="bbbbbbbb-1111-2222-3333-444444444444"}:'
                 'turn{otel.name="session_task.turn" '
                 'thread.id=aaaaaaaa-1111-2222-3333-444444444444 '
                 'turn.id=bbbbbbbb-1111-2222-3333-444444444444 '
                 'model=gpt-6-luna codex.turn.reasoning_effort=low}:session_task.run')
    body_use = ('run_turn{conversation.id=aaaaaaaa-1111-2222-3333-444444444444 '
                'turn.id=bbbbbbbb-1111-2222-3333-444444444444}: post sampling token usage '
                'turn_id=bbbbbbbb-1111-2222-3333-444444444444 total_usage_tokens=10940 '
                'auto_compact_scope_tokens=10940 auto_compact_scope_limit=Some(244800) '
                'auto_compact_limit_scope=Total auto_compact_window_prefill_tokens=None '
                'full_context_window_limit=Some(258400) full_context_window_limit_reached=false '
                'token_limit_reached=false')
    con.execute("INSERT INTO logs(ts,level,target,feedback_log_body,thread_id) VALUES(?,?,?,?,?)",
                (1793770000, "TRACE", "codex_core::session::turn", body_turn,
                 "aaaaaaaa-1111-2222-3333-444444444444"))
    con.execute("INSERT INTO logs(ts,level,target,feedback_log_body,thread_id) VALUES(?,?,?,?,?)",
                (1793770005, "INFO", "codex_core::session::turn", body_use,
                 "aaaaaaaa-1111-2222-3333-444444444444"))
    con.execute("INSERT INTO logs(ts,level,target,feedback_log_body) VALUES(?,?,?,?)",
                (1793770010, "WARN", "codex_http_client::client", "plain warn"))
    con.commit(); con.close()
    evs = list(iter_events(db, since_ts=0))
    assert len(evs) == 3, evs
    t = [e for e in evs if e["kind"] == "turn_span"]
    u = [e for e in evs if e["kind"] == "token_usage"]
    assert t and t[0]["turn_id"] == "bbbbbbbb-1111-2222-3333-444444444444"
    assert t[0]["thread_id"] == "aaaaaaaa-1111-2222-3333-444444444444"
    assert t[0]["model"] == "gpt-6-luna"
    assert u and u[0]["total_usage_tokens"] == 10940
    assert u[0]["context_window_limit"] == 258400 and not u[0]["context_window_reached"]
    assert evs[2]["kind"] == "log" and evs[2]["level"] == "WARN"
    print("PASS selftest: 3 rows -> 1 turn_span + 1 token_usage + 1 log")
    return 0

def main():
    ap = argparse.ArgumentParser(description="locate DOT turn records + scorer adapter")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--events", action="store_true")
    ap.add_argument("--since", default="2026-11-02")
    ap.add_argument("--limit", type=int, default=50)
    a = ap.parse_args()
    if a.selftest:
        return selftest()
    if a.report:
        report(); return 0
    if a.events:
        for e in iter_events(LOGS_DB, since_ts=_epoch(a.since), limit=a.limit):
            print(json.dumps(e))
        return 0
    ap.print_help()
    return 0

if __name__ == "__main__":
    sys.exit(main())
