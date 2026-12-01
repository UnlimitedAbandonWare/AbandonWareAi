# -*- coding: utf-8 -*-
"""Regression tests for scripts/rationale_hub/hub_server.py (FastAPI dashboard).

Run: python -B -m pytest -q scripts/rationale_hub/tests/test_hub_server.py -p no:cacheprovider --basetemp=var/rat-pytmp

Everything runs against a tmp_path store via the `hub_env` fixture (conftest.py); the real
var/rationale-hub is never read or written.  TestClient is used WITHOUT the context manager
on purpose: startup events (the 5-minute scheduled-task sampler thread) do not fire, so tests
stay hermetic and fast.
"""
import json

from fastapi.testclient import TestClient


def _client(hs):
    return TestClient(hs.app)


def _seed_snapshot(core, store, ts="2026-11-10T11:30:00+09:00"):
    """Minimal latest.json shaped like collect.snapshot() output."""
    snap = {
        "schema": core.SCHEMA + ".hourly", "ts": ts, "hour": "20261110-11",
        "git": {"branch": "main", "head": "85ed3430", "commits_1h": 1, "commits_24h": 5,
                "with_why_24h": 2, "why_missing_pct_24h": 60.0, "with_note_24h": 1,
                "note_coverage_pct_24h": 20.0, "by_agent_24h": {"devin": 3}, "notes_total": 4,
                "ledger_branch": True},
        "backups": {"backups_total": 170, "backups_1h": 0, "backups_24h": 3, "indexed": 170,
                    "why_explicit": 0, "why_config_note": 0, "why_tag_only": 0,
                    "why_missing_all": 170, "why_missing_pct_all": 100.0,
                    "why_missing_24h": 3, "why_missing_pct_24h": 100.0},
        "devin": {"runs_total": 300, "runs_1h": 0, "runs_24h": 291, "running_now": 0,
                  "exit_codes_24h": {"124": 123}, "verdicts_24h": {}, "failed_24h": 130,
                  "timeout_24h": 123, "timeout_pct_of_finished_24h": 44.7,
                  "avg_minutes_24h": 24.9, "ok_pct_24h": 53.1, "by_owner_24h": {}},
        "codex": {"runs_24h": 2, "runs_1h": 0, "finished_24h": 2, "failed_24h": 0,
                  "avg_minutes_24h": 5.0, "in_tokens_24h": 100, "out_tokens_24h": 50,
                  "models": {}, "efforts": {}},
        "queues": {"devin_md_open": 1},
        "live": {"codex_exec": 0, "devin_headless": 1, "free_ram_gb": 20.4, "total_ram_gb": 63.7},
        "records": {"total": 10, "unsynced": 2, "issues": {"pending": 0, "sent": 0}},
        "tasks": [],
        "gh": {"authenticated": False, "reason": "gh_not_logged_in"},
    }
    core.atomic_write(store / "latest.json", json.dumps(snap, ensure_ascii=False))
    return snap


# ---------------------------------------------------------------- D1: routes 200 + JSON keys
def test_healthz_ok_and_store_is_temp(hub_env):
    core, _, hs, store, _ = hub_env
    r = _client(hs).get("/healthz")
    assert r.status_code == 200
    j = r.json()
    assert j["ok"] is True and j["store"] == str(store) and j["uptime_s"] >= 0
    for k in ("last_sample", "last_collect", "errors", "last_error"):
        assert k in j


def test_history_empty_then_seeded_and_limit(hub_env):
    core, _, hs, store, _ = hub_env
    c = _client(hs)
    assert c.get("/api/history").status_code == 200 and c.get("/api/history").json() == []
    core.append_jsonl(store / "metrics.jsonl", {"ts": "2026-11-10T10:00:00+09:00", "commits_1h": 1})
    core.append_jsonl(store / "metrics.jsonl", {"ts": "2026-11-10T11:00:00+09:00", "commits_1h": 2})
    j = c.get("/api/history").json()
    assert len(j) == 2 and j[-1]["commits_1h"] == 2
    assert len(c.get("/api/history?n=1").json()) == 1


def test_records_shape_filter_and_order(hub_env):
    core, _, hs, store, _ = hub_env
    c = _client(hs)
    assert c.get("/api/records").json() == []
    core.write_record("edit", "왜 바꿨나", files=["a.py"], agent="devin", ts="2026-11-10T10:00:00+09:00")
    core.write_record("backup", "백업 이유", agent="grok", ts="2026-11-10T11:00:00+09:00")
    j = c.get("/api/records").json()
    assert len(j) == 2 and j[0]["kind"] == "backup"  # newest ts first (reversed)
    for k in ("id", "ts", "kind", "agent", "why", "why_source", "inferred", "backup_path", "commit", "files"):
        assert k in j[0]
    j2 = c.get("/api/records?kind=backup").json()
    assert len(j2) == 1 and j2[0]["kind"] == "backup" and j2[0]["why"] == "백업 이유"
    assert len(c.get("/api/records?n=1").json()) == 1


def test_tasks_summary_from_seeded_samples(hub_env):
    core, _, hs, store, _ = hub_env
    c = _client(hs)
    assert c.get("/api/tasks").json() == []
    now = core.iso()
    core.append_jsonl(store / "task_health.jsonl",
                      {"name": "GrokBot-RationaleHub", "state": "Ready", "last": now, "result": 0, "next": "", "sampled": now})
    core.append_jsonl(store / "task_health.jsonl",
                      {"name": "BadTask", "state": "Ready", "last": now, "result": 1, "next": "", "sampled": now})
    j = c.get("/api/tasks").json()
    assert {t["name"] for t in j} == {"GrokBot-RationaleHub", "BadTask"}
    bad = next(t for t in j if t["name"] == "BadTask")
    assert bad["failed_runs_seen"] == 1 and bad["fail_pct"] == 100.0 and bad["last_result"] == 1
    ok = next(t for t in j if t["name"] == "GrokBot-RationaleHub")
    assert ok["failed_runs_seen"] == 0 and ok["fail_pct"] == 0.0
    assert c.get("/api/tasks?window_h=1").status_code == 200


def test_issues_counts_and_gh_reason(hub_env, monkeypatch):
    core, _, hs, store, _ = hub_env
    monkeypatch.setattr(core, "gh_authenticated", lambda: (False, "gh_not_logged_in"))
    c = _client(hs)
    j = c.get("/api/issues").json()
    assert j["pending"] == 0 and j["sent"] == 0 and j["gh"] == "gh_not_logged_in"
    core.enqueue_issue("t1", "body")
    assert c.get("/api/issues").json()["pending"] == 1


def test_issues_gh_reason_is_nonempty_string(hub_env):
    core, _, hs, store, _ = hub_env
    j = _client(hs).get("/api/issues").json()  # real gh_authenticated() path, whatever it returns
    assert isinstance(j["gh"], str) and j["gh"] and isinstance(j["pending"], int)


def test_baseline_empty_then_seeded(hub_env):
    core, _, hs, store, _ = hub_env
    c = _client(hs)
    assert c.get("/api/baseline").status_code == 200 and c.get("/api/baseline").json() == {}
    core.atomic_write(store / "baseline.json", json.dumps({"why_missing_pct": 98.5}))
    assert c.get("/api/baseline").json()["why_missing_pct"] == 98.5


# ---------------------------------------------------------------- D2: empty store
def test_latest_empty_when_no_snapshot(hub_env):
    _, _, hs, _, _ = hub_env
    r = _client(hs).get("/api/latest")
    assert r.status_code == 200 and r.json() == {}


def test_index_empty_shows_refresh_placeholder(hub_env):
    _, _, hs, _, _ = hub_env
    r = _client(hs).get("/")
    assert r.status_code == 200 and "text/html" in r.headers["content-type"]
    assert "http-equiv='refresh' content='10'" in r.text and "rationale-hub" in r.text


# ---------------------------------------------------------------- D3: snapshot page
def test_index_with_snapshot_has_refresh_cards_and_sections(hub_env):
    core, _, hs, store, _ = hub_env
    snap = _seed_snapshot(core, store)
    core.append_jsonl(store / "metrics.jsonl", {"ts": "2026-11-10T11:00:00+09:00", "commits_1h": 1,
                                              "why_missing_pct_24h": 60.0, "backups_24h": 3,
                                              "devin_runs_24h": 291, "devin_failed_24h": 130,
                                              "devin_avg_min": 24.9, "codex_runs_24h": 2, "free_ram_gb": 20.4})
    r = _client(hs).get("/")
    assert r.status_code == 200
    body = r.text
    assert 'http-equiv="refresh" content="30"' in body
    assert body.count('class="card"') >= 7
    assert snap["ts"] in body
    for section in ("시간별 지표", "예약 작업", "최근 WHY 기록", "백업 이유 출처"):
        assert section in body


def test_index_escapes_injected_script_in_record_and_task(hub_env):
    core, _, hs, store, _ = hub_env
    _seed_snapshot(core, store)
    payload = "<script>alert(1)</script>"
    core.write_record("edit", payload, agent="a<b>agent")
    now = core.iso()
    core.append_jsonl(store / "task_health.jsonl",
                      {"name": payload, "state": "Ready", "last": now, "result": 1, "next": "", "sampled": now})
    body = _client(hs).get("/").text
    assert payload not in body and "a<b>agent" not in body
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in body


def test_latest_reflects_seeded_snapshot(hub_env):
    core, _, hs, store, _ = hub_env
    snap = _seed_snapshot(core, store)
    j = _client(hs).get("/api/latest").json()
    assert j["git"]["commits_24h"] == 5 and j["gh"]["reason"] == "gh_not_logged_in" and j["ts"] == snap["ts"]


# ---------------------------------------------------------------- misc contract
def test_query_param_bounds_return_422(hub_env):
    _, _, hs, _, _ = hub_env
    c = _client(hs)
    for url in ("/api/history?n=0", "/api/history?n=2001", "/api/history?n=abc",
                "/api/records?n=0", "/api/records?n=1001",
                "/api/tasks?window_h=0", "/api/tasks?window_h=721"):
        assert c.get(url).status_code == 422, url


def test_unknown_route_404(hub_env):
    _, _, hs, _, _ = hub_env
    assert _client(hs).get("/api/nope").status_code == 404
