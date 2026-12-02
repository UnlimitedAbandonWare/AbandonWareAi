# -*- coding: utf-8 -*-
"""pytest -q scripts/rationale_hub/tests/test_ledger_verify.py  (temp git repo; read-only verify)."""
import importlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

HUB = Path(__file__).resolve().parents[1]
LEDGER_REF = "refs/heads/rationale/ledger"


@pytest.fixture()
def env(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    store = tmp_path / "store"
    monkeypatch.setenv("RAT_ROOT", str(repo))
    monkeypatch.setenv("RAT_STORE", str(store))
    monkeypatch.setenv("RAT_GIT", "git")
    monkeypatch.setenv("RAT_AGENT", "pytest-agent")
    sys.path.insert(0, str(HUB))
    for m in ("rat_core", "ledger_verify"):
        sys.modules.pop(m, None)
    core = importlib.import_module("rat_core")
    lv = importlib.import_module("ledger_verify")

    def g(*a):
        return subprocess.run(["git", *a], cwd=repo, capture_output=True, text=True, check=True,
                              env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
                                   "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}).stdout

    g("init", "-q")
    (repo / "a.txt").write_text("one\n")
    g("add", "a.txt")
    g("commit", "-q", "-m", "feat: first\n\n이유: 테스트 이유\nAgent: devin-x")
    return core, lv, repo, store, g


def _put_ledger(repo, files: dict, parent: bool = True):
    """임시 인덱스로 원장 브랜치를 files 그대로 새로 쓴다 (픽스처 저장소 전용)."""
    idx = repo / ".git" / "lv-index"
    env = {**os.environ, "GIT_INDEX_FILE": str(idx), "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}

    def gg(*a, inp=None, check=True):
        r = subprocess.run(["git", *a], cwd=repo, capture_output=True, env=env, input=inp)
        assert not check or r.returncode == 0, (a, r.stderr.decode("utf-8", "replace"))
        return r.stdout.decode().strip()

    old = gg("rev-parse", "--verify", "-q", LEDGER_REF, check=False)
    if idx.exists():
        idx.unlink()
    if parent and old:
        gg("read-tree", old)
    for p, content in files.items():
        h = gg("hash-object", "-w", "--stdin", inp=content.encode("utf-8"))
        gg("update-index", "--add", "--cacheinfo", f"100644,{h},{p}")
    tree = gg("write-tree")
    c = gg(*["commit-tree", tree, "-m", "lv"] + (["-p", old] if parent and old else []))
    gg("update-ref", LEDGER_REF, c)
    idx.unlink(missing_ok=True)
    return c


def _rec(rid="RAT-T1", ym="2026-11", schema="awx.rationale.v1", **kw):
    r = {"schema": schema, "id": rid, "ts": f"{ym}-10T11:00:00+09:00", "kind": "edit",
         "why": "test", "files": [], "synced": True}
    r.update(kw)
    return r


def _rec_json(r, ym="2026-11"):
    return {f"records/{ym}/{r['id']}.json": json.dumps(r, ensure_ascii=False, indent=2) + "\n",
            f"md/{ym}/{r['id']}.md": f"# {r['id']}\n"}


def _put_store(store, rec: dict):
    d = store / "records"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{rec['id']}.json").write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")


def _checks(res):
    return {v["check"] for v in res["violations"]}


def test_clean_state_ok(env):
    core, lv, repo, store, g = env
    core.record_commit("HEAD")
    assert core.ledger_sync()["synced"] >= 1
    res = lv.verify(repo, store)
    assert res["ok"] and res["violations"] == []
    assert res["counts"]["ledger_json"] >= 1 and res["counts"]["notes"] >= 1


def test_md_missing_flagged(env):
    _, lv, repo, store, g = env
    _put_ledger(repo, {"records/2026-11/RAT-T1.json": json.dumps(_rec()) + "\n"}, parent=False)
    assert "a-md-missing" in _checks(lv.verify(repo, store))


def test_md_orphan_flagged(env):
    _, lv, repo, store, g = env
    _put_ledger(repo, {"md/2026-11/RAT-T2.md": "# RAT-T2\n"}, parent=False)
    assert "a-md-orphan" in _checks(lv.verify(repo, store))


def test_bad_schema_flagged(env):
    _, lv, repo, store, g = env
    _put_ledger(repo, _rec_json(_rec(schema="wrong.schema")), parent=False)
    assert "b-schema" in _checks(lv.verify(repo, store))


def test_invalid_json_flagged(env):
    _, lv, repo, store, g = env
    _put_ledger(repo, {"records/2026-11/RAT-T3.json": "not-json{\n",
                       "md/2026-11/RAT-T3.md": "# RAT-T3\n"}, parent=False)
    assert "a-json-invalid" in _checks(lv.verify(repo, store))


def test_secret_in_ledger_flagged(env):
    _, lv, repo, store, g = env
    r = _rec(why="leak " + "gh" + "p_" + "Z" * 30)
    _put_ledger(repo, _rec_json(r), parent=False)
    assert "c-secret-ledger-json" in _checks(lv.verify(repo, store))


def test_duplicate_id_flagged(env):
    _, lv, repo, store, g = env
    files = _rec_json(_rec("RAT-DUP", ym="2026-10"), ym="2026-10")
    files.update(_rec_json(_rec("RAT-DUP", ym="2026-11"), ym="2026-11"))
    _put_ledger(repo, files, parent=False)
    assert "f-duplicate-id" in _checks(lv.verify(repo, store))


def test_synced_but_not_in_ledger(env):
    _, lv, repo, store, g = env
    _put_store(store, _rec("RAT-S1", synced=True))
    assert "e-synced-not-in-ledger" in _checks(lv.verify(repo, store))


def test_unsynced_but_in_ledger(env):
    _, lv, repo, store, g = env
    r = _rec("RAT-S2")
    _put_ledger(repo, _rec_json(r), parent=False)
    _put_store(store, {**r, "synced": False})
    checks = _checks(lv.verify(repo, store))
    assert "e-unsynced-in-ledger" in checks and "e-synced-not-in-ledger" not in checks


def test_ledger_record_missing_in_store(env):
    _, lv, repo, store, g = env
    _put_ledger(repo, _rec_json(_rec("RAT-S3")), parent=False)
    assert "e-ledger-not-in-store" in _checks(lv.verify(repo, store))


def test_note_orphan_flagged(env):
    core, lv, repo, store, g = env
    core.add_note(g("rev-parse", "HEAD").strip(),
                  {"schema": "awx.rationale.v1", "id": "RAT-NOPE", "why": "x"})
    assert "d-note-orphan" in _checks(lv.verify(repo, store))


def test_note_missing_flagged(env):
    core, lv, repo, store, g = env
    sha = g("rev-parse", "HEAD").strip()
    _put_store(store, _rec("RAT-C1", kind="commit", commit=sha[:12], synced=False))
    assert "d-note-missing" in _checks(lv.verify(repo, store))


def test_note_id_mismatch_flagged(env):
    core, lv, repo, store, g = env
    sha = g("rev-parse", "HEAD").strip()
    _put_store(store, _rec("RAT-C2", kind="commit", commit=sha[:12], synced=False))
    core.add_note(sha, {"schema": "awx.rationale.v1", "id": "RAT-OTHER", "why": "x"})
    checks = _checks(lv.verify(repo, store))
    assert "d-note-id-mismatch" in checks and "d-note-orphan" in checks


def test_note_bad_json_flagged(env):
    core, lv, repo, store, g = env
    sha = g("rev-parse", "HEAD").strip()
    ident = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
             "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
    r = subprocess.run(["git", "notes", "--ref", "refs/notes/rationale", "add", "-f", "-m",
                        "plain text not json", sha], cwd=repo, capture_output=True,
                       env={**os.environ, **ident})
    assert r.returncode == 0
    assert "d-note-bad-json" in _checks(lv.verify(repo, store))


def test_cli_exit_codes(env):
    core, lv, repo, store, g = env
    e = {**os.environ, "RAT_ROOT": str(repo), "RAT_STORE": str(store), "RAT_GIT": "git"}
    script = HUB / "ledger_verify.py"
    r0 = subprocess.run([sys.executable, "-B", str(script), "--repo", str(repo), "--store", str(store), "--json"],
                        capture_output=True, text=True, env=e)
    assert r0.returncode == 0 and json.loads(r0.stdout)["ok"]
    _put_store(store, _rec("RAT-BROKEN", synced=True))
    r1 = subprocess.run([sys.executable, "-B", str(script), "--repo", str(repo), "--store", str(store)],
                        capture_output=True, text=True, env=e)
    assert r1.returncode == 1 and "e-synced-not-in-ledger" in r1.stdout


def test_no_refs_empty_ok(env):
    _, lv, repo, store, g = env
    res = lv.verify(repo, store)
    assert res["ok"] and res["refs"] == {"ledger": False, "notes": False}
