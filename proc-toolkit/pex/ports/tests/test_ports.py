"""pex ports contract tests - fixture-only, no live process/network access."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import unittest

LANE = Path(__file__).resolve().parents[1]
PEX = LANE.parent
FIXTURES = PEX / "_contract" / "fixtures"
SPEC = importlib.util.spec_from_file_location("pex_ports", LANE / "ports.py")
ports_mod = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(ports_mod)


def _snap(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


class PortsListTests(unittest.TestCase):
    def test_sorted_by_lport_then_pid(self):
        rows = ports_mod.ports(_snap("snap_b.json"))
        keys = [(r["lport"], r["pid"] if isinstance(r["pid"], int) else 0) for r in rows]
        self.assertEqual(keys, sorted(keys))
        on_18180 = [r["pid"] for r in rows if r["lport"] == 18180]
        self.assertEqual(on_18180, [2101, 2500])

    def test_listen_only_filters_established(self):
        snap_a = _snap("snap_a.json")
        all_rows = ports_mod.ports(snap_a)
        listen_rows = ports_mod.ports(snap_a, listen_only=True)
        self.assertTrue(any(r["state"] == "ESTABLISHED" for r in all_rows))
        self.assertTrue(all(r["state"] == "LISTEN" for r in listen_rows))
        self.assertEqual(len(listen_rows), 3)
        self.assertEqual([r["lport"] for r in listen_rows], [5173, 8000, 18180])

    def test_row_fields_and_owner_names(self):
        rows = ports_mod.ports(_snap("snap_a.json"))
        java = next(r for r in rows if r["lport"] == 18180)
        self.assertEqual(java["pid"], 2100)
        self.assertEqual(java["name"], "java.exe")
        self.assertEqual(java["uid"], "2100@1762680600")
        for key in ("proto", "laddr", "state", "raddr", "rport"):
            self.assertIn(key, java)

    def test_null_and_zero_pid_owner_is_system_unknown(self):
        snap = {"procs": [], "conns": [
            {"pid": None, "proto": "tcp", "laddr": "0.0.0.0", "lport": 135,
             "raddr": None, "rport": None, "state": "LISTEN"},
            {"pid": 0, "proto": "tcp", "laddr": "0.0.0.0", "lport": 445,
             "raddr": None, "rport": None, "state": "LISTEN"},
            {"pid": 4242, "proto": "tcp", "laddr": "0.0.0.0", "lport": 9999,
             "raddr": None, "rport": None, "state": "LISTEN"}]}
        rows = ports_mod.ports(snap)
        self.assertEqual([r["name"] for r in rows],
                         ["System/unknown", "System/unknown", "unknown"])

    def test_non_dict_and_empty_snap(self):
        self.assertEqual(ports_mod.ports(None), [])
        self.assertEqual(ports_mod.ports({}), [])
        self.assertEqual(ports_mod.conflicts(None), [])


class WhoOwnsTests(unittest.TestCase):
    def test_java_18180_with_ancestors(self):
        result = ports_mod.who_owns(_snap("snap_a.json"), 18180)
        self.assertEqual(result["port"], 18180)
        self.assertEqual(result["state"], "LISTEN")
        self.assertEqual(len(result["owners"]), 1)
        owner = result["owners"][0]
        self.assertEqual(owner["pid"], 2100)
        self.assertEqual(owner["name"], "java.exe")
        self.assertEqual(owner["uid"], "2100@1762680600")
        self.assertEqual(owner["ancestors"], ["pwsh.exe", "explorer.exe"])
        self.assertIn("--server.port=18180", owner["cmdline"])

    def test_no_owner_gives_empty_list(self):
        result = ports_mod.who_owns(_snap("snap_a.json"), 9)
        self.assertEqual(result["owners"], [])

    def test_same_pid_listen_and_established_deduped(self):
        result = ports_mod.who_owns(_snap("snap_a.json"), 5173)
        self.assertEqual(len(result["owners"]), 1)
        self.assertEqual(result["owners"][0]["name"], "node.exe")
        self.assertEqual(result["state"], "LISTEN")

    def test_conflict_port_has_two_owners_sorted(self):
        result = ports_mod.who_owns(_snap("snap_b.json"), 18180)
        self.assertEqual([o["pid"] for o in result["owners"]], [2101, 2500])

    def test_orphan_owner_has_no_ancestors(self):
        snap = {"procs": [
            {"pid": 3000, "ppid": 9999, "uid": "3000@1", "name": "devin.exe",
             "cmdline": ["devin.exe"]}], "conns": [
            {"pid": 3000, "proto": "tcp", "laddr": "127.0.0.1", "lport": 9090,
             "raddr": None, "rport": None, "state": "LISTEN"}]}
        result = ports_mod.who_owns(snap, 9090)
        self.assertEqual(result["owners"][0]["ancestors"], [])

    def test_bad_port_type_no_crash(self):
        self.assertEqual(ports_mod.who_owns(_snap("snap_a.json"), "x")["owners"], [])
        self.assertEqual(ports_mod.who_owns(None, 80)["owners"], [])


class ConflictsTests(unittest.TestCase):
    def test_snap_b_18180_conflict(self):
        self.assertEqual(ports_mod.conflicts(_snap("snap_b.json")), [18180])

    def test_snap_a_no_conflicts(self):
        self.assertEqual(ports_mod.conflicts(_snap("snap_a.json")), [])

    def test_same_pid_two_laddrs_not_a_conflict(self):
        snap = {"procs": [], "conns": [
            {"pid": 10, "proto": "tcp", "laddr": "0.0.0.0", "lport": 80,
             "raddr": None, "rport": None, "state": "LISTEN"},
            {"pid": 10, "proto": "tcp", "laddr": "127.0.0.1", "lport": 80,
             "raddr": None, "rport": None, "state": "LISTEN"}]}
        self.assertEqual(ports_mod.conflicts(snap), [])

    def test_established_same_lport_not_a_conflict(self):
        snap = {"procs": [], "conns": [
            {"pid": 10, "proto": "tcp", "laddr": "0.0.0.0", "lport": 80,
             "raddr": None, "rport": None, "state": "LISTEN"},
            {"pid": 20, "proto": "tcp", "laddr": "10.0.0.1", "lport": 80,
             "raddr": "10.0.0.2", "rport": 443, "state": "ESTABLISHED"}]}
        self.assertEqual(ports_mod.conflicts(snap), [])


class CliTests(unittest.TestCase):
    def _run(self, *argv):
        return subprocess.run(
            [sys.executable, "-B", str(LANE / "ports.py"), *argv],
            capture_output=True, text=True, timeout=30, cwd=PEX)

    def test_help_exit_0(self):
        run = self._run("--help")
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("--who-owns", run.stdout)

    def test_who_owns_found_exit_0(self):
        run = self._run("--from", str(FIXTURES / "snap_a.json"), "--who-owns", "18180")
        self.assertEqual(run.returncode, 0, run.stderr)
        out = json.loads(run.stdout)
        self.assertEqual(out["owners"][0]["pid"], 2100)
        self.assertEqual(out["owners"][0]["ancestors"], ["pwsh.exe", "explorer.exe"])

    def test_who_owns_none_exit_2(self):
        run = self._run("--from", str(FIXTURES / "snap_a.json"), "--who-owns", "9")
        self.assertEqual(run.returncode, 2)
        self.assertEqual(json.loads(run.stdout)["owners"], [])

    def test_conflicts_exit_2_when_nonempty(self):
        run = self._run("--from", str(FIXTURES / "snap_b.json"), "--conflicts")
        self.assertEqual(run.returncode, 2)
        self.assertEqual(json.loads(run.stdout), [18180])
        run = self._run("--from", str(FIXTURES / "snap_a.json"), "--conflicts")
        self.assertEqual(run.returncode, 0)
        self.assertEqual(json.loads(run.stdout), [])

    def test_listen_flag_filters(self):
        run = self._run("--from", str(FIXTURES / "snap_a.json"), "--listen")
        self.assertEqual(run.returncode, 0, run.stderr)
        rows = json.loads(run.stdout)
        self.assertTrue(all(r["state"] == "LISTEN" for r in rows))

    def test_malformed_snapshot_exit_nonzero_no_traceback(self):
        run = self._run("--from", str(FIXTURES / "malformed.json"))
        self.assertNotEqual(run.returncode, 0)
        self.assertNotIn("Traceback", run.stderr)


if __name__ == "__main__":
    unittest.main()
