"""pex diff contract tests - fixture-only (no live process access).

Fixtures come from _contract/fixtures (read-only). The lane module is loaded
by file path so tests also work when the package layout changes.
"""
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
SPEC = importlib.util.spec_from_file_location("pex_diff", LANE / "diff.py")
diffmod = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(diffmod)


def _snap(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


class FixtureDiffTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.a = _snap("snap_a.json")
        cls.b = _snap("snap_b.json")
        cls.d = diffmod.diff(cls.a, cls.b)

    def test_started_exited_uids(self):
        self.assertEqual({p["pid"] for p in self.d["started"]},
                         {2101, 2400, 2500})
        self.assertEqual({p["pid"] for p in self.d["exited"]}, {2100, 2300})
        self.assertEqual({p["uid"] for p in self.d["started"]},
                         {"2101@1762681860", "2400@1762681890",
                          "2500@1762681900"})
        self.assertEqual({p["uid"] for p in self.d["exited"]},
                         {"2100@1762680600", "2300@1762681200"})

    def test_changed_node_2200_rss(self):
        self.assertEqual(len(self.d["changed"]), 1)
        c = self.d["changed"][0]
        self.assertEqual(c["uid"], "2200@1762680900")
        self.assertEqual(c["name"], "node.exe")
        self.assertEqual(c["field"], "rss_mb")
        self.assertEqual(c["old"], 300.0)
        self.assertEqual(c["new"], 700.0)

    def test_ports_default_listen_only(self):
        opened = {(c["pid"], c["lport"]) for c in self.d["ports_opened"]}
        closed = {(c["pid"], c["lport"]) for c in self.d["ports_closed"]}
        self.assertEqual(opened, {(2400, 8080), (2101, 18180), (2500, 18180)})
        self.assertEqual(closed, {(2100, 18180), (2300, 8000)})

    def test_ports_all_conns_includes_established(self):
        d = diffmod.diff(self.a, self.b, all_conns=True)
        self.assertEqual(len(d["ports_opened"]), 3)
        closed = {(c["pid"], c["lport"], c["state"])
                  for c in d["ports_closed"]}
        self.assertIn((2200, 5173, "ESTABLISHED"), closed)
        self.assertEqual(len(d["ports_closed"]), 3)

    def test_summary_exact(self):
        self.assertEqual(self.d["summary"], "+3 -2 ~1 ports +3 -2")

    def test_self_diff_empty(self):
        d = diffmod.diff(self.a, self.a)
        for key in ("started", "exited", "changed",
                    "ports_opened", "ports_closed"):
            self.assertEqual(d[key], [], key)
        self.assertEqual(d["summary"], "+0 -0 ~0 ports +0 -0")

    def test_render_md(self):
        md = diffmod.render_md(self.d)
        self.assertIsInstance(md, str)
        self.assertIn("+3 -2 ~1 ports +3 -2", md)
        self.assertIn("2200@1762680900", md)
        self.assertIn("### Changed (1)", md)


class ThresholdTests(unittest.TestCase):
    def _snap(self, procs, conns=None):
        return {"schema": "pex.snapshot/1", "procs": procs,
                "conns": conns or []}

    def _proc(self, pid, **kw):
        p = {"pid": pid, "ppid": 1, "uid": "%d@1" % pid,
             "name": "n%d.exe" % pid, "status": "running",
             "cpu_pct": 0.0, "rss_mb": 10.0, "threads": 8, "handles": 200}
        p.update(kw)
        return p

    def test_cpu_and_rss_deltas(self):
        a = self._snap([self._proc(1, cpu_pct=10.0),
                        self._proc(2, cpu_pct=10.0),
                        self._proc(3, rss_mb=100.0),
                        self._proc(4, rss_mb=100.0)])
        b = self._snap([self._proc(1, cpu_pct=35.0),   # +25 > 20 -> changed
                        self._proc(2, cpu_pct=25.0),   # +15 < 20 -> same
                        self._proc(3, rss_mb=350.0),   # +250 > 200 -> changed
                        self._proc(4, rss_mb=250.0)])  # +150 < 200 -> same
        got = {(c["pid"], c["field"]) for c in diffmod.diff(a, b)["changed"]}
        self.assertEqual(got, {(1, "cpu_pct"), (3, "rss_mb")})

    def test_threads_handles_half_and_status(self):
        a = self._snap([self._proc(1, threads=100), self._proc(2, threads=100),
                        self._proc(3, handles=200),
                        self._proc(4, status="running")])
        b = self._snap([self._proc(1, threads=160),   # +60% -> changed
                        self._proc(2, threads=140),   # +40% -> same
                        self._proc(3, handles=90),    # -55% -> changed
                        self._proc(4, status="sleeping")])
        got = {(c["pid"], c["field"]) for c in diffmod.diff(a, b)["changed"]}
        self.assertEqual(got, {(1, "threads"), (3, "handles"), (4, "status")})

    def test_one_sided_null_counts_as_change(self):
        a = self._snap([self._proc(1, cpu_pct=None, rss_mb=None)])
        b = self._snap([self._proc(1, cpu_pct=5.0, rss_mb=None)])
        fields = [c["field"] for c in diffmod.diff(a, b)["changed"]]
        self.assertEqual(fields, ["cpu_pct"])

    def test_restart_same_pid_new_uid_is_start_plus_exit(self):
        a = self._snap([self._proc(7, uid="7@100")])
        b = self._snap([self._proc(7, uid="7@200")])
        d = diffmod.diff(a, b)
        self.assertEqual([p["uid"] for p in d["exited"]], ["7@100"])
        self.assertEqual([p["uid"] for p in d["started"]], ["7@200"])
        self.assertEqual(d["changed"], [])

    def test_non_dict_snapshots_do_not_crash(self):
        d = diffmod.diff(None, {"schema": "pex.snapshot/1", "procs": []})
        self.assertEqual(d["summary"], "+0 -0 ~0 ports +0 -0")


class CliTests(unittest.TestCase):
    def _run(self, *args):
        return subprocess.run(
            [sys.executable, "-B", str(LANE / "diff.py"), *args],
            capture_output=True, text=True, timeout=30, cwd=PEX)

    def test_help_exit_0(self):
        run = self._run("--help")
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("--md", run.stdout)

    def test_cli_json_summary(self):
        run = self._run(str(FIXTURES / "snap_a.json"),
                        str(FIXTURES / "snap_b.json"))
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(json.loads(run.stdout)["summary"],
                         "+3 -2 ~1 ports +3 -2")

    def test_cli_md(self):
        run = self._run(str(FIXTURES / "snap_a.json"),
                        str(FIXTURES / "snap_b.json"), "--md")
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("### Changed (1)", run.stdout)

    def test_cli_malformed_exit_2(self):
        run = self._run(str(FIXTURES / "malformed.json"),
                        str(FIXTURES / "snap_b.json"))
        self.assertEqual(run.returncode, 2)
        self.assertIn("schema", run.stderr)

    def test_cli_missing_file_exit_1(self):
        run = self._run(str(FIXTURES / "no_such_file.json"),
                        str(FIXTURES / "snap_b.json"))
        self.assertEqual(run.returncode, 1)


if __name__ == "__main__":
    unittest.main()
