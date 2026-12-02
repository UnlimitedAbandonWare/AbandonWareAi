#!/usr/bin/env python3
"""Offline unit tests for scripts/grok_devin20_planner.py (no repo writes)."""
import ast
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import grok_devin20_planner as gp  # noqa: E402
import devin_offload_cli as cli  # noqa: E402

DATE = "20990101"


def run_cli(argv):
    buf = io.StringIO()
    with redirect_stdout(buf):
        code = gp.main(argv)
    text = buf.getvalue().strip()
    return code, (json.loads(text) if text else None)


def worker(i=1, **over):
    w = {"slug": "w%02d-task" % i,
         "goal": "apply a focused scoped fix to the sample target file %d" % i,
         "paths": ["scripts/sample_%d.py" % i],
         "acceptance": ["python -B scripts/check_%d.py -> PASS" % i]}
    w.update(over)
    return w


def write_spec(td, workers, **meta):
    spec = Path(td) / "spec.json"
    spec.write_text(json.dumps(dict(meta, workers=workers), ensure_ascii=False),
                    encoding="utf-8")
    return str(spec)


class NormalizeTests(unittest.TestCase):
    def test_aliases_map_to_offload_shape(self):
        wk = gp.normalize_worker(
            {"id": "7", "desc": "fix the broken thing in this file now",
             "files": ["scripts/x.py"], "accept": ["cmd -> ok"]}, 0, DATE)
        self.assertEqual(wk["id"], "7")
        self.assertEqual(wk["task"]["goal"], "fix the broken thing in this file now")
        self.assertEqual(wk["task"]["acceptance"], ["cmd -> ok"])
        self.assertIn("scripts/x.py", wk["task"]["allowed_paths"])

    def test_defaults_slug_id_and_auto_ledger(self):
        wk = gp.normalize_worker(worker(3), 2, DATE)
        self.assertEqual(wk["id"], "03")
        self.assertEqual(wk["slug"], "w03-task")
        self.assertIn("data/agent-handoff/devin-%s-03-w03-task" % DATE,
                      wk["task"]["allowed_paths"])
        self.assertEqual(wk["issues"], [])

    def test_no_auto_ledger_and_read_only(self):
        wk = gp.normalize_worker(worker(1), 0, DATE, auto_ledger=False)
        self.assertNotIn("data/agent-handoff/", ",".join(wk["task"]["allowed_paths"]))
        ro = gp.normalize_worker(worker(1, access="read-only", paths=[]), 0, DATE)
        self.assertEqual(ro["norm"]["allowed_paths"], [])
        self.assertEqual(ro["issues"], [])

    def test_dag_fields_preserved(self):
        wk = gp.normalize_worker(
            worker(2, worker="w02-downstream", model="swe-2-1-max", priority="P0",
                   after=["w01-upstream"], on_failure="skip"), 1, DATE)
        self.assertEqual(wk["issues"], [])
        self.assertEqual(wk["norm"]["worker"], "w02-downstream")
        self.assertEqual(wk["norm"]["model"], "swe-2-1-max")
        self.assertEqual(wk["norm"]["after"], ["w01-upstream"])
        self.assertEqual(wk["norm"]["on_failure"], "skip")


class ValidateTests(unittest.TestCase):
    def test_clean_spec_ok(self):
        wks, issues, conflicts = gp.evaluate([worker(1), worker(2)], DATE)
        self.assertEqual((issues, conflicts), ([], []))
        self.assertEqual(len(wks), 2)

    def test_secret_like_and_rejected_paths(self):
        for bad in (".env", "sub/auth.json", "keys/priv.pem", "x/../../y"):
            _, issues, _ = gp.evaluate([worker(1, paths=[bad])], DATE)
            self.assertTrue(any("rejected" in x for x in issues), (bad, issues))

    def test_acceptance_count_guards(self):
        _, issues, _ = gp.evaluate([worker(1, acceptance=[])], DATE)
        self.assertTrue(any("acceptance" in x for x in issues))
        _, issues, _ = gp.evaluate(
            [worker(1, acceptance=["c%d" % i for i in range(9)])], DATE)
        self.assertTrue(any(">8" in x for x in issues))

    def test_fleet_cap_and_duplicate_ids_slugs(self):
        _, issues, _ = gp.evaluate([worker(i) for i in range(21)], DATE)
        self.assertTrue(any("fleet cap" in x for x in issues))
        _, issues, _ = gp.evaluate(
            [worker(1), worker(2, slug="w01-task")], DATE)
        self.assertTrue(any("duplicate slug" in x for x in issues))
        _, issues, _ = gp.evaluate(
            [worker(1, id="aa"), worker(2, id="aa")], DATE)
        self.assertTrue(any("duplicate id" in x for x in issues))

    def test_overlap_and_disjoint_scopes(self):
        _, issues, conf = gp.evaluate(
            [worker(1), worker(2, paths=["scripts/sample_1.py"])], DATE)
        self.assertEqual(issues, [])
        self.assertTrue(conf)
        self.assertEqual(conf[0]["reason"], "scope_overlap")
        _, issues, conf = gp.evaluate(
            [worker(1), worker(2, paths=["scripts/other.py", "docs/x.md"])], DATE)
        self.assertEqual((issues, conf), ([], []))

    def test_non_dict_worker_flagged_not_crash(self):
        _, issues, _ = gp.evaluate(["not-a-dict"], DATE)
        self.assertTrue(issues)


class CmdTests(unittest.TestCase):
    def test_validate_and_plan_roundtrip_into_offload(self):
        with tempfile.TemporaryDirectory() as td:
            spec = write_spec(td, [worker(1), worker(2)], date=DATE)
            code, out = run_cli(["validate", "--spec", spec])
            self.assertEqual(code, 0)
            self.assertTrue(out["ok"])
            self.assertEqual(out["date"], DATE)
            self.assertEqual(out["workerCount"], 2)
            plan = Path(td) / "plan.json"
            code, out = run_cli(["plan", "--spec", spec, "--out", str(plan)])
            self.assertEqual(code, 0)
            self.assertTrue(out["ok"])
            self.assertEqual(out["count"], 2)
            data = json.loads(plan.read_text(encoding="utf-8"))
            tasks, err = cli.load_tasks(type("A", (), {"plan": str(plan),
                                                       "task": [], "goal": None})())
            self.assertIsNone(err)
            norms, issues = [], []
            for t in tasks:
                n, p = cli.validate_task(t)
                norms.append(n)
                issues += p
            self.assertEqual(issues, [])
            self.assertEqual(cli.plan_conflicts(norms), [])

    def test_plan_fails_on_overlap_and_bad_spec(self):
        with tempfile.TemporaryDirectory() as td:
            spec = write_spec(td, [worker(1), worker(1)])
            code, out = run_cli(["plan", "--spec", spec])
            self.assertEqual(code, 1)
            self.assertEqual(out["reason"], "plan_validation_failed")
            code, out = run_cli(["plan", "--spec", str(Path(td) / "none.json")])
            self.assertEqual(code, 1)
            self.assertIn("spec_unreadable", out["reason"])

    def test_plan_inline_task(self):
        code, out = run_cli(
            ["plan", "--task", json.dumps(worker(1)), "--date", DATE])
        self.assertEqual(code, 0)
        self.assertEqual(out["count"], 1)


class RenderBriefsTests(unittest.TestCase):
    def test_writes_briefs_with_preset_and_anchors(self):
        with tempfile.TemporaryDirectory() as td:
            spec = write_spec(td, [worker(1), worker(2)], date=DATE)
            code, out = run_cli(["render-briefs", "--spec", spec, "--out-dir", td])
            self.assertEqual(code, 0)
            self.assertEqual(out["count"], 2)
            names = sorted(b["name"] for b in out["briefs"])
            self.assertEqual(names, ["PASTE_DEVIN_%s_01_w01-task.txt" % DATE,
                                     "PASTE_DEVIN_%s_02_w02-task.txt" % DATE])
            text = (Path(td) / names[0]).read_text(encoding="utf-8")
            head = gp.skill_preset().strip()
            self.assertTrue(text.startswith(head.split()[0]))
            for needle in (head, "# PASTE_DEVIN_%s_01_w01-task" % DATE,
                           "수정 허용:", "scripts/sample_1.py",
                           "data\\agent-handoff\\devin-%s-01-w01-task" % DATE,
                           "[SECRETS_NEVER]", "[GIT_LOCAL_FIRST]",
                           "## 작업 지침", "Acceptance:",
                           "- python -B scripts/check_1.py -> PASS",
                           "STATUS: DONE"):
                self.assertIn(needle, text)

    def test_dry_run_writes_nothing_and_overlap_fails(self):
        with tempfile.TemporaryDirectory() as td:
            spec = write_spec(td, [worker(1)], date=DATE)
            code, out = run_cli(["render-briefs", "--spec", spec,
                                 "--out-dir", td, "--dry-run"])
            self.assertEqual(code, 0)
            self.assertTrue(out["dryRun"])
            self.assertEqual(list(Path(td).glob("PASTE_DEVIN_*.txt")), [])
            spec = write_spec(td, [worker(1), worker(1)])
            code, out = run_cli(["render-briefs", "--spec", spec, "--out-dir", td])
            self.assertEqual(code, 1)
            self.assertEqual(out["reason"], "plan_validation_failed")


class SelfTestTests(unittest.TestCase):
    def test_self_test_ok_json(self):
        code, out = run_cli(["self-test", "--json"])
        self.assertEqual(code, 0)
        self.assertTrue(out["ok"])
        self.assertTrue(out["checks"])
        self.assertTrue(all(c["ok"] for c in out["checks"]),
                        [c for c in out["checks"] if not c["ok"]])


class SelfGuardTests(unittest.TestCase):
    def test_file_and_function_budgets(self):
        src = Path(__file__).resolve().parent / "grok_devin20_planner.py"
        text = src.read_text(encoding="utf-8")
        self.assertLessEqual(len(text.splitlines()), 500)
        tree = ast.parse(text)
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                self.assertLessEqual(node.end_lineno - node.lineno, 80,
                                     node.name)


if __name__ == "__main__":
    unittest.main()
