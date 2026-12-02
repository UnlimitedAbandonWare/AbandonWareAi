"""Focused offline contract tests for rag_edit_impact_classifier."""

import json
from pathlib import Path
import subprocess
import sys
import unittest

try:
    from scripts import rag_edit_impact_classifier as classifier
except ImportError:  # direct execution with scripts/ on sys.path
    import rag_edit_impact_classifier as classifier


ROOT = Path(__file__).resolve().parents[1]
GATE_TEST_PATH = (
    "src/test/java/com/example/lms/service/"
    "ChatWorkflowFinalVerificationReleaseGateTest.java"
)
FOCUSED_TEST_PATH = "src/test/java/com/example/lms/service/FocusedTest.java"


class EditImpactClassifierTest(unittest.TestCase):

    def test_runtime_and_build_inputs_are_blocking(self):
        paths = [
            "main/java/com/example/lms/service/ChatService.java",
            "main/resources/application.yml",
            "build.gradle",
            "build.gradle.kts",
            "settings.gradle",
            "settings.gradle.kts",
            "gradle.properties",
            "gradle/libs.versions.toml",
            "gradle/spring-reliability.gradle.kts",
            "gradle.lockfile",
            "app/build.gradle",
            "app/build.gradle.kts",
        ]
        for path in paths:
            with self.subTest(path=path):
                self.assertEqual(classifier.IMPACTS_RUNTIME_BUILD, classifier.classify_path(path))

    def test_windows_absolute_main_source_path_is_relativized(self):
        absolute = str(ROOT / "main" / "java" / "com" / "example" / "lms" / "ChatService.java")
        self.assertEqual(classifier.IMPACTS_RUNTIME_BUILD, classifier.classify_path(absolute))

    def test_deploy_control_inputs_are_blocking(self):
        paths = [
            "run/g2-runtime/state/runtime.json",
            "Start-RAG.bat",
            "Close-RAG.bat",
            "ForceRestart-RAG.bat",
            "Port-Aware-Reload.bat",
            "scripts/chat_patch_verify_cycle.py",
            "scripts/vibe_chat_autorefresh.py",
            "scripts/rag_restart_policy.py",
            "scripts/rag_edit_impact_classifier.py",
            "scripts/start_rag_stack.ps1",
            "scripts/stop_rag_stack.ps1",
        ]
        for path in paths:
            with self.subTest(path=path):
                self.assertEqual(classifier.IMPACTS_DEPLOY_CONTROL, classifier.classify_path(path))

    def test_fixed_gate_test_is_blocking_but_ordinary_java_test_is_nonblocking(self):
        self.assertEqual(classifier.IMPACTS_GATE_TEST, classifier.classify_path(GATE_TEST_PATH))
        self.assertEqual(classifier.UNRELATED_NON_BLOCKING, classifier.classify_path(FOCUSED_TEST_PATH))
        self.assertEqual(
            classifier.UNRELATED_NON_BLOCKING,
            classifier.classify_path("src/test/java/com/example/lms/api/OtherApiTest.java"),
        )
        self.assertEqual(
            classifier.UNRELATED_NON_BLOCKING,
            classifier.classify_path("src/test/java/com/example/lms/api/fixture.json"),
        )
        self.assertEqual(
            classifier.UNRELATED_NON_BLOCKING,
            classifier.classify_path("src/test/js/chat-ui.spec.js"),
        )

    def test_active_selectors_promote_matching_java_tests(self):
        selector_forms = [
            "com.example.lms.service.FocusedTest",
            "FocusedTest",
            "com.example.lms.service.FocusedTest.testMethod",
            "com.example.lms.service.FocusedTest#testMethod",
            "com.example.lms.service.*Test",
            FOCUSED_TEST_PATH,
        ]
        for selector in selector_forms:
            with self.subTest(selector=selector):
                self.assertEqual(
                    classifier.IMPACTS_GATE_TEST,
                    classifier.classify_path(FOCUSED_TEST_PATH, [selector]),
                )
        self.assertEqual(
            classifier.IMPACTS_GATE_TEST,
            classifier.classify_path(FOCUSED_TEST_PATH, "com.example.lms.service.FocusedTest"),
        )
        self.assertEqual(
            classifier.UNRELATED_NON_BLOCKING,
            classifier.classify_path(FOCUSED_TEST_PATH, ["com.example.lms.service.OtherTest"]),
        )

    def test_explicit_unrelated_agent_work_is_nonblocking(self):
        paths = [
            "docs/agents-rules/example.md",
            "data/agent-handoff/example/result.md",
            ".agents/skills/example/SKILL.md",
            "scripts/post_boot_health.py",
            "scripts/post_boot_agy_queue.py",
            "scripts/git_ship.py",
            "scripts/git_ship_easy.py",
            "scripts/gptpro_pack.py",
        ]
        for path in paths:
            with self.subTest(path=path):
                self.assertEqual(classifier.UNRELATED_NON_BLOCKING, classifier.classify_path(path))

    def test_empty_and_unknown_paths_fail_closed_as_blocking(self):
        for path in ("", None, "README.md", "scripts/unknown_orchestrator.py", "../outside.txt"):
            with self.subTest(path=path):
                category = classifier.classify_path(path)
                self.assertIn(category, classifier.BLOCKING_CATEGORIES)
                self.assertNotEqual(classifier.UNRELATED_NON_BLOCKING, category)
        self.assertEqual(classifier.IMPACTS_RUNTIME_BUILD, classifier.classify_scope([]))

    def test_scope_is_nonblocking_only_when_every_path_is_explicitly_unrelated(self):
        unrelated = ["docs/a.md", "scripts/post_boot_health.py", "data/agent-handoff/x/result.json"]
        self.assertEqual(classifier.UNRELATED_NON_BLOCKING, classifier.classify_scope(unrelated))
        self.assertEqual(
            classifier.IMPACTS_RUNTIME_BUILD,
            classifier.classify_scope(unrelated + ["main/java/com/example/lms/service/ChatService.java"]),
        )
        self.assertEqual(
            classifier.IMPACTS_DEPLOY_CONTROL,
            classifier.classify_scope(["docs/a.md", "scripts/rag_restart_policy.py"]),
        )
        self.assertEqual(
            classifier.IMPACTS_GATE_TEST,
            classifier.classify_scope(["docs/a.md", GATE_TEST_PATH]),
        )

    def test_partition_writers_preserves_records_and_fails_empty_writer_scope_closed(self):
        writers = [
            {"editBatchId": "docs", "changedPaths": ["docs/a.md"]},
            {"editBatchId": "runtime", "changedPaths": ["main/java/com/example/lms/service/ChatService.java"]},
            {"editBatchId": "empty", "changedPaths": []},
            {"editBatchId": "mixed-unrelated", "changedPaths": ["docs/a.md", "scripts/git_ship.py"]},
            {"editBatchId": "unknown-script", "changedPaths": ["scripts/unknown_orchestrator.py"]},
        ]
        blocking, non_blocking = classifier.partition_writers(writers)
        self.assertEqual({"runtime", "empty", "unknown-script"}, {row["editBatchId"] for row in blocking})
        self.assertEqual({"docs", "mixed-unrelated"}, {row["editBatchId"] for row in non_blocking})

    def test_partition_writers_accepts_coop_verify_mapping_values(self):
        writers = {
            "batch-docs": {"editBatchId": "batch-docs", "changedPaths": ["docs/a.md"]},
            "batch-gate": {"editBatchId": "batch-gate", "changedPaths": [GATE_TEST_PATH]},
        }
        blocking, non_blocking = classifier.partition_writers(writers)
        self.assertEqual(["batch-gate"], [row["editBatchId"] for row in blocking])
        self.assertEqual(["batch-docs"], [row["editBatchId"] for row in non_blocking])

    def test_cli_json_reports_path_rows_and_scope(self):
        command = [
            sys.executable,
            "-B",
            "scripts/rag_edit_impact_classifier.py",
            "--paths",
            "docs/a.md",
            "scripts/post_boot_health.py",
            "--json",
        ]
        completed = subprocess.run(command, cwd=ROOT, text=True, capture_output=True, check=False)
        self.assertEqual(0, completed.returncode, completed.stderr)
        payload = json.loads(completed.stdout)
        self.assertEqual(classifier.SCHEMA, payload["schemaVersion"])
        self.assertEqual(classifier.UNRELATED_NON_BLOCKING, payload["scope"])
        self.assertFalse(payload["blocking"])
        self.assertEqual(
            [classifier.UNRELATED_NON_BLOCKING, classifier.UNRELATED_NON_BLOCKING],
            [row["category"] for row in payload["paths"]],
        )


if __name__ == "__main__":
    unittest.main()
