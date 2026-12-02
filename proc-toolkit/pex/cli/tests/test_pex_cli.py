"""pex cli tests: subprocess-driven, stub lanes under a temp PEX_ROOT.

Run from pex/:  python -B -m unittest discover -s cli/tests -t .
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

PEX_DIR = Path(__file__).resolve().parents[2]
PEX = PEX_DIR / "cli" / "pex.py"
FIX = PEX_DIR / "_contract" / "fixtures"

SNAP = {"schema": "pex.snapshot/1", "taken_at": "2026-01-01T00:00:00+00:00",
        "host": "T", "source": "fixture",
        "procs": [{"pid": 1, "ppid": None, "uid": "1@1", "name": "t",
                   "exe": None, "cmdline": [], "cmd_hash": "h", "key": "t|h",
                   "create_time": 1.0, "user": None, "status": "running",
                   "cpu_pct": 0.0, "rss_mb": 1.0, "threads": 1, "handles": 1}],
        "conns": [], "errors": [],
        "meta": {"elapsed_ms": 0, "collector": "fixture", "count": 1,
                 "scope": "dev"}}

STUBS = {
    "collect/collector.py": """import json, os
_SNAP = %r
def collect(scope="dev", timeout_ms=5000, with_conns=True):
    fail = os.environ.get("PEX_STUB_FAIL")
    if fail:
        e = RuntimeError("stub " + fail); e.error_class = fail; raise e
    return dict(_SNAP)
def load(path):
    return json.loads(open(path, encoding="utf-8").read())
def validate(snap):
    return [] if isinstance(snap, dict) and snap.get("schema") == "pex.snapshot/1" else ["bad"]
""" % SNAP,
    "tree/tree.py": """def build_tree(snap):
    return {"roots": [{"uid": "1@1", "pid": 1, "name": "t", "children": []}], "orphans": []}
def subtree(snap, pid): return build_tree(snap)
def ancestors(snap, pid): return []
def filter_name(tree, needle): return tree
def render_text(tree, max_depth=None): return "1 t 1MB"
""",
    "ports/ports.py": """import os
def ports(snap, listen_only=False):
    return [{"pid": 1, "name": "t", "uid": "1@1", "proto": "tcp", "lport": 8080,
             "laddr": "127.0.0.1", "state": "LISTEN", "raddr": None, "rport": None}]
def who_owns(snap, port):
    owners = [] if os.environ.get("PEX_STUB_NOOWNER") else [{"pid": 1, "uid": "1@1", "name": "t"}]
    return {"port": int(port), "owners": owners, "state": "LISTEN"}
def conflicts(snap):
    return [8080] if os.environ.get("PEX_STUB_CONFLICT") else []
""",
    "diff/diff.py": """def diff(a, b, cpu_delta=20.0, rss_delta_mb=200.0):
    return {"started": [], "exited": [], "changed": [], "ports_opened": [],
            "ports_closed": [], "summary": "+0 -0 ~0 ports +0 -0"}
def render_md(d): return "# diff"
def validate(s): return []
""",
    "loops/loops.py": """import json, os, pathlib
def detect(snaps, window_s=600, min_restarts=3):
    if os.environ.get("PEX_STUB_LOOP"):
        return [{"key": "w|h", "name": "w", "restarts": 3,
                 "uids": ["1@1", "1@2", "1@3"], "first": "a", "last": "b",
                 "period_s": 10.0, "score": 0.5, "error_class": "crash"}]
    return []
def load_series(d):
    return [json.loads(p.read_text(encoding="utf-8"))
            for p in sorted(pathlib.Path(d).glob("*.json"))]
""",
    "gitstate/gitstate.py": """class GitStateError(RuntimeError):
    def __init__(self, detail, error_class="crash"):
        super().__init__(detail); self.error_class = error_class
def ensure_store(repo, store_dir=None, branch="proc-state"):
    return {"store": store_dir, "repo": repo, "branch": branch, "created": False}
def normalize(snap): return snap
def commit_state(snap, repo, store_dir=None, message=None, diff_summary=None):
    return {"commit": "abc123", "files": ["hosts/T/snapshot.json"],
            "branch": "proc-state", "unchanged": False}
def log(store_dir, n=20):
    return [{"commit": "abc123", "date": "2026-01-01", "subject": "pex(T): +0 -0"}]
def show(store_dir, rev):
    import json
    return json.loads(%r)
""" % json.dumps(SNAP),
    "guard/guard.py": """import os
def own_add(pid, note="", ledger=None):
    return {"pid": int(pid), "uid": "%d@1" % int(pid), "note": note}
def own_list(ledger=None): return []
def can_kill(snap, pid, ledger=None, agent_id=None): return (True, "ok")
def kill(pid, execute=False, tree=False, snap=None, ledger=None, agent_id=None):
    refused = [{"pid": int(pid), "reason": "protected"}] if os.environ.get("PEX_STUB_REFUSE") else []
    return {"pid": int(pid), "tree": bool(tree), "execute": bool(execute),
            "targets": [], "refused": refused, "killed": [], "failed": []}
""",
    "modules/modules.py": """def inspect(pid, timeout_ms=3000):
    return {"pid": int(pid), "uid": "%d@1" % int(pid), "exe": None, "cwd": None,
            "num_handles": None, "num_threads": None, "open_files": [],
            "modules": [], "env_keys": [], "children": [], "conns": [], "errors": []}
def inspect_fixture(obj): return obj
""",
}


def _run(args, env=None, cwd=None):
    e = dict(os.environ)
    e.pop("PEX_ROOT", None)
    if env:
        e.update(env)
    return subprocess.run([sys.executable, "-B", str(PEX)] + list(args),
                          capture_output=True, text=True, env=e,
                          cwd=str(cwd or PEX_DIR), timeout=60)


class StubRoot:
    def __init__(self, skip=()):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        for rel, body in STUBS.items():
            lane = rel.split("/")[0]
            if lane in skip:
                continue
            path = root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(body, encoding="utf-8")
        (root / "snap.json").write_text(json.dumps(SNAP), encoding="utf-8")
        self.root = root
        self.snap = str(root / "snap.json")

    def env(self, **kw):
        e = {"PEX_ROOT": str(self.root)}
        e.update(kw)
        return e


class TestHelp(unittest.TestCase):
    def test_help_exit0_lists_verbs(self):
        cp = _run(["--help"])
        self.assertEqual(cp.returncode, 0, cp.stderr)
        for v in ("snapshot", "tree", "ports", "who-owns", "diff", "loops",
                  "inspect", "commit-state", "state-log", "state-show",
                  "own", "kill", "doctor"):
            self.assertIn(v, cp.stdout)


class TestStubDispatch(unittest.TestCase):
    def setUp(self):
        self.stub = StubRoot()
        self.addCleanup(self.stub.tmp.cleanup)

    def _json(self, args, env=None):
        cp = _run(args, env=self.stub.env(**(env or {})))
        self.assertNotIn("Traceback", cp.stderr)
        return cp, json.loads(cp.stdout)

    def test_snapshot(self):
        cp, out = self._json(["snapshot"])
        self.assertEqual(cp.returncode, 0)
        self.assertEqual(out["schema"], "pex.snapshot/1")

    def test_verbs_json(self):
        f = self.stub.snap
        cases = [
            (["tree", "--from", f], 0),
            (["ports", "--from", f], 0),
            (["who-owns", "8080", "--from", f], 0),
            (["diff", f, f], 0),
            (["loops", "--dir", str(self.stub.root)], 0),
            (["inspect", "1"], 0),
            (["state-log"], 0),
            (["state-show", "abc123"], 0),
            (["own", "list"], 0),
            (["own", "add", "1", "--note", "x"], 0),
            (["kill", "1"], 0),
            (["doctor"], None),
            (["commit-state", "--repo", str(self.stub.root),
              "--store", str(self.stub.root / "store")], 0),
        ]
        for args, want in cases:
            cp = _run(args, env=self.stub.env())
            self.assertNotIn("Traceback", cp.stderr, args)
            try:
                out = json.loads(cp.stdout)
            except json.JSONDecodeError:
                self.fail("not JSON: %s -> %s" % (args, cp.stdout[:200]))
            if want is not None:
                self.assertEqual(cp.returncode, want,
                                 "%s -> %s" % (args, cp.stdout[:200]))
            self.assertIsInstance(out, (dict, list), args)

    def test_missing_lane(self):
        stub = StubRoot(skip=("tree",))
        self.addCleanup(stub.tmp.cleanup)
        cp = _run(["tree", "--from", stub.snap], env=stub.env())
        out = json.loads(cp.stdout)
        self.assertEqual(cp.returncode, 1)
        self.assertEqual(out["ok"], False)
        self.assertEqual(out["error_class"], "crash")
        self.assertIn("lane tree missing", out["detail"])
        self.assertNotIn("Traceback", cp.stderr)

    def test_missing_lane_modules(self):
        stub = StubRoot(skip=("modules",))
        self.addCleanup(stub.tmp.cleanup)
        cp = _run(["inspect", "1"], env=stub.env())
        self.assertEqual(cp.returncode, 1)
        self.assertEqual(json.loads(cp.stdout)["error_class"], "crash")

    def test_exit2_findings(self):
        f = self.stub.snap
        checks = [
            (["ports", "--from", f], {"PEX_STUB_CONFLICT": "1"}),
            (["who-owns", "8080", "--from", f], {"PEX_STUB_NOOWNER": "1"}),
            (["loops", "--dir", str(self.stub.root)], {"PEX_STUB_LOOP": "1"}),
            (["kill", "1"], {"PEX_STUB_REFUSE": "1"}),
        ]
        for args, extra in checks:
            cp = _run(args, env=self.stub.env(**extra))
            self.assertEqual(cp.returncode, 2, "%s -> %s" % (args, cp.stdout[:200]))
            self.assertEqual(json.loads(cp.stdout)["ok"], False)

    def test_exit3_timeout_exit4_permission(self):
        cp = _run(["snapshot"], env=self.stub.env(PEX_STUB_FAIL="timeout"))
        self.assertEqual(cp.returncode, 3)
        self.assertEqual(json.loads(cp.stdout)["error_class"], "timeout")
        cp = _run(["snapshot"], env=self.stub.env(PEX_STUB_FAIL="permission"))
        self.assertEqual(cp.returncode, 4)
        self.assertEqual(json.loads(cp.stdout)["error_class"], "permission")
        cp = _run(["snapshot"], env=self.stub.env(PEX_STUB_FAIL="crash"))
        self.assertEqual(cp.returncode, 1)
        self.assertNotIn("Traceback", cp.stderr)


class TestRealLanes(unittest.TestCase):
    """Against the real pex lanes + contract fixtures."""

    def test_tree_from_fixture(self):
        cp = _run(["tree", "--from", str(FIX / "snap_a.json")])
        self.assertEqual(cp.returncode, 0, cp.stdout[:300] + cp.stderr[:300])
        out = json.loads(cp.stdout)
        self.assertTrue(out["roots"])

    def test_ports_conflict_fixture_exit2(self):
        cp = _run(["ports", "--listen", "--from", str(FIX / "snap_b.json")])
        self.assertEqual(cp.returncode, 2, cp.stdout[:300])
        self.assertTrue(json.loads(cp.stdout)["conflicts"])

    def test_diff_fixtures(self):
        cp = _run(["diff", str(FIX / "snap_a.json"), str(FIX / "snap_b.json")])
        self.assertEqual(cp.returncode, 0, cp.stdout[:300])
        self.assertIn("summary", json.loads(cp.stdout))

    def test_who_owns_fixture(self):
        cp = _run(["who-owns", "8080", "--from", str(FIX / "snap_b.json")])
        out = json.loads(cp.stdout)
        self.assertIn("owners", out)
        self.assertIn(cp.returncode, (0, 2))

    def test_tree_format_text(self):
        cp = _run(["tree", "--from", str(FIX / "snap_a.json"),
                   "--format", "text"])
        self.assertEqual(cp.returncode, 0)
        self.assertTrue(cp.stdout.strip())
        self.assertNotEqual(cp.stdout.lstrip()[:1], "{")

    def test_malformed_from_schema_not_traceback(self):
        cp = _run(["tree", "--from", str(FIX / "malformed.json")])
        out = json.loads(cp.stdout)
        self.assertEqual(out["ok"], False)
        self.assertEqual(out["error_class"], "schema")
        self.assertEqual(cp.returncode, 1)
        self.assertNotIn("Traceback", cp.stderr)

    def test_loops_series_fixture(self):
        cp = _run(["loops", "--dir", str(FIX / "series")])
        out = json.loads(cp.stdout)
        self.assertIn("findings", out)
        self.assertIn(cp.returncode, (0, 2))


if __name__ == "__main__":
    unittest.main()
