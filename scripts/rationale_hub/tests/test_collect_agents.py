# -*- coding: utf-8 -*-
"""pytest -q scripts/rationale_hub/tests/test_collect_agents.py

Per-agent 24h breakdown in collect.snapshot()["agents"].
Fixtures: temp git repo (RAT_ROOT), temp store (RAT_STORE), fake run dirs
(RAT_DEVIN_RUNS / RAT_CODEX_RUNS) - never touches the real repo or store.
"""
import importlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

HUB = Path(__file__).resolve().parents[1]


@pytest.fixture()
def env(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    store = tmp_path / "store"
    for name, val in {
        "RAT_ROOT": str(repo),
        "RAT_STORE": str(store),
        "RAT_TOOLS": str(tmp_path / "tools"),
        "RAT_DEVIN_RUNS": str(tmp_path / "runs"),
        "RAT_CODEX_RUNS": str(tmp_path / "cruns"),
        "RAT_DEVIN_QUEUE": str(tmp_path / "queue.md"),
        "RAT_DOWNLOADS": str(tmp_path / "dl"),
        "RAT_GIT": "git",
        "RAT_AGENT": "pytest-agent",
        "RAT_SESSION": "pytest",
    }.items():
        monkeypatch.setenv(name, val)
    sys.path.insert(0, str(HUB))
    for m in ("rat_core", "collect"):
        sys.modules.pop(m, None)
    core = importlib.import_module("rat_core")
    collect = importlib.import_module("collect")

    def g(*a):
        return subprocess.run(["git", *a], cwd=repo, capture_output=True, text=True, check=True,
                              env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
                                   "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}).stdout

    g("init", "-q")
    g("checkout", "-q", "-b", "main")
    (repo / "a.txt").write_text("one\n")
    g("add", "a.txt")
    g("commit", "-q", "-m", "feat: first\n\n이유: 테스트 이유\nAgent: devin-x")
    return core, collect, repo, store, g, tmp_path


def _stamp(core, minutes_ago=0):
    from datetime import timedelta
    return (core.now_kst() - timedelta(minutes=minutes_ago)).strftime("%Y%m%d-%H%M%S")


def _mk_devin_run(runs_dir, name, exit_code=None):
    d = runs_dir / name
    d.mkdir(parents=True)
    if exit_code is not None:
        (d / "exit_code.txt").write_text(str(exit_code))
    return d


def test_agents_key_present_and_dict(env):
    core, collect = env[0], env[1]
    s = collect.snapshot()
    assert "agents" in s and isinstance(s["agents"], dict)
    assert s["agents"]["devin-x"]["commits_24h"] == 1


def test_agent_bucket_has_exact_fields(env):
    collect = env[1]
    s = collect.snapshot()
    row = s["agents"]["devin-x"]
    for k in ("commits_24h", "why_missing_pct", "backups_24h", "runs_24h", "failed_24h"):
        assert k in row
    assert row["why_missing_pct"] == 0.0


def test_commit_without_trailer_is_unattributed(env):
    core, collect, repo, store, g = env[0], env[1], env[2], env[3], env[4]
    (repo / "b.txt").write_text("b")
    g("add", "b.txt")
    g("commit", "-q", "-m", "chore: no reason no agent")
    s = collect.snapshot()
    un = s["agents"]["unattributed"]
    assert un["commits_24h"] == 1 and un["why_missing_pct"] == 100.0
    assert s["agents"]["devin-x"]["commits_24h"] == 1


def test_branch_prefix_infers_agent(env):
    core, collect, repo, store, g = env[0], env[1], env[2], env[3], env[4]
    g("checkout", "-q", "-b", "codex/fix-thing")
    (repo / "b.txt").write_text("b")
    g("add", "b.txt")
    g("commit", "-q", "-m", "chore: branch work")
    s = collect.snapshot()
    assert s["agents"]["codex"]["commits_24h"] == 1
    assert "unattributed" not in s["agents"] or s["agents"]["unattributed"]["commits_24h"] == 0


def test_backup_attributed_via_record(env):
    core, collect, repo = env[0], env[1], env[2]
    f = repo / "scripts" / "x.ps1"
    f.write_text("v1")
    core.make_backup(f, "because test", tag="t", agent="devin-x")
    s = collect.snapshot()
    assert s["agents"]["devin-x"]["backups_24h"] == 1


def test_devin_owner_runs_and_failures(env):
    core, collect, tmp = env[0], env[1], env[5]
    runs = tmp / "runs"
    _mk_devin_run(runs, f"{_stamp(core)}_PASTE_DEVIN_rat-d09-x_aaaa", exit_code=0)
    _mk_devin_run(runs, f"{_stamp(core, 5)}_PASTE_DEVIN_rat-d09-y_bbbb", exit_code=124)
    _mk_devin_run(runs, f"{_stamp(core, 6)}_PASTE_DEVIN_grok-z_cccc", exit_code=0)
    s = collect.snapshot()
    assert s["agents"]["rat"]["runs_24h"] == 2 and s["agents"]["rat"]["failed_24h"] == 1
    assert s["agents"]["grok"]["runs_24h"] == 1 and s["agents"]["grok"]["failed_24h"] == 0


def test_codex_model_runs_and_failure(env):
    core, collect, tmp = env[0], env[1], env[5]
    cr = tmp / "cruns"
    ok = cr / f"{_stamp(core)}_job1"
    ok.mkdir(parents=True)
    (ok / "summary.json").write_text(json.dumps({"exit": 0, "model": "gpt-6.1-sol", "durationMs": 60000}))
    bad = cr / f"{_stamp(core, 4)}_job2"
    bad.mkdir(parents=True)
    (bad / "summary.json").write_text(json.dumps({"exit": 1, "model": "gpt-6.1-sol"}))
    s = collect.snapshot()
    a = s["agents"]["gpt-6.1-sol"]
    assert a["runs_24h"] == 2 and a["failed_24h"] == 1


def test_render_md_has_agent_table(env):
    collect = env[1]
    md = collect.render_md(collect.snapshot())
    assert "## 에이전트별" in md and "| 에이전트 |" in md and "| devin-x |" in md


def test_metrics_jsonl_has_agents_active(env):
    core, collect = env[0], env[1]
    s = collect.write_snapshot()
    lines = (core.STORE / "metrics.jsonl").read_text(encoding="utf-8").strip().splitlines()
    row = json.loads(lines[-1])
    assert row["agents_active"] == len(s["agents"]) >= 1


def test_existing_snapshot_keys_preserved(env):
    collect = env[1]
    s = collect.snapshot()
    for k in ("git", "backups", "devin", "codex", "queues", "live", "records", "tasks", "gh"):
        assert k in s
    assert s["git"]["commits_24h"] >= 1
