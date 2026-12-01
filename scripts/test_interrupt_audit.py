"""Focused tests for scripts/interrupt_audit.py (synthetic fixtures only)."""

import datetime as dt
import json
import os
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import interrupt_audit as ia  # noqa: E402

SINCE = dt.datetime(2026, 11, 1, 12, 0, 0).astimezone()
UNTIL = dt.datetime(2026, 11, 2, 0, 0, 0).astimezone()
SM, UM = ia._ms(SINCE), ia._ms(UNTIL)


def _rollout_line(ts, ptype, name=None):
    pay = {"type": ptype}
    if name:
        pay["name"] = name
    return json.dumps({"timestamp": ts, "type": "event_msg",
                       "payload": pay}) + "\n"


def test_rollout_approval_buckets(tmp_path):
    d = tmp_path / "sessions" / "2026" / "11" / "01"
    d.mkdir(parents=True)
    f = d / "rollout-a.jsonl"
    f.write_text(
        _rollout_line("2026-11-01T13:00:00Z", "exec_approval_request")
        + _rollout_line("2026-11-01T13:01:00Z", "apply_patch_approval_request")
        + _rollout_line("2026-11-01T13:02:00Z", "mcp_elicitation_request")
        + _rollout_line("2026-11-01T13:03:00Z", "function_call",
                        "request_user_input")
        + _rollout_line("2026-11-01T01:00:00Z", "exec_approval_request")
        + _rollout_line("2026-11-01T13:04:00Z", "reasoning")
        + json.dumps({"type": "turn_context", "payload": {"x": 1}}) + "\n",
        encoding="utf-8")
    # file in a day dir outside the window must be skipped entirely
    old = tmp_path / "sessions" / "2026" / "10" / "01"
    old.mkdir(parents=True)
    (old / "rollout-b.jsonl").write_text(
        _rollout_line("2026-10-01T13:00:00Z", "exec_approval_request"),
        encoding="utf-8")

    r = ia.scan_rollouts(str(tmp_path / "sessions"), SM, UM)
    assert r["by_kind"]["exec"] == 1
    assert r["by_kind"]["apply_patch"] == 1
    assert r["by_kind"]["elicitation"] == 1
    assert r["by_kind"]["request_user_input"] == 1
    assert r["total"] == 4
    assert r["files_scanned"] == 1


def _mk_state_db(path):
    c = sqlite3.connect(str(path))
    c.execute("create table threads (approval_mode text, sandbox_policy text,"
              " created_at_ms integer, created_at integer)")
    c.executemany(
        "insert into threads values (?,?,?,?)", [
            ("on-request", '{"type":"read-only"}', SM + 1000, None),
            ("on-request", '{"type":"read-only"}', SM + 2000, None),
            ("never", '{"type":"disabled"}', SM + 3000, None),
            ("never", '{"type":"workspace-write"}', SM - 5000, None),
        ])
    c.commit()
    c.close()


def _mk_wpn_db(path):
    ft_in = (SM + 60000 + ia.FILETIME_EPOCH_MS) * 10000
    ft_out = (SM - 60000 + ia.FILETIME_EPOCH_MS) * 10000
    c = sqlite3.connect(str(path))
    c.execute("create table NotificationHandler "
              "(RecordId integer, PrimaryId text)")
    c.execute("create table Notification "
              "(HandlerId integer, ArrivalTime integer, Payload blob)")
    c.executemany("insert into NotificationHandler values (?,?)",
                  [(1, "Codex.exe"), (2, "powershell.exe")])
    c.executemany("insert into Notification values (?,?,?)",
                  [(1, ft_in, b"redacted"), (1, ft_in, b"redacted"),
                   (2, ft_in, b"redacted"), (1, ft_out, b"redacted")])
    c.commit()
    c.close()


def test_threads_toasts_hooks(tmp_path):
    state = tmp_path / "state.sqlite"
    _mk_state_db(state)
    r = ia.scan_threads(str(state), SM, UM)
    assert r["by_policy"] == {"on-request/read-only": 2, "never/disabled": 1}
    assert r["run"] == "ok"

    wpn = tmp_path / "wpndatabase.db"
    _mk_wpn_db(wpn)
    t = ia.scan_toasts(str(wpn), SM, UM)
    assert t["by_app"] == {"Codex.exe": 2, "powershell.exe": 1}
    assert t["run"] == "ok"

    hl = tmp_path / "hook-trace.jsonl"
    hl.write_text(
        json.dumps({"at": "2026-11-01T13:00:00Z", "decision": "block",
                    "reasonCode": "path-does-not-exist", "toolName": "exec"})
        + "\n"
        + json.dumps({"at": "2026-11-01T13:01:00Z", "decision": "allow"})
        + "\n"
        + json.dumps({"at": "2026-11-01T13:02:00Z", "decision": "deny",
                      "reasonCode": "secret-guard", "toolName": "read"})
        + "\n"
        + json.dumps({"at": "2026-11-01T01:00:00Z", "decision": "block"})
        + "\n", encoding="utf-8")
    h = ia.scan_hooks(str(hl), SM, UM)
    assert h["total"] == 2
    assert h["by_reason"] == {"path-does-not-exist": 1, "secret-guard": 1}


def test_audit_missing_sources(tmp_path):
    paths = {k: str(tmp_path / k) for k in
             ("sessions", "state", "history", "wpn", "hook_trace")}
    res = ia.audit(SINCE, UNTIL, paths=paths, items_histogram=True)
    assert res["codex_approval_requests"]["total"] == 0
    assert res["threads_by_policy"] == {}
    assert res["hook_blocks"] == 0
    assert res["run_status"]["toasts"] in ("not_observed", "error")
