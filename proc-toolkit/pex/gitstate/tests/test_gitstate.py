"""pex gitstate contract tests - temp repos only, never touches the real repo."""
from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

LANE = Path(__file__).resolve().parents[1]
PEX = LANE.parent
FIXTURES = PEX / "_contract" / "fixtures"
SPEC = importlib.util.spec_from_file_location("pex_gitstate", LANE / "gitstate.py")
gs = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(gs)

GIT_ENV_STRIP = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR",
                 "GIT_OBJECT_DIRECTORY")


def _git(repo, *args, check=True):
    env = dict(os.environ)
    for k in list(env):
        if k in GIT_ENV_STRIP or k.startswith("GIT_CONFIG"):
            env.pop(k, None)
    cp = subprocess.run(["git", "-C", str(repo), *args], capture_output=True,
                        text=True, timeout=20, env=env)
    if check and cp.returncode != 0:
        raise AssertionError("git %s failed: %s" % (args[0], cp.stderr[:200]))
    return cp


def _git_out(repo, *args):
    return _git(repo, *args).stdout.strip()


def _snap(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def _rmtree(path):
    def _onerr(fn, p, _e):
        try:
            os.chmod(p, 0o777)
            fn(p)
        except OSError:
            pass
    shutil.rmtree(path, ignore_errors=True)
    shutil.rmtree(path, onerror=_onerr)


class GitStateCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="tmp_", dir=str(LANE)))
        self.repo = self.tmp / "repo"
        self.store = self.tmp / "store"
        self.repo.mkdir(parents=True)
        _git(self.repo, "init", "-b", "work")
        (self.repo / "a.txt").write_text("one\n", encoding="utf-8")
        _git(self.repo, "add", "a.txt")
        _git(self.repo, "-c", "user.name=t", "-c", "user.email=t@localhost",
             "commit", "-m", "init")

    def tearDown(self):
        _git(self.repo, "worktree", "remove", str(self.store),
             check=False)
        _git(self.repo, "worktree", "remove", "--force", str(self.store),
             check=False)
        _git(self.repo, "worktree", "prune", check=False)
        _rmtree(self.tmp)
        self.assertFalse(self.tmp.exists())

    def _work_state(self):
        return {"head": _git_out(self.repo, "rev-parse", "HEAD"),
                "branch": _git_out(self.repo, "branch", "--show-current"),
                "status": _git_out(self.repo, "status", "--porcelain"),
                "staged": _git_out(self.repo, "diff", "--cached", "--name-only")}


class EnsureStoreTests(GitStateCase):
    def test_creates_orphan_worktree_and_leaves_caller_untouched(self):
        before = self._work_state()
        info = gs.ensure_store(self.repo, self.store)
        self.assertTrue((self.store / ".git").exists())
        self.assertEqual(info["branch"], "proc-state")
        self.assertTrue(info["created"])
        self.assertEqual(_git_out(self.store, "symbolic-ref", "HEAD"),
                         "refs/heads/proc-state")
        self.assertEqual(_git_out(self.store, "rev-list", "--count", "HEAD"),
                         "1")  # bootstrap only
        self.assertEqual(self._work_state(), before)

    def test_idempotent_existing_store(self):
        gs.ensure_store(self.repo, self.store)
        again = gs.ensure_store(self.repo, self.store)
        self.assertFalse(again["created"])
        self.assertEqual(_git_out(self.store, "rev-list", "--count", "HEAD"),
                         "1")

    def test_store_inside_repo_refused(self):
        inside = self.repo / "state-store"
        with self.assertRaises(gs.GitStateError):
            gs.ensure_store(self.repo, inside)
        self.assertEqual(_git_out(self.repo, "status", "--porcelain"), "")


class CommitStateTests(GitStateCase):
    def test_two_snapshots_three_commits(self):
        before = self._work_state()
        r1 = gs.commit_state(_snap("snap_a.json"), self.repo, self.store)
        r2 = gs.commit_state(_snap("snap_b.json"), self.repo, self.store)
        self.assertTrue(r1["commit"] and r2["commit"])
        self.assertFalse(r1.get("unchanged"))
        self.assertEqual(_git_out(self.store, "rev-list", "--count", "HEAD"),
                         "3")  # bootstrap + 2 snapshots
        entries = gs.log(self.store)
        self.assertEqual(len(entries), 3)
        self.assertTrue(all(e["commit"] and e["subject"] for e in entries))
        self.assertEqual(self._work_state(), before)

    def test_identical_snapshot_is_unchanged(self):
        r1 = gs.commit_state(_snap("snap_a.json"), self.repo, self.store)
        r2 = gs.commit_state(_snap("snap_a.json"), self.repo, self.store)
        self.assertTrue(r1["commit"])
        self.assertIsNone(r2["commit"])
        self.assertTrue(r2["unchanged"])
        self.assertEqual(_git_out(self.store, "rev-list", "--count", "HEAD"),
                         "2")  # bootstrap + 1
        hist = self.store / "hosts" / "FIXTURE-HOST" / "history.ndjson"
        self.assertEqual(len(hist.read_text().splitlines()), 1)

    def test_files_and_history_written(self):
        gs.commit_state(_snap("snap_a.json"), self.repo, self.store)
        hdir = self.store / "hosts" / "FIXTURE-HOST"
        self.assertTrue((hdir / "snapshot.json").is_file())
        self.assertTrue((hdir / "tree.txt").is_file())
        self.assertTrue((hdir / "ports.txt").is_file())
        self.assertTrue((hdir / "history.ndjson").is_file())
        self.assertIn("18180", (hdir / "ports.txt").read_text())

    def test_show_roundtrip(self):
        r = gs.commit_state(_snap("snap_a.json"), self.repo, self.store)
        back = gs.show(self.store, r["commit"])
        self.assertEqual(back, gs.normalize(_snap("snap_a.json")))
        self.assertEqual(gs.show(self.store, "HEAD"), back)


class NormalizeTests(unittest.TestCase):
    def test_deterministic_and_idempotent(self):
        a = gs.normalize(_snap("snap_a.json"))
        self.assertEqual(a, gs.normalize(_snap("snap_a.json")))
        self.assertEqual(a, gs.normalize(a))  # idempotent

    def test_sorted_and_rounded(self):
        snap = {"procs": [{"pid": 9, "name": "z", "cpu_pct": 33.2, "rss_mb": 94},
                          {"pid": 1, "name": "a", "cpu_pct": None, "rss_mb": None},
                          {"pid": 2, "name": "a"}],
                "conns": [{"lport": 9000, "pid": 9}, {"lport": 80, "pid": None}],
                "meta": {"elapsed_ms": 5, "count": 3}}
        n = gs.normalize(snap)
        self.assertEqual([(p["name"], p["pid"]) for p in n["procs"]],
                         [("a", 1), ("a", 2), ("z", 9)])
        self.assertEqual([c["lport"] for c in n["conns"]], [80, 9000])
        self.assertEqual(n["procs"][2]["cpu_pct"], 35)
        self.assertEqual(n["procs"][2]["rss_mb"], 90)
        self.assertIsNone(n["procs"][0]["cpu_pct"])
        self.assertNotIn("elapsed_ms", n["meta"])
        self.assertIn("elapsed_ms", snap["meta"])  # input untouched


if __name__ == "__main__":
    unittest.main()
