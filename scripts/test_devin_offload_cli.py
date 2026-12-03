#!/usr/bin/env python3
"""Offline unit tests for scripts/devin_offload_cli.py (devin_sub subprocess mocked)."""
import ast
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import devin_offload_cli as cli  # noqa: E402

RID_A = "20261125-173130-task-one-abcdef"
RID_B = "20261125-173131-task-two-123456"
VALID = {"title": "fix-flaky-sync", "access": "edit",
         "goal": "fix the flaky sync test in scripts/foo.py now",
         "allowed_paths": ["scripts/foo.py"],
         "acceptance": ["python -B scripts/foo_test.py -> PASS"],
         "context": ""}


def run_cli(argv):
    buf = io.StringIO()
    with redirect_stdout(buf):
        code = cli.main(argv)
    text = buf.getvalue().strip()
    return code, (json.loads(text) if text else None)


class NormPathTests(unittest.TestCase):
    def test_accepts_repo_relative(self):
        self.assertEqual(cli.norm_path("scripts/a.py"), ("scripts/a.py", ""))
        self.assertEqual(cli.norm_path(" scripts\\dir\\b.py "),
                         ("scripts/dir/b.py", ""))

    def test_rejects_traversal_git_and_secrets(self):
        for bad in ("../x.py", "a/../../b.py", ".git", ".git/config",
                    "scripts/.git/x", ".env", "sub/.env.local", "auth.json",
                    "x/token_store.py", "keys/priv.pem", "x/creds.jks"):
            n, why = cli.norm_path(bad)
            self.assertIsNone(n, bad)
            self.assertTrue(why, bad)

    def test_absolute_paths(self):
        inside = r"C:\AbandonWare\demo-1\demo-1\src\scripts\a.py"
        self.assertEqual(cli.norm_path(inside), ("scripts/a.py", ""))
        n, why = cli.norm_path(r"C:\other\x.py")
        self.assertIsNone(n)
        self.assertIn("outside_repo", why)


class ValidateTaskTests(unittest.TestCase):
    def test_valid_edit_task(self):
        norm, issues = cli.validate_task(VALID)
        self.assertEqual(issues, [])
        self.assertEqual(norm["access"], "edit")
        self.assertEqual(norm["allowed_paths"], ["scripts/foo.py"])

    def test_native_only_contract_survives_normalization_and_argv(self):
        norm, issues = cli.validate_task(dict(VALID, requireNativeDevin=True))
        self.assertFalse(issues)
        self.assertIn("--require-native-devin", cli._delegate_argv(norm))
        ordinary, _ = cli.validate_task(VALID)
        self.assertNotIn("--require-native-devin", cli._delegate_argv(ordinary))
        _, invalid = cli.validate_task(dict(VALID, requireNativeDevin="true"))
        self.assertIn("requireNativeDevin must be a boolean", invalid)

    def test_guard_failures(self):
        cases = [
            (dict(VALID, goal="short"), "goal too short"),
            (dict(VALID, acceptance=[]), "acceptance"),
            (dict(VALID, acceptance=["c%d" % i for i in range(9)]), ">8"),
            (dict(VALID, allowed_paths=[]), "allowed_paths"),
            (dict(VALID, allowed_paths=[".env"]), "rejected"),
            (dict(VALID, goal="use key " + "sk-" + "a" * 20 + " in it"),
             "secret-like"),
        ]
        for task, needle in cases:
            _, issues = cli.validate_task(task)
            self.assertTrue(any(needle in i for i in issues),
                            "expected %r in %s" % (needle, issues))

    def test_read_only_needs_no_paths(self):
        norm, issues = cli.validate_task(
            dict(VALID, access="read-only", allowed_paths=[]))
        self.assertEqual(issues, [])
        self.assertEqual(norm["allowed_paths"], [])


class DisjointTests(unittest.TestCase):
    def _norm(self, paths, access="edit", title="t"):
        n, issues = cli.validate_task(dict(VALID, title=title, access=access,
                                           allowed_paths=paths))
        self.assertEqual(issues, [])
        return n

    def test_exact_and_contained_overlap(self):
        a = self._norm(["scripts/same.py"], title="a")
        b = self._norm(["scripts/same.py"], title="b")
        self.assertTrue(cli.plan_conflicts([a, b]))
        c = self._norm(["scripts"], title="c")
        d = self._norm(["scripts/nested/x.py"], title="d")
        conf = cli.plan_conflicts([c, d])
        self.assertEqual(conf[0]["reason"], "scope_overlap")
        self.assertEqual(conf[0]["indexes"], [0, 1])

    def test_disjoint_and_boundary_prefix(self):
        a = self._norm(["scripts/a.py"], title="a")
        b = self._norm(["scripts/b.py", "docs/x.md"], title="b")
        self.assertEqual(cli.plan_conflicts([a, b]), [])
        c = self._norm(["scripts/foo.py"], title="c")
        d = self._norm(["scripts/foo.py.bak"], title="d")
        self.assertEqual(cli.plan_conflicts([c, d]), [])

    def test_read_only_never_conflicts(self):
        a = self._norm(["scripts/a.py"], title="a")
        ro = self._norm([], access="read-only", title="ro")
        self.assertEqual(cli.plan_conflicts([a, ro]), [])


class PlanCheckCmdTests(unittest.TestCase):
    def test_plan_file_and_single_spec(self):
        with tempfile.TemporaryDirectory() as td:
            plan = Path(td) / "plan.json"
            plan.write_text(json.dumps({"tasks": [
                dict(VALID, title="one", allowed_paths=["scripts/a.py"]),
                dict(VALID, title="two", goal="repair the parser in scripts/b.py",
                     allowed_paths=["scripts/b.py"])]}),
                encoding="utf-8")
            code, out = run_cli(["plan-check", "--plan", str(plan)])
            self.assertEqual(code, 0)
            self.assertTrue(out["ok"])
            code, out = run_cli(["plan-check", "--plan", str(plan), "--dry-run"])
            self.assertEqual(code, 0)
            self.assertIn("--dry-run", out["delegate_argv"][0])
        code, out = run_cli(["plan-check", "--goal", VALID["goal"],
                             "--accept", "cmd -> ok", "--allow", "scripts/z.py"])
        self.assertEqual(code, 0)
        self.assertTrue(out["ok"])

    def test_three_tasks_and_exact_utf8_context_limit(self):
        context = "\U0001f642" * 1024
        tasks = [dict(VALID, goal=f"check parser behavior in fixture {i}",
                      allowed_paths=[f"scripts/fixture_{i}.py"], context=context)
                 for i in range(3)]
        task_args = [arg for task in tasks for arg in ("--task", json.dumps(task))]
        code, out = run_cli(["plan-check", "--dry-run", *task_args])
        self.assertEqual(code, 0)
        self.assertEqual(len(out["delegate_argv"]), 3)
        for argv in out["delegate_argv"]:
            self.assertEqual(argv[argv.index("--context") + 1], context)

    def test_invalid_plans_omit_argv_and_never_dispatch(self):
        second = dict(VALID, goal="repair the parser in scripts/b.py",
                      allowed_paths=["scripts/b.py"])
        duplicate_goal = "  " + VALID["goal"].upper().replace(" ", " \t ") + "  "
        cases = (
            ("at most 3 tasks", [dict(VALID, goal=f"check parser behavior in fixture {i}",
                                      allowed_paths=[f"scripts/fixture_{i}.py"])
                                 for i in range(4)]),
            ("duplicate goal", [VALID, dict(second, goal=duplicate_goal)]),
            ("4096 UTF-8 bytes", [VALID, dict(second, context="\U0001f642" * 1024 + "a")]),
            ("valid UTF-8", [VALID, dict(second, context="\ud800")]),
            ("task must be a JSON object", [VALID, []]),
            ("scope_overlap", [VALID, dict(second, allowed_paths=["scripts"])]),
        )
        for expected, tasks in cases:
            with self.subTest(expected=expected), mock.patch.object(
                cli, "run_devin_sub", return_value={"ok": True}
            ) as dispatch:
                task_args = [arg for task in tasks for arg in ("--task", json.dumps(task))]
                code, checked = run_cli(["plan-check", "--dry-run", *task_args])
                delegate_code, delegated = run_cli(["delegate", *task_args])
                self.assertEqual(code, 1)
                self.assertNotIn("delegate_argv", checked.keys())
                self.assertIn(expected, json.dumps(checked))
                self.assertEqual(delegate_code, 1)
                self.assertEqual(delegated["reason"], "plan_check_failed")
                self.assertNotIn("delegate_argv", delegated.keys())
                dispatch.assert_not_called()

    def test_conflict_and_invalid_plan_fail(self):
        with tempfile.TemporaryDirectory() as td:
            plan = Path(td) / "plan.json"
            plan.write_text(json.dumps({"tasks": [
                dict(VALID, title="one", allowed_paths=["scripts"]),
                dict(VALID, title="two", goal="repair the parser in scripts/a.py",
                     allowed_paths=["scripts/a.py"])]}),
                encoding="utf-8")
            code, out = run_cli(["plan-check", "--plan", str(plan)])
            self.assertEqual(code, 1)
            self.assertFalse(out["ok"])
            self.assertTrue(out["conflicts"])
            missing = Path(td) / "nope.json"
            code, out = run_cli(["plan-check", "--plan", str(missing)])
            self.assertEqual(code, 1)
            self.assertIn("plan_unreadable", out["reason"])


class DelegateCmdTests(unittest.TestCase):
    def test_dry_run_builds_delegate_argv(self):
        seen = []

        def fake(argv, devin_sub=None, timeout=180):
            seen.append(list(argv))
            return {"ok": True, "run_id": RID_A, "state": "DRY_OK"}

        with mock.patch.object(cli, "run_devin_sub", fake):
            code, out = run_cli(["delegate", "--goal", VALID["goal"],
                                 "--accept", VALID["acceptance"][0],
                                 "--allow", "scripts/foo.py", "--dry-run"])
        self.assertEqual(code, 0)
        self.assertTrue(out["dryRun"])
        argv = seen[0]
        self.assertEqual(argv[0], "delegate")
        for flag in ("--goal", "--accept", "--allow", "--dry-run"):
            self.assertIn(flag, argv)
        self.assertEqual(out["delegated"][0]["run_id"], RID_A)

    def test_invalid_and_conflicting_never_launch(self):
        called = []
        with mock.patch.object(cli, "run_devin_sub",
                               lambda *a, **k: called.append(a) or {"ok": True}):
            code, out = run_cli(["delegate", "--goal", VALID["goal"]])
            self.assertEqual(code, 1)
            self.assertEqual(out["reason"], "plan_check_failed")
            with tempfile.TemporaryDirectory() as td:
                plan = Path(td) / "p.json"
                plan.write_text(json.dumps({"tasks": [
                    dict(VALID, title="x", allowed_paths=["scripts/a.py"]),
                    dict(VALID, title="y", goal="repair the parser in scripts/a.py",
                         allowed_paths=["scripts/a.py"])]}),
                    encoding="utf-8")
                code, out = run_cli(["delegate", "--plan", str(plan)])
                self.assertEqual(code, 1)
                self.assertTrue(out["conflicts"])
        self.assertEqual(called, [])


class BatchStatusTests(unittest.TestCase):
    def _batch(self):
        return {"ok": True, "counts": {"requested": 2, "registered": 2,
                                       "terminal": 1, "accepted": 1},
                "runs": [{"run_id": RID_A, "state": "DONE", "terminal": True,
                          "accepted": True, "acceptanceStatus": "PASS",
                          "nativeStarted": True, "alternateStarted": False, "returned": True},
                         {"run_id": RID_B, "state": "RUNNING",
                          "terminal": False, "accepted": False,
                          "acceptanceStatus": "UNKNOWN"}]}

    def test_maps_ids_and_compacts(self):
        seen = []

        def fake(argv, devin_sub=None, timeout=180):
            seen.append(list(argv))
            return self._batch()

        with mock.patch.object(cli, "run_devin_sub", fake):
            code, out = run_cli(["batch-status", RID_A, "--run-id", RID_B])
        self.assertEqual(code, 0)
        self.assertEqual(seen[0], ["status", "--run-id", RID_A,
                                   "--run-id", RID_B])
        self.assertEqual(len(out["runs"]), 2)
        self.assertFalse(out["allTerminal"])

    def test_invalid_id_rejected_without_call(self):
        with mock.patch.object(cli, "run_devin_sub",
                               lambda *a, **k: self.fail("must not call")):
            code, out = run_cli(["batch-status", "not a run id!"])
        self.assertEqual(code, 1)
        self.assertEqual(out["reason"], "invalid_run_id")

    def test_watch_stops_when_terminal(self):
        def fake(argv, devin_sub=None, timeout=180):
            b = self._batch()
            b["runs"][1].update(state="DONE", terminal=True)
            return b

        with mock.patch.object(cli, "run_devin_sub", fake):
            code, out = run_cli(["batch-status", RID_A, RID_B,
                                 "--watch", "--timeout", "30"])
        self.assertEqual(code, 0)
        self.assertTrue(out["allTerminal"])


class CollectResultsTests(unittest.TestCase):
    def _result(self, rid, accepted, state="DONE", status="DONE"):
        return {"ok": True, "run_id": rid, "state": state, "accepted": accepted,
                "acceptanceStatus": "PASS" if accepted else "FAIL",
                "result_json": {"status": status}, "verifies": [{}]}

    def test_aggregate_and_out_file(self):
        replies = {RID_A: self._result(RID_A, True),
                   RID_B: self._result(RID_B, False)}
        with mock.patch.object(cli, "run_devin_sub",
                               lambda argv, devin_sub=None, timeout=180:
                               replies[argv[1]]):
            with tempfile.TemporaryDirectory() as td:
                out_f = Path(td) / "agg.json"
                code, out = run_cli(["collect-results", RID_A, RID_B,
                                     "--out", str(out_f)])
                self.assertEqual(code, 0)
                self.assertFalse(out["allAccepted"])
                self.assertEqual(json.loads(out_f.read_text(
                    encoding="utf-8"))["runs"][1]["status"], "DONE")

    def test_require_flags_drive_exit_code(self):
        replies = {RID_A: self._result(RID_A, False, state="RUNNING")}
        with mock.patch.object(cli, "run_devin_sub",
                               lambda argv, devin_sub=None, timeout=180:
                               replies[argv[1]]):
            code, _ = run_cli(["collect-results", RID_A, "--require-accepted"])
            self.assertEqual(code, 1)
            code, _ = run_cli(["collect-results", RID_A, "--require-terminal"])
            self.assertEqual(code, 1)


def norm_of(paths, title="t", **kw):
    task = dict(VALID, title=title, allowed_paths=paths, **kw)
    n, issues = cli.validate_task(task)
    assert issues == [], issues
    return n


class IndirectConflictTests(unittest.TestCase):
    def test_shared_resource_pairwise(self):
        a = norm_of(["build.gradle.kts"], title="a")
        b = norm_of(["app/build.gradle.kts"], title="b")
        conf = cli.plan_conflicts([a, b])
        self.assertEqual(len(conf), 1)
        self.assertEqual(conf[0]["reason"], "shared_resource")
        self.assertIn("gradle", conf[0]["resource"])
        c = norm_of(["configs/a.yaml"], title="c")
        d = norm_of(["configs/b.yaml"], title="d")
        conf = cli.plan_conflicts([c, d])
        self.assertEqual(conf[0]["reason"], "shared_resource")
        self.assertIn("configs", conf[0]["resource"])
        e = norm_of(["gradle/libs.versions.toml"], title="e")
        f = norm_of(["settings.gradle.kts"], title="f")
        conf = cli.plan_conflicts([e, f])
        self.assertEqual(conf[0]["reason"], "shared_resource")

    def test_shared_resource_needs_two_editors(self):
        a = norm_of(["build.gradle.kts"], title="a")
        ro = norm_of([], title="ro", access="read-only")
        self.assertEqual(cli.plan_conflicts([a, ro]), [])

    def test_scope_overlap_wins_over_shared(self):
        a = norm_of(["build.gradle.kts"], title="a")
        b = norm_of(["build.gradle.kts"], title="b")
        conf = cli.plan_conflicts([a, b])
        self.assertEqual(len(conf), 1)
        self.assertEqual(conf[0]["reason"], "scope_overlap")

    def test_disjoint_unshared_still_clean(self):
        a = norm_of(["scripts/a.py"], title="a")
        b = norm_of(["scripts/b.py"], title="b")
        self.assertEqual(cli.plan_conflicts([a, b]), [])

    def test_protected_path_single_task(self):
        for path in ("main/java/com/example/lms/api/ChatApiController.java",
                     "main/java/com/example/lms/service/chat/SessionStore.java",
                     "main/java/com/example/lms/service/chatworkflow.java",
                     "main/resources/static/js/chat.js",
                     "main/resources/templates/chat-ui.html",
                     "scripts/central_exec_coordinator.py",
                     "var/central-coord/claims/x.json",
                     "run/g2-runtime/manage.py",
                     "scripts/*", "*"):
            n = norm_of([path], title=path)
            conf = cli.plan_conflicts([n])
            self.assertTrue(conf, path)
            self.assertEqual(conf[0]["reason"], "protected_path", path)

    def test_protected_ancestor_claim(self):
        for path in ("main/java/com/example/lms/api",
                     "main/java/com/example/lms/service",
                     "main/resources/static", "scripts", "var",
                     "main/resources/templates"):
            n = norm_of([path], title=path)
            conf = cli.plan_conflicts([n])
            self.assertTrue(conf, path)
            self.assertEqual(conf[0]["reason"], "protected_path", path)

    def test_protected_bypasses_and_non_chat(self):
        n = norm_of(["main/java/com/example/lms/api/ChatApiController.java"],
                    allow_protected=True)
        self.assertTrue(n["allow_protected"])
        self.assertEqual(cli.plan_conflicts([n]), [])
        for path in ("main/java/com/example/lms/service/rag/WebSearchRetriever.java",
                     "main/resources/application.yml",
                     "main/resources/templates/other.html",
                     "main/java/com/example/lms/api/HealthController.java"):
            n = norm_of([path], title=path)
            self.assertEqual(cli.plan_conflicts([n]), [], path)


class LeaseConflictTests(unittest.TestCase):
    def _who(self):
        return {"leases": [{"status": "active",
                            "targetPaths": ["scripts/leased.py"]},
                           {"status": "expired",
                            "targetPaths": ["docs/old.md"]}],
                "claims": [{"released": False,
                            "targets": ["scripts/claimed.py"],
                            "reservePaths": ["data/x.json"]},
                           {"released": True, "targets": ["scripts/free.py"]}],
                "activeJournals": [{"plannedScope": ["main/java/x/Y.java"]}]}

    def test_active_lease_overlap(self):
        norms = [norm_of(["scripts/leased.py"], "a"),
                 norm_of(["scripts/claimed.py"], "b"),
                 norm_of(["docs/old.md"], "c"),
                 norm_of(["data/x.json"], "d"),
                 norm_of(["main/java/x/Y.java"], "e"),
                 norm_of(["scripts/free.py"], "f"),
                 norm_of([], "ro", access="read-only")]
        conf = cli.lease_conflicts(norms, runner=lambda: self._who())
        paths = sorted(c["path"] for c in conf)
        self.assertEqual(paths, ["data/x.json", "docs/old.md",
                                 "main/java/x/Y.java", "scripts/claimed.py",
                                 "scripts/leased.py"])
        self.assertTrue(all(c["reason"] == "active_lease" for c in conf))

    def test_fail_soft(self):
        n = norm_of(["scripts/a.py"], "a")
        self.assertEqual(cli.lease_conflicts([n], runner=lambda: {}), [])

        def boom():
            raise OSError("lease tool missing")
        self.assertEqual(cli.lease_conflicts([n], runner=boom), [])
        self.assertEqual(cli.lease_conflicts([], runner=lambda: self._who()), [])

    def test_check_leases_flag_wiring(self):
        fake = [{"tasks": ["t"], "indexes": [0], "path": "scripts/a.py",
                 "reason": "active_lease"}]
        with mock.patch.object(cli, "lease_conflicts", return_value=fake) as lc:
            code, out = run_cli(["plan-check", "--goal", VALID["goal"],
                                 "--accept", "cmd -> ok", "--allow",
                                 "scripts/a.py", "--check-leases"])
            self.assertEqual(code, 1)
            self.assertEqual(out["conflicts"], fake)
            lc.assert_called_once()
        with mock.patch.object(cli, "lease_conflicts") as lc2:
            code, out = run_cli(["plan-check", "--goal", VALID["goal"],
                                 "--accept", "cmd -> ok", "--allow",
                                 "scripts/a.py"])
            self.assertEqual(code, 0)
            lc2.assert_not_called()


class SelfGuardTests(unittest.TestCase):
    def test_file_and_function_budgets(self):
        src = Path(__file__).resolve().parent / "devin_offload_cli.py"
        text = src.read_text(encoding="utf-8")
        self.assertLessEqual(len(text.splitlines()), 570)
        tree = ast.parse(text)
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                self.assertLessEqual(node.end_lineno - node.lineno, 60,
                                     node.name)


if __name__ == "__main__":
    unittest.main()
