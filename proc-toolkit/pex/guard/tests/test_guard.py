"""pex guard contract tests.

Safety rule: tests NEVER signal a real process except a child python
process the test itself spawned (`python -c sleep`). Ledger/audit paths
are redirected to a temp dir via PEX_LEDGER / PEX_AUDIT.
"""
from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

LANE = Path(__file__).resolve().parents[1]
PEX = LANE.parent
SPEC = importlib.util.spec_from_file_location("pex_guard", LANE / "guard.py")
guard = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(guard)

SLEEP = "import time;time.sleep(60)"


def _spawn():
    return subprocess.Popen([sys.executable, "-c", SLEEP])


class GuardTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ledger = str(Path(self.tmp.name) / "ledger.json")
        self.audit = str(Path(self.tmp.name) / "audit.ndjson")
        self._env = dict(os.environ)
        self.addCleanup(self._restore_env)
        os.environ["PEX_LEDGER"] = self.ledger
        os.environ["PEX_AUDIT"] = self.audit
        os.environ["PEX_AGENT_ID"] = "pex-guard-test"
        self.kids = []
        self.addCleanup(self._kill_kids)

    def _restore_env(self):
        os.environ.clear()
        os.environ.update(self._env)

    def _kill_kids(self):
        for p in self.kids:
            try:
                p.kill()
            except Exception:
                pass

    def spawn(self):
        p = _spawn()
        self.kids.append(p)
        return p


class LedgerTests(GuardTestBase):
    def test_ledger_env_path_and_own_add(self):
        p = self.spawn()
        entry = guard.own_add(p.pid, note="t1")
        self.assertEqual(entry["pid"], p.pid)
        self.assertTrue(Path(self.ledger).is_file(),
                        "PEX_LEDGER temp path must hold the ledger")
        data = json.loads(Path(self.ledger).read_text(encoding="utf-8"))
        self.assertEqual(data["entries"][0]["uid"],
                         "%d@%d" % (p.pid, entry["create_time"]))
        self.assertEqual(data["entries"][0]["by"], "pex-guard-test")
        self.assertEqual(data["entries"][0]["note"], "t1")
        self.assertTrue(Path(self.audit).is_file())

    def test_own_add_dead_pid_refused(self):
        out = guard.own_add(2 ** 24 + 12345)
        self.assertFalse(out["ok"])
        self.assertEqual(out["reason"], "not-alive")


class CanKillTests(GuardTestBase):
    def test_unowned_pid_refused(self):
        p = self.spawn()
        ok, reason = guard.can_kill(None, p.pid)
        self.assertFalse(ok)
        self.assertEqual(reason, "not-owned")

    def test_owned_then_can_kill(self):
        p = self.spawn()
        guard.own_add(p.pid)
        ok, reason = guard.can_kill(None, p.pid)
        self.assertTrue(ok, reason)
        self.assertEqual(reason, "ok")

    def test_uid_mismatch_refused(self):
        p = self.spawn()
        guard.own_add(p.pid)
        data = json.loads(Path(self.ledger).read_text(encoding="utf-8"))
        data["entries"][0]["create_time"] += 9999
        data["entries"][0]["uid"] = "%d@%d" % (p.pid,
                                             data["entries"][0]["create_time"])
        Path(self.ledger).write_text(json.dumps(data), encoding="utf-8")
        ok, reason = guard.can_kill(None, p.pid)
        self.assertFalse(ok)
        self.assertEqual(reason, "uid-mismatch")

    def test_protected_name_refused_even_owned(self):
        snap = {"schema": "pex.snapshot/1", "procs": [
            {"pid": 4321, "ppid": 4, "uid": "4321@111",
             "name": "svchost.exe", "create_time": 111.0,
             "status": "running"}]}
        data = {"schema": "pex.guard-ledger/1", "entries": [
            {"pid": 4321, "uid": "4321@111", "create_time": 111.0,
             "name": "svchost.exe", "cmd_hash": "x", "by": "pex-guard-test",
             "at": "t"}]}
        Path(self.ledger).write_text(json.dumps(data), encoding="utf-8")
        ok, reason = guard.can_kill(snap, 4321)
        self.assertFalse(ok)
        self.assertEqual(reason, "protected")

    def test_self_and_ancestor_refused(self):
        ok, reason = guard.can_kill(None, os.getpid())
        self.assertFalse(ok)
        self.assertEqual(reason, "self-or-ancestor")
        ok, reason = guard.can_kill(None, os.getppid())
        self.assertFalse(ok)
        self.assertEqual(reason, "self-or-ancestor")

    def test_owner_mismatch_refused(self):
        p = self.spawn()
        guard.own_add(p.pid)  # by=pex-guard-test
        os.environ["PEX_AGENT_ID"] = "someone-else"
        ok, reason = guard.can_kill(None, p.pid)
        self.assertFalse(ok)
        self.assertEqual(reason, "owner-mismatch")
        os.environ.pop("PEX_AGENT_ID")  # unset caller id -> check skipped
        ok, reason = guard.can_kill(None, p.pid)
        self.assertTrue(ok, reason)


class KillTests(GuardTestBase):
    def test_dry_run_leaves_alive_execute_kills(self):
        p = self.spawn()
        guard.own_add(p.pid)
        plan = guard.kill(p.pid)  # dry-run default
        self.assertFalse(plan["execute"])
        self.assertEqual([t["pid"] for t in plan["targets"]], [p.pid])
        self.assertEqual(plan["refused"], [])
        self.assertIsNone(p.poll(), "dry-run must not signal")
        out = guard.kill(p.pid, execute=True)
        self.assertEqual(out["killed"], [p.pid])
        self.assertEqual(out["failed"], [])
        p.wait(timeout=10)
        self.assertIsNotNone(p.poll())

    def test_execute_unowned_refused_no_signal(self):
        p = self.spawn()
        out = guard.kill(p.pid, execute=True)
        self.assertEqual(out["targets"], [])
        self.assertEqual(out["refused"][0]["reason"], "not-owned")
        self.assertIsNone(p.poll(), "refused pid must never be signalled")

    def test_tree_unowned_descendant_refused(self):
        # parent spawns its own sleeping child, then sleeps
        parent = subprocess.Popen([sys.executable, "-c",
                                   "import subprocess,sys,time;"
                                   "subprocess.Popen([sys.executable,'-c',"
                                   "'import time;time.sleep(60)']);"
                                   "time.sleep(60)"])
        self.kids.append(parent)
        if guard.psutil is None:
            self.skipTest("psutil required for live tree")
        import time as _t
        for _ in range(100):
            kids = guard._descendants(None, parent.pid)
            if kids:
                break
            _t.sleep(0.05)
        guard.own_add(parent.pid)
        plan = guard.kill(parent.pid, tree=True)  # dry-run
        self.assertEqual([t["pid"] for t in plan["targets"]], [parent.pid])
        self.assertEqual({r["reason"] for r in plan["refused"]},
                         {"not-owned"})
        self.assertIsNone(parent.poll(), "dry-run must not signal")
        # uv python may exec a shim chain -> descendants can appear late;
        # own_add every not-owned refusal until the plan is clean.
        for _ in range(20):
            pending = [r["pid"] for r in plan["refused"]
                       if r["reason"] == "not-owned"]
            for cpid in pending:
                guard.own_add(cpid)
            _t.sleep(0.2)
            plan = guard.kill(parent.pid, tree=True)
            if not plan["refused"]:
                break
        self.assertEqual(plan["refused"], [])
        all_desc = set(guard._descendants(None, parent.pid))
        self.assertEqual({t["pid"] for t in plan["targets"]},
                         all_desc | {parent.pid})
        # deepest first: the root pid (depth 0) sorts last
        self.assertEqual(plan["targets"][-1]["pid"], parent.pid)
        self.assertGreaterEqual(plan["targets"][0]["depth"], 1)


class CliTests(GuardTestBase):
    def _run(self, *args):
        return subprocess.run([sys.executable, "-B",
                               str(LANE / "guard.py"), *args],
                              capture_output=True, text=True)

    def test_help_exit0(self):
        r = self._run("--help")
        self.assertEqual(r.returncode, 0)
        self.assertIn("own-add", r.stdout)

    def test_can_kill_unowned_exit2(self):
        p = self.spawn()
        r = self._run("can-kill", str(p.pid))
        self.assertEqual(r.returncode, 2)
        self.assertEqual(json.loads(r.stdout)["reason"], "not-owned")

    def test_own_add_list_kill_cli(self):
        p = self.spawn()
        r = self._run("own-add", str(p.pid), "--note", "cli")
        self.assertEqual(r.returncode, 0)
        r = self._run("own-list")
        self.assertEqual(r.returncode, 0)
        self.assertIn(p.pid, {e["pid"] for e in json.loads(r.stdout)})
        r = self._run("kill", str(p.pid))
        self.assertEqual(r.returncode, 0)
        plan = json.loads(r.stdout)
        self.assertFalse(plan["execute"])
        self.assertIsNone(p.poll())
        r = self._run("kill", str(p.pid), "--execute")
        self.assertEqual(r.returncode, 0)
        self.assertEqual(json.loads(r.stdout)["killed"], [p.pid])
        p.wait(timeout=10)


if __name__ == "__main__":
    unittest.main()
