"""Focused offline contract tests for java_scoped_test_picker."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import java_scoped_test_picker as picker


GATE_FQCNS = list(picker.GATE_TESTS)


def write(root, rel, text):
    path = Path(root) / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def java_source(package, class_name, body=""):
    return "package " + package + ";\n\nclass " + class_name + " {\n" + body + "\n}\n"


def make_fixture(root):
    root = Path(root)
    write(root, "build.gradle.kts", """
val gatewaySecurityTestSources = listOf(
    "com/example/lms/llm/LocalLlmGatewayHeadersTest.java",
)
val crossSubsystemContractTestSources = listOf(
    "com/example/lms/orchestration/StrategyConflictResolverTest.java",
)
""")
    write(root, "main/java/com/example/lms/service/ChatWorkflow.java",
          java_source("com.example.lms.service", "ChatWorkflow"))
    write(root, "main/java/com/example/lms/service/ChatService.java",
          java_source("com.example.lms.service", "ChatService"))
    write(root, "main/java/com/example/lms/orchestration/StrategyConflictResolver.java",
          java_source("com.example.lms.orchestration", "StrategyConflictResolver"))

    write(root, "src/test/java/com/example/lms/service/ChatWorkflowAlwaysSearchAndRescueTest.java",
          java_source("com.example.lms.service", "ChatWorkflowAlwaysSearchAndRescueTest",
                      "    ChatWorkflow workflow;"))
    write(root, "src/chatUiTest/java/com/example/lms/service/ChatWorkflowAgentVisibleDebugEvidenceFocusedTest.java",
          java_source("com.example.lms.service", "ChatWorkflowAgentVisibleDebugEvidenceFocusedTest",
                      "    ChatWorkflow workflow;"))
    write(root, "src/test/java/com/example/lms/service/ResponseCacheNamespaceTest.java",
          java_source("com.example.lms.service", "ResponseCacheNamespaceTest",
                      "    String key = ChatService.cacheKey(null);"))
    write(root, "src/test/java/com/example/lms/config/MetaDisplayConfigTest.java",
          java_source("com.example.lms.config", "MetaDisplayConfigTest",
                      "    String name = \"application-meta-display.yml\";"))
    write(root, "src/test/java/com/example/lms/orchestration/StrategyConflictResolverTest.java",
          java_source("com.example.lms.orchestration", "StrategyConflictResolverTest",
                      "    StrategyConflictResolver resolver;"))

    gate_bodies = {
        "src/test/java/com/example/lms/service/ChatWorkflowFinalVerificationReleaseGateTest.java":
            ("com.example.lms.service", "ChatWorkflowFinalVerificationReleaseGateTest"),
        "src/test/java/com/example/lms/service/FinalVerifierRuntimeContractTest.java":
            ("com.example.lms.service", "FinalVerifierRuntimeContractTest"),
        "src/test/java/com/example/lms/api/ChatApiMobileRestoreAndSearchFlagTest.java":
            ("com.example.lms.api", "ChatApiMobileRestoreAndSearchFlagTest"),
    }
    for rel, (package, class_name) in gate_bodies.items():
        write(root, rel, java_source(package, class_name))
    return root


class JavaScopedTestPickerTest(unittest.TestCase):

    def plan_for(self, root, paths, **kwargs):
        return picker.build_plan(Path(root), paths, **kwargs)

    def test_local_construction_survives_import_heavy_selector_limit(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_fixture(tmp)
            package = "com.example.lms.service.chat"
            write(root, "src/test/java/com/example/lms/service/chat/OwnershipTest.java",
                  java_source(package, "OwnershipTest", "Slots slots = new Slots();"))
            for i in range(12):
                name = f"Consumer{i}Test"
                write(root, f"src/test/java/com/example/lms/api/{name}.java",
                      f"package com.example.lms.api;\nimport {package}.Slots;\n"
                      f"class {name} {{ Slots a, b; Slots c, d; }}\n")
            plan = self.plan_for(root, ["main/java/com/example/lms/service/chat/Slots.java"])
            self.assertEqual(len(plan["selectedTests"]), 12)
            self.assertIn(package + ".OwnershipTest", plan["commands"][0]["selectors"])

    def test_java_input_selects_direct_tests_and_groups_by_source_set(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_fixture(tmp)
            plan = self.plan_for(
                root,
                ["main/java/com/example/lms/service/ChatWorkflow.java"],
                target="dev",
                build_host_id="fixture-host",
            )
            selected = {row["fqcn"]: row for row in plan["selectedTests"]}
            self.assertIn("com.example.lms.service.ChatWorkflowAlwaysSearchAndRescueTest", selected)
            self.assertIn("com.example.lms.service.ChatWorkflowAgentVisibleDebugEvidenceFocusedTest", selected)
            for gate in GATE_FQCNS:
                self.assertNotIn(gate, selected)

            commands = {command["task"]: command for command in plan["commands"]}
            self.assertEqual(
                commands[":test"]["selectors"],
                ["com.example.lms.service.ChatWorkflowAlwaysSearchAndRescueTest"],
            )
            self.assertEqual(
                commands[":chatUiTest"]["selectors"],
                ["com.example.lms.service.ChatWorkflowAgentVisibleDebugEvidenceFocusedTest"],
            )

    def test_main_target_preserves_gate_tests_once_in_canonical_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_fixture(tmp)
            plan = self.plan_for(
                root,
                ["main/java/com/example/lms/service/ChatWorkflow.java"],
                target="main",
                build_host_id="fixture-host",
            )
            self.assertEqual([row["fqcn"] for row in plan["selectedTests"][:3]], GATE_FQCNS)
            self.assertEqual(
                len([row for row in plan["selectedTests"] if row["fqcn"] in GATE_FQCNS]),
                3,
            )
            test_command = next(command for command in plan["commands"] if command["task"] == ":test")
            self.assertEqual(test_command["selectors"][:3], GATE_FQCNS)
            self.assertIn(
                "com.example.lms.service.ChatWorkflowAlwaysSearchAndRescueTest",
                test_command["selectors"],
            )

    def test_resource_input_matches_exact_resource_reference(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_fixture(tmp)
            plan = self.plan_for(
                root,
                ["main/resources/application-meta-display.yml"],
                target="dev",
                build_host_id="fixture-host",
            )
            self.assertEqual(
                [row["fqcn"] for row in plan["selectedTests"]],
                ["com.example.lms.config.MetaDisplayConfigTest"],
            )
            self.assertEqual(plan["commands"][0]["task"], ":test")

    def test_unreferenced_resource_is_not_invented(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_fixture(tmp)
            plan = self.plan_for(
                root,
                ["main/resources/application.yml"],
                target="dev",
                build_host_id="fixture-host",
            )
            self.assertEqual(plan["selectedTests"], [])
            self.assertEqual(plan["commands"], [])

    def test_custom_isolated_test_is_routed_to_custom_gradle_task(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_fixture(tmp)
            plan = self.plan_for(
                root,
                ["main/java/com/example/lms/orchestration/StrategyConflictResolver.java"],
                target="dev",
                build_host_id="fixture-host",
            )
            self.assertEqual(len(plan["commands"]), 1)
            self.assertEqual(plan["commands"][0]["task"], ":crossSubsystemContractTest")
            self.assertEqual(
                plan["commands"][0]["selectors"],
                ["com.example.lms.orchestration.StrategyConflictResolverTest"],
            )

    def test_gradle_arguments_are_focused_and_include_split_output_flags(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_fixture(tmp)
            plan = self.plan_for(
                root,
                ["main/java/com/example/lms/service/ChatWorkflow.java"],
                target="main",
                build_host_id="fixture-host",
                project_cache_dir=r"C:\cache\fixture-host",
            )
            self.assertTrue(plan["commands"])
            for command in plan["commands"]:
                argv = command["argv"]
                self.assertEqual(argv[0], "gradlew.bat")
                self.assertIn("--offline", argv)
                self.assertIn("--no-daemon", argv)
                self.assertIn("-Pawx.splitBuildOutputs=true", argv)
                self.assertIn("-Pawx.buildHostId=fixture-host", argv)
                self.assertIn("--project-cache-dir", argv)
                self.assertIn(command["task"], argv)
                self.assertGreaterEqual(argv.count("--tests"), 1)
                self.assertEqual(len(command["selectors"]), argv.count("--tests"))
                self.assertIn("--tests", command["commandLine"])

    def test_commands_and_selection_are_stable_for_input_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_fixture(tmp)
            paths = [
                "main/java/com/example/lms/service/ChatWorkflow.java",
                "main/java/com/example/lms/service/ChatService.java",
            ]
            first = self.plan_for(root, paths, target="main")
            second = self.plan_for(root, list(reversed(paths)), target="main")
            self.assertEqual(first["commands"], second["commands"])
            self.assertEqual(first["selectedTests"], second["selectedTests"])
            self.assertEqual(first["buildHostId"], second["buildHostId"])
            self.assertTrue(first["buildHostId"].startswith("scoped-"))

    def test_concurrent_tasks_pin_outputs_and_cache_even_for_identical_inputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_fixture(tmp)
            paths = ["main/java/com/example/lms/service/ChatWorkflow.java"]
            out = Path(tmp).resolve() / "external build"
            def plan(task, inputs=paths):
                return self.plan_for(root, inputs, task_id=task, build_root_dir=str(out))

            a, b = plan("lane-A"), plan("lane-B")
            self.assertNotEqual(a["buildHostId"], b["buildHostId"])
            self.assertEqual(a["buildHostId"], plan("lane-A", paths + ["README.md"])["buildHostId"])
            self.assertEqual(a["selectedTests"], b["selectedTests"])
            self.assertTrue(a["commands"])
            for item in (a, b):
                host = item["buildHostId"]
                for command in item["commands"]:
                    argv = command["argv"]
                    self.assertIn("-Pawx.buildHostId=" + host, argv)
                    self.assertIn("-Pawx.buildRootDir=" + str(out), argv)
                    self.assertEqual(argv[argv.index("--project-cache-dir") + 1],
                                     str(out / host / "project-cache"))
                    self.assertIn("--tests", argv)
                    self.assertFalse(set(argv) & {"bootRun", "--target", "--prepare-only"})
                self.assertEqual(item["buildDir"], str(out / host / "root"))

    def test_task_isolation_rejects_shared_overrides(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_fixture(tmp)
            for option in (dict(build_host_id="shared"), dict(project_cache_dir="shared")):
                with self.assertRaises(ValueError):
                    self.plan_for(root, [], task_id="parallel", **option)

    def test_absolute_and_legacy_src_prefixed_paths_are_normalized(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_fixture(tmp)
            absolute = str((root / "main/java/com/example/lms/service/ChatWorkflow.java").resolve())
            legacy = "src/main/java/com/example/lms/service/ChatService.java"
            plan = self.plan_for(root, [absolute, legacy], target="dev")
            rows = {row["input"]: row for row in plan["inputs"]}
            self.assertEqual(rows[absolute]["path"], "main/java/com/example/lms/service/ChatWorkflow.java")
            self.assertEqual(rows[legacy]["path"], "main/java/com/example/lms/service/ChatService.java")
            self.assertTrue(all(row["status"] == "in-scope" for row in rows.values()))

    def test_secret_or_token_named_files_are_not_indexed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_fixture(tmp)
            write(root, "main/java/com/example/lms/service/HiddenService.java",
                  java_source("com.example.lms.service", "HiddenService"))
            write(root, "src/test/java/com/example/lms/service/HiddenServiceSecretTest.java",
                  java_source("com.example.lms.service", "HiddenServiceSecretTest",
                              "    HiddenService service;"))
            write(root, "src/test/java/com/example/lms/service/HiddenServiceTokenTest.java",
                  java_source("com.example.lms.service", "HiddenServiceTokenTest",
                              "    HiddenService service;"))
            plan = self.plan_for(
                root,
                ["main/java/com/example/lms/service/HiddenService.java"],
                target="dev",
            )
            self.assertEqual(plan["selectedTests"], [])
            self.assertEqual(plan["commands"], [])

    def test_cli_distinguishes_siblings_even_when_thread_or_task_repeats(self):
        import os
        with tempfile.TemporaryDirectory() as tmp:
            root = make_fixture(tmp)
            cmd = [sys.executable, "-B", str(Path(picker.__file__)), "--root", str(root),
                   "main/java/com/example/lms/service/ChatWorkflow.java"]
            for thread, flags in (("", []), ("shared", []), ("shared", ["--task-id", "same"])):
                env = dict(os.environ, CODEX_THREAD_ID=thread, AWX_BUILD_ROOT_DIR=str(root / "out"))
                with self.subTest(thread=thread, flags=flags):
                    a, b = [json.loads(subprocess.check_output(cmd + flags, env=env)) for _ in range(2)]
                    self.assertNotEqual(a["buildHostId"], b["buildHostId"])
                    self.assertNotEqual(a["buildDir"], b["buildDir"])
                    self.assertEqual(a["selectedTests"], b["selectedTests"])
                    for p in (a, b):
                        for item in p["commands"]:
                            self.assertIn("-Pawx.buildHostId=" + p["buildHostId"], item["argv"])
                            self.assertIn("--project-cache-dir", item["argv"])

    def test_cli_refuses_shared_manual_output_or_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_fixture(tmp)
            cmd = [sys.executable, "-B", str(Path(picker.__file__)), "--root", str(root),
                   "main/java/com/example/lms/service/ChatWorkflow.java"]
            for manual in (["--build-host-id", "shared"], ["--project-cache-dir", "shared"],
                           ["--build-host-id", "shared", "--project-cache-dir", "shared"]):
                with self.subTest(manual=manual):
                    result = subprocess.run(cmd + manual, capture_output=True, text=True)
                    self.assertEqual(result.returncode, 2)
                    self.assertIn("--task-id", result.stderr)
                    self.assertFalse(result.stdout)

    def test_cli_json_and_no_match_exit_codes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_fixture(tmp)
            script = Path(__file__).with_name("java_scoped_test_picker.py")
            base = [sys.executable, "-B", str(script), "--root", str(root)]
            ok = subprocess.run(
                base + ["--target", "main", "--format", "json",
                        "main/java/com/example/lms/service/ChatWorkflow.java"],
                text=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            self.assertEqual(ok.returncode, 0, ok.stderr)
            payload = json.loads(ok.stdout)
            self.assertEqual(payload["schema"], picker.SCHEMA)
            self.assertTrue(payload["commands"])

            empty = subprocess.run(
                base + ["--target", "dev", "--format", "json", "main/resources/application.yml"],
                text=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            self.assertEqual(empty.returncode, 4, empty.stderr)
            self.assertEqual(json.loads(empty.stdout)["commands"], [])


if __name__ == "__main__":
    unittest.main()
