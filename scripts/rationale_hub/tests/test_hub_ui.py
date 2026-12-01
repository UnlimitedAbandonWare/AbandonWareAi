# -*- coding: utf-8 -*-
"""UI tests for rat-d08: /agents view, metric sparklines on /, /api/analysis.

Run: python -B -m pytest -q scripts/rationale_hub/tests/test_hub_ui.py -p no:cacheprovider --basetemp=var/rat-pytmp

Same hermetic pattern as test_hub_server.py: hub_env isolates every RAT_* path to tmp_path,
TestClient without context manager so the sampler thread never starts.
"""
import json

from fastapi.testclient import TestClient


def _client(hs):
    return TestClient(hs.app)


def _seed_snapshot(core, store, ts="2026-11-10T11:30:00+09:00"):
    """latest.json with populated by_agent_24h / by_owner_24h / codex.models."""
    snap = {
        "schema": core.SCHEMA + ".hourly", "ts": ts, "hour": "20261110-11",
        "git": {"branch": "main", "head": "85ed3430", "commits_1h": 1, "commits_24h": 5,
                "with_why_24h": 2, "why_missing_pct_24h": 60.0, "with_note_24h": 1,
                "note_coverage_pct_24h": 20.0,
                "by_agent_24h": {"devin": 3, "grokbot-rationale": 2}, "notes_total": 4,
                "ledger_branch": True},
        "backups": {"backups_total": 170, "backups_1h": 0, "backups_24h": 3, "indexed": 170,
                    "why_explicit": 0, "why_config_note": 0, "why_tag_only": 0,
                    "why_missing_all": 170, "why_missing_pct_all": 100.0,
                    "why_missing_24h": 3, "why_missing_pct_24h": 100.0},
        "devin": {"runs_total": 300, "runs_1h": 0, "runs_24h": 291, "running_now": 0,
                  "exit_codes_24h": {"124": 123}, "verdicts_24h": {}, "failed_24h": 130,
                  "timeout_24h": 123, "timeout_pct_of_finished_24h": 44.7,
                  "avg_minutes_24h": 24.9, "ok_pct_24h": 53.1,
                  "by_owner_24h": {"rat": {"runs": 5, "timeout": 2, "failed": 3},
                                   "grok": {"runs": 4, "timeout": 0, "failed": 0}}},
        "codex": {"runs_24h": 9, "runs_1h": 0, "finished_24h": 9, "failed_24h": 1,
                  "avg_minutes_24h": 5.0, "in_tokens_24h": 100, "out_tokens_24h": 50,
                  "models": {"gpt-6.1-sol": 6, "gpt-5.6-luna": 3}, "efforts": {"ultra": 9}},
        "queues": {"devin_md_open": 1},
        "live": {"codex_exec": 0, "devin_headless": 1, "free_ram_gb": 20.4, "total_ram_gb": 63.7},
        "records": {"total": 10, "unsynced": 2, "issues": {"pending": 0, "sent": 0}},
        "tasks": [],
        "gh": {"authenticated": False, "reason": "gh_not_logged_in"},
    }
    core.atomic_write(store / "latest.json", json.dumps(snap, ensure_ascii=False))
    return snap


def _seed_metrics(core, store, n=3):
    for i in range(n):
        core.append_jsonl(store / "metrics.jsonl",
                          {"ts": f"2026-11-10T1{i}:00:00+09:00", "commits_1h": i,
                           "why_missing_pct_24h": 50.0 + i, "backups_24h": 3,
                           "devin_runs_24h": 290 + i, "devin_failed_24h": 120 + i,
                           "devin_avg_min": 24.0, "codex_runs_24h": 2, "free_ram_gb": 20.0 + i})


# ---------------------------------------------------------------- /agents
def test_agents_empty_store_shows_no_data(hub_env):
    _, _, hs, _, _ = hub_env
    r = _client(hs).get("/agents")
    assert r.status_code == 200 and "text/html" in r.headers["content-type"]
    assert "데이터 없음" in r.text


def test_agents_renders_commit_agents(hub_env):
    core, _, hs, store, _ = hub_env
    _seed_snapshot(core, store)
    body = _client(hs).get("/agents").text
    assert "devin" in body and "grokbot-rationale" in body
    assert ">3</td>" in body and ">2</td>" in body


def test_agents_renders_devin_owner_table(hub_env):
    core, _, hs, store, _ = hub_env
    _seed_snapshot(core, store)
    body = _client(hs).get("/agents").text
    assert "rat" in body and "grok" in body
    assert "timeout" in body.lower() or "타임아웃" in body


def test_agents_renders_codex_models(hub_env):
    core, _, hs, store, _ = hub_env
    _seed_snapshot(core, store)
    body = _client(hs).get("/agents").text
    assert "gpt-6.1-sol" in body and "gpt-5.6-luna" in body


def test_agents_escapes_injected_names(hub_env):
    core, _, hs, store, _ = hub_env
    snap = _seed_snapshot(core, store)
    snap["git"]["by_agent_24h"] = {"<script>alert(1)</script>": 1}
    snap["devin"]["by_owner_24h"] = {"<b>o</b>": {"runs": 1, "timeout": 0, "failed": 0}}
    snap["codex"]["models"] = {"<i>m</i>": 1}
    core.atomic_write(store / "latest.json", json.dumps(snap, ensure_ascii=False))
    body = _client(hs).get("/agents").text
    assert "<script>alert(1)</script>" not in body and "<b>o</b>" not in body
    assert "&lt;script&gt;" in body


# ---------------------------------------------------------------- /api/analysis
def test_api_analysis_empty_when_no_files(hub_env):
    _, _, hs, _, _ = hub_env
    r = _client(hs).get("/api/analysis")
    assert r.status_code == 200 and r.json() == {}


def test_api_analysis_collects_json_files(hub_env):
    core, _, hs, store, _ = hub_env
    adir = store / "analysis"
    adir.mkdir(parents=True)
    core.atomic_write(adir / "devin_timeouts.json", json.dumps({"exit124": 123}))
    core.atomic_write(adir / "weekly.json", json.dumps([1, 2, 3]))
    (adir / "broken.json").write_text("{not json", encoding="utf-8")
    (adir / "note.md").write_text("ignored", encoding="utf-8")
    j = _client(hs).get("/api/analysis").json()
    assert j == {"devin_timeouts": {"exit124": 123}, "weekly": [1, 2, 3]}


# ---------------------------------------------------------------- sparklines on /
def test_index_shows_sparkline_svgs(hub_env):
    core, _, hs, store, _ = hub_env
    _seed_snapshot(core, store)
    _seed_metrics(core, store, n=5)
    body = _client(hs).get("/").text
    assert "추세" in body and body.count("<svg") >= 3 and body.count("<polyline") >= 3


def test_index_sparklines_tolerate_missing_values(hub_env):
    core, _, hs, store, _ = hub_env
    _seed_snapshot(core, store)
    core.append_jsonl(store / "metrics.jsonl", {"ts": "2026-11-10T10:00:00+09:00"})
    r = _client(hs).get("/")
    assert r.status_code == 200 and "데이터 없음" in r.text


def test_index_links_to_agents_and_analysis(hub_env):
    core, _, hs, store, _ = hub_env
    _seed_snapshot(core, store)
    body = _client(hs).get("/").text
    assert 'href="/agents"' in body and 'href="/api/analysis"' in body


# ---------------------------------------------------------------- backward compat
def test_existing_routes_keep_response_keys(hub_env):
    core, _, hs, store, _ = hub_env
    _seed_snapshot(core, store)
    c = _client(hs)
    assert c.get("/api/latest").json()["git"]["commits_24h"] == 5
    rec = core.write_record("edit", "why", agent="devin")
    item = c.get("/api/records").json()[0]
    for k in ("id", "ts", "kind", "agent", "why", "why_source", "inferred", "backup_path", "commit", "files"):
        assert k in item
    assert item["id"] == rec["id"]
    assert c.get("/healthz").json()["ok"] is True
    assert c.get("/api/tasks").status_code == 200 and isinstance(c.get("/api/tasks").json(), list)
