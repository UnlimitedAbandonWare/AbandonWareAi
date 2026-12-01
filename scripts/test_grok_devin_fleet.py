#!/usr/bin/env python3
"""Offline unit tests for scripts/grok_devin_fleet.py (bridge subprocesses mocked)."""
import ast
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import grok_devin_fleet as fleet  # noqa: E402

RID_A = "20261125-205800-task-one-abcdef"
RID_B = "20261125-205801-task-two-123456"
VALID = {"title": "fix-flaky-sync", "access": "edit",
         "goal": "fix the flaky sync test in scripts/foo.py now",
         "allowed_paths": ["scripts/foo.py"],
         "acceptance": ["python -B scripts/foo_test.py -> PASS"],
         "context": ""}


def run_cli(argv):
    buf = io.StringIO()
    with redirect_stdout(buf):
        code = fleet.main(argv)
    text = buf.getvalue().strip()
    return code, (json.loads(text) if text else None)


class GuardTests(unittest.TestCase):
    def test_telegram_work_refused_without_flag(self):
        reason = fleet.launch_guard(cwd=fleet.TELEGRAM_WORK, env={})
        self.assertTrue(reason.startswith("telegram_work_dir"))
        sub = os.path.join(fleet.TELEGRAM_WORK, "nested", "dir")
        self.assertTrue(fleet.launch_guard(cwd=sub, env={}).startswith("telegram_work_dir"))

    def test_telegram_work_allowed_with_flag(self):
        self.assertEqual(fleet.launch_guard(cwd=fleet.TELEGRAM_WORK, env={},
                                            allow_telegram=True), "")

    def test_recursion_and_disable_refused(self):
        self.assertTrue(fleet.launch_guard(cwd="C:/x",
                                           env={"DEVIN_SUB_DEPTH": "1"}).startswith("recursion_guard"))
        self.assertTrue(fleet.launch_guard(cwd="C:/x",
                                           env={"DEVIN_SUB_DISABLE": "1"}).startswith("recursion_guard"))
        self.assertEqual(fleet.launch_guard(cwd="C:/x", env={}), "")

    def test_launch_refusal_reaches_cli(self):
        def boom(*a, **k):
            self.fail("tool must not be invoked")
        with mock.patch.dict(os.environ, {"DEVIN_SUB_DEPTH": "1"}), \
                mock.patch.object(fleet, "run_offload", boom):
            code, out = run_cli(["launch", "--goal", VALID["goal"],
                                 "--accept", VALID["acceptance"][0],
                                 "--allow", "scripts/foo.py"])
        self.assertEqual(code, 1)
        self.assertIn("recursion_guard", out["reason"])


class LaunchTests(unittest.TestCase):
    def test_dry_run_builds_delegate_argv(self):
        seen = []
        def fake(argv, timeout=180):
            seen.append(list(argv))
            return {"ok": True, "delegated": [{"title": "t", "ok": True,
                                               "run_id": RID_A, "state": "DRY_OK"}]}
        with mock.patch.object(fleet, "run_offload", fake):
            code, out = run_cli(["launch", "--goal", VALID["goal"],
                                 "--accept", VALID["acceptance"][0],
                                 "--allow", "scripts/foo.py", "--dry-run"])
        self.assertEqual(code, 0)
        self.assertEqual(seen[0][0], "delegate")
        self.assertIn("--dry-run", seen[0])
        self.assertIn("--task", seen[0])
        self.assertEqual(out["runIds"], [RID_A])
        self.assertEqual(out["fleetCap"], 1)

    def test_single_cap_and_plan_check(self):
        def boom(*a, **k):
            self.fail("delegate must not run")
        with mock.patch.object(fleet, "run_offload", boom):
            code, out = run_cli(["launch", "--goal", "short"])
            self.assertEqual(code, 1)
            self.assertEqual(out["reason"], "plan_check_failed")
            code, out = run_cli(["launch",
                                 "--task", json.dumps(VALID),
                                 "--task", json.dumps(dict(VALID, title="two",
                                                           allowed_paths=["scripts/b.py"]))])
            self.assertEqual(code, 1)
            self.assertIn("fleet_too_large", out["reason"])

    def test_telegram_work_uses_outside_job(self):
        seen = []
        def fake_outside(argv, timeout=300):
            seen.append(list(argv))
            return {"ok": True, "delegated": [{"run_id": RID_A, "ok": True}]}
        with mock.patch.object(fleet, "_in_telegram_work", lambda cwd=None: True), \
                mock.patch.object(fleet, "run_offload", lambda *a, **k: self.fail("plain path")), \
                mock.patch.object(fleet, "run_offload_outside_job", fake_outside):
            code, out = run_cli(["launch", "--goal", VALID["goal"],
                                 "--accept", VALID["acceptance"][0],
                                 "--allow", "scripts/foo.py", "--allow-telegram-work"])
        self.assertEqual(code, 0)
        self.assertTrue(out["outsideJob"])
        self.assertEqual(seen[0][0], "delegate")


class HierarchyTests(unittest.TestCase):
    KEY = "1234567890abcdef12345678"

    def dispatch(self, *tasks, dry=False):
        argv = ["orchestrate", "--session-key", self.KEY]
        if dry:
            argv.append("--dry-run")
        for task in tasks:
            argv.extend(["--task", json.dumps(task)])
        return run_cli(argv)

    def test_mixed_plan_keeps_light_work_local_and_binds_devin_session(self):
        local = dict(VALID, goal="List files that match the documented pattern.",
                     access="read-only", allowed_paths=[], difficulty="low", priority=3)
        design = dict(local, goal="Design the architecture for the coordinator.", difficulty="high",
                      priority=0, role="design")
        with mock.patch.object(fleet, "_route_sol", return_value={"ok": True, "route_id": "sol-fixture"}) as sol, \
                mock.patch.object(fleet, "run_offload", return_value={
                    "ok": True, "delegated": [{"run_id": RID_A, "state": "PENDING"}]}) as devin:
            code, out = self.dispatch(local, VALID, design)
        self.assertEqual(code, 0)
        self.assertEqual({row["lane"] for row in out["routes"]}, {"local", "sol", "devin"})
        self.assertEqual(out["runIds"], [RID_A])
        self.assertEqual(sol.call_args.args[1]["role"], "SOL 6.2 design and verification")
        delegated = json.loads(devin.call_args.args[0][2])
        self.assertEqual(delegated["orchestration_session"], self.KEY)
        self.assertEqual(delegated["model"], "swe-2-1-max")

    def test_validate_preserves_swe21_max_without_rewrite(self):
        norms, issues, conflicts = fleet._validate([dict(VALID, model="swe-2-1-max")])
        self.assertEqual((issues, conflicts), ([], []))
        self.assertEqual(norms[0]["model"], "swe-2-1-max")

    def test_dependent_review_waits_and_preview_calls_neither_transport(self):
        for goal in ("Cross-verify the final implementation against the receipt.",
                     "Independently verify the final implementation against the receipt.",
                     "Independently verify the architecture of the delivered changes.",
                     "수정 결과의 최종 독립 검증을 수행하고 결과를 보고"):
            review = dict(VALID, goal=goal, lane="sol", access="read-only", allowed_paths=[],
                          difficulty="high", priority=0)
            with self.subTest(goal=goal), mock.patch.object(fleet, "_route_sol") as sol, \
                    mock.patch.object(fleet, "run_offload") as devin:
                code, out = self.dispatch(review, VALID, dry=True)
                self.assertEqual(code, 0)
                self.assertEqual(out["routes"][0]["state"], "WAIT_DEVIN_RESULTS")
                sol.assert_not_called()
                devin.assert_not_called()

    def test_third_sol_is_held_and_unbound_session_is_refused(self):
        tasks = [dict(VALID, goal=f"Review architecture evidence group {i}.",
                      access="read-only", allowed_paths=[], lane="sol") for i in range(3)]
        with mock.patch.object(fleet, "_route_sol", return_value={"ok": True}) as sol:
            code, out = self.dispatch(*tasks)
        self.assertEqual(code, 0)
        self.assertEqual(sol.call_count, 2)
        self.assertEqual(out["routes"][2]["state"], "WAIT_SOL")
        code, out = run_cli(["orchestrate", "--dry-run"])
        self.assertEqual(code, 1)
        self.assertEqual(out["reason"], "grok_session_key_required")

    def test_telegram_work_refused_at_cli(self):
        with mock.patch.object(fleet, "_in_telegram_work", lambda cwd=None: True):
            code, out = run_cli(["launch", "--goal", VALID["goal"],
                                 "--accept", VALID["acceptance"][0],
                                 "--allow", "scripts/foo.py"])
        self.assertEqual(code, 1)
        self.assertIn("telegram_work_dir", out["reason"])


class Fleet20Tests(unittest.TestCase):
    def _plan(self, tasks):
        td = tempfile.TemporaryDirectory()
        plan = Path(td.name) / "plan.json"
        plan.write_text(json.dumps({"tasks": tasks}), encoding="utf-8")
        self.addCleanup(td.cleanup)
        return str(plan)

    def test_fleet_delegates_disjoint_tasks(self):
        tasks = [
            dict(VALID, goal=f"Inspect the named fleet work item {i}.",
                 title=f"w{i:02d}", allowed_paths=[f"scripts/w{i:02d}.py"])
            for i in range(7)
        ]
        plan = self._plan(tasks)
        sizes = []
        def fake(argv, timeout=180):
            batch = [json.loads(argv[i + 1]) for i, arg in enumerate(argv) if arg == "--task"]
            sizes.append(len(batch))
            return {"ok": True, "delegated": [
                {"title": t["title"], "ok": True, "run_id": RID_A} for t in batch]}
        with mock.patch.object(fleet, "run_offload", fake):
            code, out = run_cli(["fleet20", "--plan", plan])
        self.assertEqual(code, 0)
        self.assertEqual(sizes, [3, 3, 1])
        self.assertEqual(out["requested"], 7)
        self.assertEqual(out["fleetCap"], 20)
        self.assertEqual(len(out["runIds"]), 7)

    def test_over_twenty_and_conflicts_refused(self):
        def boom(*a, **k):
            self.fail("delegate must not run")
        with mock.patch.object(fleet, "run_offload", boom):
            tasks = [dict(VALID, title="w%02d" % i, allowed_paths=["scripts/w%02d.py" % i])
                     for i in range(21)]
            code, out = run_cli(["fleet20", "--plan", self._plan(tasks)])
            self.assertEqual(code, 1)
            self.assertIn("fleet_too_large", out["reason"])
            dup = [
                dict(VALID, goal=f"Inspect the named fleet work item {i}.",
                     title=f"w{i:02d}", allowed_paths=[f"scripts/w{i % 3:02d}.py"])
                for i in range(4)
            ]
            code, out = run_cli(["fleet20", "--plan", self._plan(dup)])
            self.assertEqual(code, 1)
            self.assertEqual(out["reason"], "plan_check_failed")
            self.assertTrue(out["conflicts"])


class StatusPulseTests(unittest.TestCase):
    def test_status_no_ids_uses_devin_sub(self):
        seen = []
        def fake(argv, timeout=180):
            seen.append(list(argv))
            return {"ok": True, "own_running": 2, "cap": 999, "runs": []}
        with mock.patch.object(fleet, "run_devin_sub", fake):
            code, out = run_cli(["status"])
        self.assertEqual(code, 0)
        self.assertEqual(seen[0], ["status"])
        self.assertEqual(out["cap"], 999)

    def test_status_ids_use_offload_batch(self):
        seen = []
        def fake(argv, timeout=180):
            seen.append(list(argv))
            return {"ok": True, "runs": []}
        with mock.patch.object(fleet, "run_offload", fake):
            code, out = run_cli(["status", RID_A, "--run-id", RID_B])
        self.assertEqual(code, 0)
        self.assertEqual(seen[0], ["batch-status", RID_A, RID_B])

    def test_pulse_condenses_states(self):
        reply = {"ok": True, "own_running": 1, "cap": 999, "runs": [
            {"run_id": RID_A, "state": "RUNNING", "accepted": False,
             "acceptanceStatus": "UNKNOWN", "verifies": ["RUNNING"]},
            {"run_id": RID_B, "state": "DONE", "accepted": True,
             "acceptanceStatus": "PASS", "verifies": ["DONE"]}]}
        with mock.patch.object(fleet, "run_devin_sub", lambda *a, **k: reply):
            code, out = run_cli(["pulse", "--json"])
        self.assertEqual(code, 0)
        self.assertEqual(out["states"], {"RUNNING": 1, "DONE": 1})
        self.assertEqual(out["verifyRunning"], 1)
        self.assertEqual(len(out["runs"]), 2)


class WaitCollectVerifyTests(unittest.TestCase):
    def test_wait_watches_until_terminal(self):
        seen = []
        def fake(argv, timeout=180):
            seen.append(list(argv))
            return {"ok": True, "allTerminal": True, "runs": []}
        with mock.patch.object(fleet, "run_offload", fake):
            code, out = run_cli(["wait", RID_A, "--timeout", "120", "--interval", "5"])
        self.assertEqual(code, 0)
        self.assertIn("--watch", seen[0])
        self.assertIn("120", seen[0])
        self.assertTrue(out["allTerminal"])

    def test_wait_nonterminal_exit_1_and_no_ids_usage(self):
        reply = {"ok": True, "allTerminal": False, "runs": []}
        with mock.patch.object(fleet, "run_offload", lambda *a, **k: reply):
            code, _ = run_cli(["wait", RID_A])
        self.assertEqual(code, 1)
        code, out = run_cli(["wait"])
        self.assertEqual(code, 2)
        self.assertIn("no run ids", out["reason"])

    def test_collect_forwards_flags(self):
        seen = []
        def fake(argv, timeout=180):
            seen.append(list(argv))
            return {"ok": True, "allAccepted": True, "runs": []}
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.object(fleet, "run_offload", fake):
                code, out = run_cli(["collect", RID_A, "--out",
                                     str(Path(td) / "o.json"), "--require-accepted"])
        self.assertEqual(code, 0)
        for flag in ("collect-results", "--require-accepted", "--out"):
            self.assertIn(flag, seen[0])

    def test_verify_batch_and_dry_run(self):
        seen = []
        def fake(argv, timeout=180):
            seen.append(list(argv))
            return {"ok": True, "count": 2, "results": []}
        with mock.patch.object(fleet, "run_devin_sub", fake):
            code, _ = run_cli(["verify", RID_A, "--run-id", RID_B, "-n", "3", "--dry-run"])
        self.assertEqual(code, 0)
        argv = seen[0]
        self.assertEqual(argv[0], "verify")
        self.assertIn("--run-id", argv)
        self.assertIn(RID_A, argv)
        self.assertIn(RID_B, argv)
        self.assertIn("-n", argv)
        self.assertIn("--dry-run", argv)

    def test_verify_recursion_refused(self):
        with mock.patch.dict(os.environ, {"DEVIN_SUB_DISABLE": "1"}), \
                mock.patch.object(fleet, "run_devin_sub",
                                  lambda *a, **k: self.fail("must not call")):
            code, out = run_cli(["verify", RID_A])
        self.assertEqual(code, 1)
        self.assertIn("recursion_guard", out["reason"])


class DryRunReadTests(unittest.TestCase):
    def test_read_commands_dry_run_never_invoke(self):
        def boom(*a, **k):
            self.fail("dry-run must not invoke tools")
        with mock.patch.object(fleet, "run_offload", boom), \
                mock.patch.object(fleet, "run_devin_sub", boom):
            for argv in (["status", "--dry-run"], ["status", RID_A, "--dry-run"],
                         ["pulse", "--dry-run"], ["wait", RID_A, "--dry-run"],
                         ["collect", RID_A, "--dry-run"]):
                code, out = run_cli(list(argv))
                self.assertEqual(code, 0, argv)
                self.assertTrue(out["dryRun"], argv)
                self.assertIn("argv", out, argv)


class SelfTestCmdTests(unittest.TestCase):
    def test_self_test_json_ok(self):
        code, out = run_cli(["self-test", "--json"])
        self.assertEqual(code, 0)
        self.assertTrue(out["ok"])
        names = {c["name"] for c in out["checks"]}
        for need in ("tool_devin_sub", "tool_offload", "tool_agy_devin",
                     "guard_telegram_refused", "guard_recursion",
                     "offload_validate_clean", "parse_fleet20"):
            self.assertIn(need, names)
        self.assertTrue(all(c["ok"] for c in out["checks"]))

    def test_no_command_is_usage(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = fleet.main([])
        self.assertEqual(code, 2)
        self.assertIn("usage", buf.getvalue().lower())


class SelfGuardTests(unittest.TestCase):
    def test_file_and_function_budgets(self):
        src = Path(__file__).resolve().parent / "grok_devin_fleet.py"
        text = src.read_text(encoding="utf-8")
        self.assertLessEqual(len(text.splitlines()), 650)
        tree = ast.parse(text)
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                self.assertLessEqual(node.end_lineno - node.lineno, 70, node.name)


if __name__ == "__main__":
    unittest.main()
