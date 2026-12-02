"""pex tree contract tests - fixture-only, no live process/network access."""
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
SPEC = importlib.util.spec_from_file_location("pex_tree", LANE / "tree.py")
tree_mod = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(tree_mod)


def _snap(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def _flat(node):
    """(pid, [child pids]) tuples for shape assertions."""
    return (node["pid"], [_flat(c) for c in node["children"]])


class BuildTreeTests(unittest.TestCase):
    def setUp(self):
        self.tree = tree_mod.build_tree(_snap("snap_a.json"))

    def test_orphan_missing_ppid(self):
        self.assertIn("3000@1762681300", self.tree["orphans"])
        root_pids = [r["pid"] for r in self.tree["roots"]]
        self.assertIn(3000, root_pids)

    def test_chain_explorer_pwsh_java(self):
        explorer = next(r for r in self.tree["roots"] if r["pid"] == 4)
        self.assertEqual(explorer["name"], "System")
        exp_child = _flat(explorer)
        # System(4) -> explorer(1000) -> pwsh(2000) -> java/node/python
        self.assertEqual(exp_child[0], 4)
        e1000 = explorer["children"][0]
        self.assertEqual(e1000["pid"], 1000)
        pwsh = e1000["children"][0]
        self.assertEqual(pwsh["pid"], 2000)
        self.assertEqual([c["pid"] for c in pwsh["children"]], [2100, 2200, 2300])

    def test_orphan_devin_keeps_cmd_child(self):
        devin = next(r for r in self.tree["roots"] if r["pid"] == 3000)
        self.assertEqual([c["pid"] for c in devin["children"]], [3100])

    def test_pid_reuse_parent_younger_than_child_is_orphan(self):
        snap = {"procs": [
            {"pid": 10, "ppid": 20, "uid": "10@200", "name": "new.exe",
             "create_time": 200.0},
            {"pid": 20, "ppid": 0, "uid": "20@300", "name": "reused.exe",
             "create_time": 300.0}]}
        t = tree_mod.build_tree(snap)
        self.assertIn("10@200", t["orphans"])
        self.assertEqual([r["pid"] for r in t["roots"]], [10, 20])
        self.assertEqual(t["roots"][1]["children"], [])

    def test_self_parent_is_orphan_not_infinite(self):
        snap = {"procs": [
            {"pid": 5, "ppid": 5, "uid": "5@1", "name": "loop.exe",
             "create_time": 1.0}]}
        t = tree_mod.build_tree(snap)
        self.assertEqual(t["orphans"], ["5@1"])
        self.assertEqual([r["pid"] for r in t["roots"]], [5])

    def test_two_node_cycle_terminates_and_surfaces(self):
        snap = {"procs": [
            {"pid": 6, "ppid": 7, "uid": "6@1", "name": "a.exe",
             "create_time": 1.0},
            {"pid": 7, "ppid": 6, "uid": "7@1", "name": "b.exe",
             "create_time": 1.0}]}
        t = tree_mod.build_tree(snap)
        self.assertEqual([r["pid"] for r in t["roots"]], [6])
        total = tree_mod.render_text(t)
        self.assertIn("6 a.exe", total)
        self.assertIn("7 b.exe", total)
        self.assertIn("6@1", t["orphans"])

    def test_non_dict_and_empty_snap(self):
        empty = {"roots": [], "orphans": []}
        self.assertEqual(tree_mod.build_tree(None), empty)
        self.assertEqual(tree_mod.build_tree({}), empty)
        self.assertEqual(tree_mod.render_text({}), "")


class AncestorsTests(unittest.TestCase):
    def test_snap_a_cmd_ancestor_is_orphan_devin(self):
        anc = tree_mod.ancestors(_snap("snap_a.json"), 3100)
        self.assertEqual([p["name"] for p in anc], ["devin.exe"])

    def test_snap_a_java_chain_parent_first(self):
        anc = tree_mod.ancestors(_snap("snap_a.json"), 2100)
        self.assertEqual([p["name"] for p in anc],
                         ["pwsh.exe", "explorer.exe", "System"])

    def test_missing_pid_and_bad_type(self):
        self.assertEqual(tree_mod.ancestors(_snap("snap_a.json"), 4242), [])
        self.assertEqual(tree_mod.ancestors(None, 1), [])
        self.assertEqual(tree_mod.ancestors(_snap("snap_a.json"), "x"), [])


class SubtreeTests(unittest.TestCase):
    def test_subtree_at_pwsh(self):
        st = tree_mod.subtree(_snap("snap_a.json"), 2000)
        self.assertEqual(len(st["roots"]), 1)
        self.assertEqual([c["pid"] for c in st["roots"][0]["children"]],
                         [2100, 2200, 2300])

    def test_subtree_missing_pid(self):
        self.assertEqual(tree_mod.subtree(_snap("snap_a.json"), 77),
                         {"roots": [], "orphans": []})


class RenderTests(unittest.TestCase):
    def test_deterministic_twice(self):
        t = tree_mod.build_tree(_snap("snap_a.json"))
        self.assertEqual(tree_mod.render_text(t), tree_mod.render_text(t))

    def test_line_format_and_branches(self):
        text = tree_mod.render_text(tree_mod.build_tree(_snap("snap_a.json")))
        self.assertIn("4 System 50MB [0%]", text)
        self.assertIn("\\- 1000 explorer.exe 150MB [0%]", text)
        self.assertIn("\\- 2300 python.exe 30MB [0%]", text)
        self.assertIn("2100 java.exe 1500MB [35%]", text)

    def test_max_depth_honored(self):
        t = tree_mod.build_tree(_snap("snap_a.json"))
        d1 = tree_mod.render_text(t, max_depth=1)
        self.assertEqual(len(d1.splitlines()), 2)  # System + devin roots only
        d2 = tree_mod.render_text(t, max_depth=2)
        self.assertIn("explorer.exe", d2)
        self.assertIn("cmd.exe", d2)
        self.assertNotIn("pwsh.exe", d2)
        self.assertNotIn("java.exe", d2)

    def test_null_metrics_no_fake_zero(self):
        snap = {"procs": [{"pid": 1, "ppid": None, "uid": "1@0",
                           "name": "x.exe", "create_time": None,
                           "rss_mb": None, "cpu_pct": None}]}
        line = tree_mod.render_text(tree_mod.build_tree(snap))
        self.assertIn("1 x.exe - [-]", line)


class FilterTests(unittest.TestCase):
    def test_name_keeps_match_and_ancestors(self):
        t = tree_mod.build_tree(_snap("snap_a.json"))
        f = tree_mod.filter_name(t, "java")
        text = tree_mod.render_text(f)
        self.assertIn("java.exe", text)
        self.assertIn("pwsh.exe", text)
        self.assertIn("explorer.exe", text)
        self.assertNotIn("node.exe", text)
        self.assertNotIn("devin.exe", text)

    def test_name_case_insensitive(self):
        t = tree_mod.build_tree(_snap("snap_a.json"))
        f = tree_mod.filter_name(t, "JAVA")
        self.assertIn("java.exe", tree_mod.render_text(f))


class CliTests(unittest.TestCase):
    def _run(self, *argv):
        return subprocess.run(
            [sys.executable, "-B", str(LANE / "tree.py"), *argv],
            capture_output=True, text=True, timeout=30, cwd=PEX)

    def test_help_exit_0(self):
        run = self._run("--help")
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("--from", run.stdout)

    def test_text_render_exit_0(self):
        run = self._run("--from", str(FIXTURES / "snap_a.json"))
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("2100 java.exe", run.stdout)

    def test_json_output(self):
        run = self._run("--from", str(FIXTURES / "snap_a.json"), "--json")
        self.assertEqual(run.returncode, 0, run.stderr)
        out = json.loads(run.stdout)
        self.assertIn("roots", out)
        self.assertIn("3000@1762681300", out["orphans"])

    def test_pid_subtree_and_missing(self):
        run = self._run("--from", str(FIXTURES / "snap_a.json"), "--pid", "3000")
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("devin.exe", run.stdout)
        self.assertNotIn("explorer.exe", run.stdout)
        run = self._run("--from", str(FIXTURES / "snap_a.json"), "--pid", "77")
        self.assertEqual(run.returncode, 2)

    def test_name_filter_cli(self):
        run = self._run("--from", str(FIXTURES / "snap_a.json"), "--name", "cmd")
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("cmd.exe", run.stdout)
        self.assertIn("devin.exe", run.stdout)
        self.assertNotIn("java.exe", run.stdout)

    def test_depth_cli(self):
        run = self._run("--from", str(FIXTURES / "snap_a.json"), "--depth", "1")
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertNotIn("explorer.exe", run.stdout)

    def test_malformed_schema_error_exit_0(self):
        run = self._run("--from", str(FIXTURES / "malformed.json"))
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertNotIn("Traceback", run.stderr)
        out = json.loads(run.stdout)
        self.assertEqual(out["error_class"], "schema")


if __name__ == "__main__":
    unittest.main()
