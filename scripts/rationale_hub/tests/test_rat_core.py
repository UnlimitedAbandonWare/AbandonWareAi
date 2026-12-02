# -*- coding: utf-8 -*-
"""pytest -q scripts/rationale_hub/tests/test_rat_core.py  (temp git repo; never touches the real repo or store)."""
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
    repo.mkdir()
    store = tmp_path / "store"
    monkeypatch.setenv("RAT_ROOT", str(repo))
    monkeypatch.setenv("RAT_STORE", str(store))
    monkeypatch.setenv("RAT_TOOLS", str(tmp_path / "tools"))
    monkeypatch.setenv("RAT_DEVIN_RUNS", str(tmp_path / "runs"))
    monkeypatch.setenv("RAT_CODEX_RUNS", str(tmp_path / "cruns"))
    monkeypatch.setenv("RAT_DOWNLOADS", str(tmp_path / "dl"))
    monkeypatch.setenv("RAT_GIT", "git")
    monkeypatch.setenv("RAT_AGENT", "pytest-agent")
    sys.path.insert(0, str(HUB))
    for m in ("rat_core", "collect"):
        sys.modules.pop(m, None)
    core = importlib.import_module("rat_core")

    def g(*a):
        return subprocess.run(["git", *a], cwd=repo, capture_output=True, text=True, check=True,
                              env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}).stdout

    g("init", "-q")
    (repo / "a.txt").write_text("one\n")
    g("add", "a.txt")
    g("commit", "-q", "-m", "feat: first\n\n이유: 테스트 이유\nAgent: devin-x")
    return core, repo, store, g


def test_redact_removes_values(env):
    core = env[0]
    fake = "gh" + "p_" + "A" * 30
    txt, kinds = core.redact(f"token {fake} and password=" + "x" * 30)
    assert fake not in txt and "github-token" in kinds and "sensitive-assignment" in kinds


def test_parse_commit_message_korean_and_trailer(env):
    core = env[0]
    p = core.parse_commit_message("s\n\n이유: 한글 이유\nWhy: trailer why\nAgent: codex")
    assert p["why"] == "trailer why" and p["trailers"]["Agent"] == "codex"
    assert core.parse_commit_message("s\n\n이유: 한글 이유")["why"] == "한글 이유"
    assert core.parse_commit_message("just subject")["why"] is None


def test_compose_has_trailers_and_no_secret(env):
    core = env[0]
    fake = "AK" + "IA" + "B" * 16
    m = core.compose_message("fix: x", f"because {fake}", agent="devin", brief="PASTE_DEVIN_a")
    assert "Why:" in m and "Agent: devin" in m and "Brief: PASTE_DEVIN_a" in m and fake not in m


def test_record_commit_writes_json_md_and_note(env):
    core, repo, store, g = env
    rec = core.record_commit("HEAD")
    assert rec["why_source"] == "commit-message" and rec["why"] == "테스트 이유" and rec["agent"] == "devin-x"
    assert (store / "records" / f"{rec['id']}.json").exists() and (store / "md" / f"{rec['id']}.md").exists()
    assert core.has_note("HEAD")


def test_record_commit_without_reason_is_flagged_and_infer_marks_inferred(env):
    core, repo, store, g = env
    (repo / "b.txt").write_text("b")
    g("add", "b.txt")
    g("commit", "-q", "-m", "chore: no reason here")
    r1 = core.record_commit("HEAD")
    assert r1["why_source"] == "none" and r1["extra"]["reason_missing"] is True
    (repo / "c.txt").write_text("c")
    g("add", "c.txt")
    g("commit", "-q", "-m", "chore: another without reason")
    r2 = core.record_commit("HEAD", infer=True)
    assert r2["inferred"] is True and r2["why"].startswith("(추정)")


def test_make_backup_never_overwrites_and_records(env, tmp_path):
    core = env[0]
    f = tmp_path / "x.ps1"
    f.write_text("v1")
    r1 = core.make_backup(f, "because A", tag="t")
    r2 = core.make_backup(f, "because B", tag="t")
    assert Path(r1["backup_path"]) != Path(r2["backup_path"]) and Path(r1["backup_path"]).read_text() == "v1"
    assert r1["why_source"] == "explicit" and r1["sha_backup"] == r1["sha_before"]


def test_index_backups_uses_config_notes(env, tmp_path):
    core = env[0]
    d = tmp_path / "tools"
    d.mkdir()
    (d / "run.ps1.bak-cap40-20261110-0635").write_text("old")
    (d / "other.json.bak").write_text("{}")
    notes = {"_note_cap40_20261110": "user raised cap 20->40"}
    res = core.index_backups([d], notes)
    assert res["created"] == 2 and res["why_config_note"] == 1
    assert core.index_backups([d], notes)["created"] == 0  # idempotent


def test_ledger_sync_is_plumbing_only(env):
    core, repo, store, g = env
    core.record_commit("HEAD")
    (repo / "dirty.txt").write_text("untracked change")
    before_index = (repo / ".git" / "index").read_bytes()
    res = core.ledger_sync()
    assert res["synced"] >= 1 and res["branch"] == "rationale/ledger"
    assert (repo / ".git" / "index").read_bytes() == before_index  # real index untouched
    assert "records/" in g("ls-tree", "-r", "--name-only", "rationale/ledger")
    assert core.ledger_sync()["synced"] == 0  # nothing left


def test_ledger_blocks_unredacted_secret(env, tmp_path):
    core, repo, store, g = env
    rec = core.write_record("edit", "ok", what="x")
    p = store / "records" / f"{rec['id']}.json"
    d = json.loads(p.read_text(encoding="utf-8"))
    d["what"] = "leak " + "gh" + "p_" + "Z" * 30
    p.write_text(json.dumps(d), encoding="utf-8")
    assert core.ledger_sync().get("error") == "secret_guard_block"


def test_enqueue_issue_redacts_and_flush_without_gh_keeps_queue(env, monkeypatch):
    core = env[0]
    monkeypatch.setattr(core, "gh_authenticated", lambda: (False, "gh_not_logged_in"))
    it = core.enqueue_issue("t", "body " + "sk-" + "a" * 30)
    assert "sk-aaaa" not in it["body"] and set(it["labels"]) == {"rationale", "backup", "agent-trace"}
    res = core.flush_issues()
    assert res["flushed"] == 0 and res["reason"] == "gh_not_logged_in" and res["pending"] == 1


def test_cli_post_commit_never_raises_outside_repo(env, tmp_path, monkeypatch):
    monkeypatch.setenv("RAT_ROOT", str(tmp_path / "nowhere"))
    r = subprocess.run([sys.executable, "-B", str(HUB / "rat_cli.py"), "post-commit"], capture_output=True, env={**os.environ})
    assert r.returncode == 0


def test_collect_snapshot_shape_on_temp_repo(env):
    core = env[0]
    sys.modules.pop("collect", None)
    collect = importlib.import_module("collect")
    core.record_commit("HEAD")
    s = collect.snapshot()
    for k in ("git", "backups", "devin", "codex", "queues", "live", "records", "tasks", "gh"):
        assert k in s
    assert s["git"]["commits_24h"] >= 1 and s["git"]["why_missing_pct_24h"] == 0.0
    collect.write_snapshot(s)
    assert (core.STORE / "latest.json").exists()
