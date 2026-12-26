"""Offline contract tests for scripts/scoped_reload_router.py."""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent


def load_module(name: str, filename: str):
    spec = importlib.util.spec_from_file_location(name, HERE / filename)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class ScopedReloadRouterTests(unittest.TestCase):
    def setUp(self):
        self.mod = load_module("scoped_reload_router_under_test", "scoped_reload_router.py")

    def action(self, plan, action_id):
        matches = [item for item in plan["actions"] if item["id"] == action_id]
        self.assertEqual(len(matches), 1, plan["actions"])
        return matches[0]

    def test_lane_ids_match_devin_task_orchestrate_execution_lane(self):
        orchestrate = load_module("devin_task_orchestrate_for_router_test", "devin_task_orchestrate.py")
        samples = [
            "main/resources/static/js/chat.js",
            "frontend/src/app/page.jsx",
            "scripts/rationale_hub/hub_server.py",
            "scripts/test_stack_fit_guard.py",
            "scripts/chat_public_browser_verify.mjs",
            "main/java/com/example/lms/api/ChatApiController.java",
            "main/resources/application.yml",
            "project/src/main/java/Legacy.java",
        ]
        for sample in samples:
            with self.subTest(sample=sample):
                row = self.mod.classify_path(sample, ROOT)
                self.assertEqual(row.lane, orchestrate.execution_lane(Path(sample)))

    def test_classifier_impact_rules_for_runtime_owner_paths(self):
        cases = {
            "main/resources/static/js/chat.js": ("spring-static", "STATIC", "static-asset", "static-sync"),
            "frontend/src/app/page.jsx": ("next-dev", "NONE", "next-owner", "next-hmr"),
            "scripts/rationale_hub/hub_server.py": ("python-worker", "NONE", "python-worker-owner", "python-worker-restart"),
            "main/java/com/example/lms/Foo.java": ("spring", "SPRING", "java-ext", "spring-scoped-reload"),
            "main/resources/application-llm.yaml": ("spring", "SPRING", "config-ext", "spring-scoped-reload"),
            "project/src/main/java/Legacy.java": ("owner-review", "SPRING", "java-ext", "owner-review"),
        }
        for sample, expected in cases.items():
            with self.subTest(sample=sample):
                row = self.mod.classify_path(sample, ROOT)
                self.assertEqual((row.lane, row.impact, row.rule, row.decision), expected)

    def test_static_only_is_verify_or_sync_without_spring_restart(self):
        plan = self.mod.build_plan([
            "main/resources/static/assets/g2-display/js/app.js",
        ], root=ROOT, role="coordinator")
        self.assertEqual([item["id"] for item in plan["actions"]], ["static-sync-hmr-check"])
        action = self.action(plan, "static-sync-hmr-check")
        self.assertFalse(action["mutatesPort"])
        self.assertFalse(action["springRestart"])
        self.assertEqual(action["mode"], "static-sync-check")
        self.assertEqual(plan["restartServiceIds"], [])
        self.assertEqual(plan["staticLanes"], ["g2-display-static"])
        self.assertEqual(plan["tier"], "STATIC")

    def test_frontend_only_uses_next_hmr_and_zero_spring_restart(self):
        plan = self.mod.build_plan(["frontend/src/app/page.jsx"], root=ROOT, role="coordinator")
        self.assertEqual([item["id"] for item in plan["actions"]], ["next-hmr-check"])
        action = self.action(plan, "next-hmr-check")
        self.assertFalse(action["springRestart"])
        self.assertFalse(action["mutatesPort"])
        self.assertIn("zero Spring restart", action["verify"])
        self.assertEqual(plan["restartServiceIds"], [])
        self.assertEqual(plan["tier"], "NONE")

    def test_python_worker_routes_to_isolated_python_worker_ctl_restart(self):
        plan = self.mod.build_plan([
            "scripts/rationale_hub/hub_server.py",
        ], root=ROOT, role="coordinator")
        action = self.action(plan, "python-worker-isolated-restart")
        self.assertIn("scripts/python_worker_ctl.py", action["command"])
        self.assertIn("restart", action["command"])
        self.assertIn("--port", action["command"])
        self.assertIn("18310", action["command"])
        self.assertEqual(action["precheckCommand"][3], "status")
        self.assertEqual(action["runtimeIdentityRequired"], ["--pid", "--create-time"])
        self.assertEqual(action["ports"], [18310])
        self.assertTrue(action["mutatesPort"])
        self.assertEqual(plan["restartServiceIds"], [])
        self.assertIn("helperPresent", action)
        self.assertIn("mutationPolicy", action)

    def test_java_dev_uses_picker_then_vibe_chat_refresh_dev(self):
        java_path = "main/java/com/example/lms/api/ChatApiController.java"
        plan = self.mod.build_plan([java_path], root=ROOT, target="dev", role="coordinator")
        self.assertEqual(
            [item["id"] for item in plan["actions"]],
            ["java-scoped-test-picker", "vibe-chat-refresh-dev"],
        )
        picker = self.action(plan, "java-scoped-test-picker")
        refresh = self.action(plan, "vibe-chat-refresh-dev")
        self.assertIn("scripts/java_scoped_test_picker.py", picker["command"])
        self.assertIn("--target", picker["command"])
        self.assertIn(java_path, picker["command"])
        self.assertEqual(refresh["command"][:4], ["python", "-B", "scripts/vibe_chat_refresh.py", "build"])
        self.assertEqual(refresh["inputFrom"]["action"], "java-scoped-test-picker")
        self.assertEqual(refresh["ports"], [18190, 18191, 18192])
        self.assertEqual(plan["restartServiceIds"], ["meta-display-spring"])

    def test_java_main_uses_coordinator_only_chat_patch_verify_cycle(self):
        plan = self.mod.build_plan([
            "main/resources/application.properties",
        ], root=ROOT, target="main", role="coordinator")
        action = self.action(plan, "chat-patch-verify-cycle-main")
        self.assertTrue(action["coordinatorOnly"])
        self.assertIn("--target", action["command"])
        self.assertIn("main", action["command"])
        self.assertEqual(action["ports"], [18180, 18181, 18182])
        picker = self.action(plan, "java-scoped-test-picker")
        self.assertIn("main", picker["command"])

    def test_mixed_layers_are_deduped_and_ordered_minimally(self):
        plan = self.mod.build_plan([
            "frontend/src/app/page.jsx",
            "scripts/rationale_hub/hub_server.py",
            "main/resources/static/js/chat.js",
            "main/java/com/example/lms/service/ChatService.java",
        ], root=ROOT, target="dev", role="coordinator")
        self.assertEqual([item["id"] for item in plan["actions"]], [
            "java-scoped-test-picker",
            "python-worker-isolated-restart",
            "vibe-chat-refresh-dev",
            "static-sync-hmr-check",
            "next-hmr-check",
        ])
        self.assertEqual(
            sum(item["id"] == "vibe-chat-refresh-dev" for item in plan["actions"]), 1)
        self.assertEqual(self.action(plan, "static-sync-hmr-check")["mode"], "verify-after-spring-refresh")
        self.assertFalse(self.action(plan, "next-hmr-check")["springRestart"])
        self.assertEqual(plan["counts"]["portMutatingActions"], 2)

    def test_worker_port_mutations_are_denied_and_delegated(self):
        plan = self.mod.build_plan([
            "scripts/rationale_hub/hub_server.py",
            "main/java/com/example/lms/service/ChatService.java",
        ], root=ROOT, target="main", role="worker", worker_id="devin-test", dry_run=False)
        mutating = [item for item in plan["actions"] if item["mutatesPort"]]
        self.assertEqual(len(mutating), 2)
        for action in mutating:
            with self.subTest(action=action["id"]):
                self.assertEqual(action["execution"], "denied")
                self.assertEqual(action["denial"]["reason"], "worker-port-restart-guard")
                self.assertEqual(action["delegation"]["action"], "enqueue-verify")
                self.assertIn("scripts/central_exec_coordinator.py", action["delegation"]["command"])
        picker = self.action(plan, "java-scoped-test-picker")
        self.assertEqual(picker["execution"], "planned")
        self.assertEqual(plan["counts"]["deniedActions"], 2)

        calls = []

        def fake_runner(argv, cwd):
            calls.append(list(argv))
            if "scripts/java_scoped_test_picker.py" in argv:
                return {"exit": 0, "stdout": json.dumps({"selectedTests": []}), "stderr": ""}
            return {"exit": 0, "stdout": "{}", "stderr": ""}

        result = self.mod.execute_plan(plan, runner=fake_runner, root=ROOT)
        self.assertTrue(result["ok"], result)
        direct = [cmd for cmd in calls if "scripts/python_worker_ctl.py" in cmd
                  or "scripts/chat_patch_verify_cycle.py" in cmd]
        self.assertEqual(direct, [])
        delegated = [cmd for cmd in calls if "scripts/central_exec_coordinator.py" in cmd]
        self.assertEqual(len(delegated), 2)

    def test_dry_run_plan_executes_no_commands(self):
        plan = self.mod.build_plan([
            "main/java/com/example/lms/service/ChatService.java",
            "frontend/src/app/page.jsx",
        ], root=ROOT, role="coordinator", dry_run=True)

        def forbidden_runner(argv, cwd):
            raise AssertionError("dry-run executed a command")

        result = self.mod.execute_plan(plan, runner=forbidden_runner, root=ROOT)
        self.assertEqual(result["executedCount"], 0)
        self.assertEqual(result["skippedCount"], len(plan["actions"]))
        self.assertTrue(all(row["reason"] == "dry-run" for row in result["results"]))

    def test_apply_suffix_case_and_ignored_paths_follow_classifier_rules(self):
        apply_path = "main/resources/application-llm.yaml.0123456789abcdef0123456789abcdef.apply"
        row = self.mod.classify_path(apply_path, ROOT)
        self.assertEqual((row.lane, row.impact, row.decision), ("spring", "SPRING", "spring-scoped-reload"))
        upper = self.mod.classify_path("MAIN/JAVA/COM/EXAMPLE/FOO.JAVA", ROOT)
        self.assertEqual((upper.lane, upper.impact), ("spring", "SPRING"))
        ignored = self.mod.classify_path("build/generated/Foo.java", ROOT)
        self.assertEqual((ignored.status, ignored.rule), ("ignored", "ignored-segment"))
        plan = self.mod.build_plan(["build/generated/Foo.java"], root=ROOT)
        self.assertEqual(plan["actions"], [])

    def test_uncertain_spring_impact_outside_owned_lane_requires_owner_review(self):
        row = self.mod.classify_path("main/resources/data/schema.avro", ROOT)
        self.assertEqual((row.lane, row.impact, row.decision), ("owner-review", "SPRING", "owner-review"))
        plan = self.mod.build_plan(["main/resources/data/schema.avro"], root=ROOT)
        self.assertEqual(plan["tier"], "SPRING")
        self.assertEqual(plan["actions"], [])

    def test_execute_skips_dependent_refresh_when_test_selection_fails(self):
        plan = self.mod.build_plan([
            "main/java/com/example/lms/service/ChatService.java",
            "main/resources/static/js/chat.js",
        ], root=ROOT, target="dev", role="coordinator", dry_run=False)
        calls = []

        def failing_picker(argv, cwd):
            calls.append(list(argv))
            return {"exit": 1, "stdout": "", "stderr": "picker failed"}

        result = self.mod.execute_plan(plan, runner=failing_picker, root=ROOT)
        self.assertFalse(result["ok"])
        self.assertEqual(len(calls), 1)
        statuses = {row["action"]: row["status"] for row in result["results"]}
        self.assertEqual(statuses["java-scoped-test-picker"], "failed")
        self.assertEqual(statuses["vibe-chat-refresh-dev"], "skipped")
        self.assertEqual(statuses["static-sync-hmr-check"], "skipped")

    def test_main_cycle_cache_is_fresh_even_when_replaying_plan(self):
        plan = self.mod.build_plan(["main/java/com/example/lms/service/ChatService.java"],
                                   root=ROOT, target="main", role="coordinator", dry_run=False)
        caches = []
        def capture(argv, cwd):
            if "scripts/java_scoped_test_picker.py" in argv:
                return {"exit": 0, "stdout": '{"selectedTests":[{"fqcn":"x.Test"}]}'}
            self.assertIn("scripts/chat_patch_verify_cycle.py", argv)
            self.assertIn("--project-cache-dir", argv)
            cache = Path(argv[argv.index("--project-cache-dir") + 1])
            self.assertEqual(cache.parent, ROOT / "var/chat-vibe-refresh/project-caches")
            caches.append(cache)
            return {"exit": 0}
        for _ in range(2):
            self.assertTrue(self.mod.execute_plan(plan, runner=capture, root=ROOT)["ok"])
        self.assertEqual(len(set(caches)), 2)

    def test_outside_root_input_blocks_execution_hints(self):
        plan = self.mod.build_plan([
            "main/java/com/example/lms/Foo.java",
            "../outside/Foo.java",
        ], root=ROOT, role="coordinator")
        self.assertEqual(plan["scopeStatus"], "input-path-blocked")
        self.assertEqual(plan["actions"], [])
        self.assertEqual(plan["counts"]["invalid"], 1)

    def test_cli_outputs_dry_run_json(self):
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            code = self.mod.main(["frontend/src/app/page.jsx", "--dry-run"])
        self.assertEqual(code, 0)
        payload = json.loads(stdout.getvalue())
        self.assertTrue(payload["dryRun"])
        self.assertEqual(payload["actions"][0]["id"], "next-hmr-check")


if __name__ == "__main__":
    unittest.main()
