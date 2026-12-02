"""Dry-run contract tests; all temporary writes stay inside this lane."""

import contextlib
import importlib.util
import io
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


LANE = Path(__file__).resolve().parents[1]
SCRIPT = LANE / "prehook.py"
SPEC = importlib.util.spec_from_file_location("re_got_prehook", SCRIPT)
prehook = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(prehook)


class PrehookTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="prehook-test-", dir=LANE)
        self.addCleanup(temporary.cleanup)
        self.scratch = Path(temporary.name)
        patcher = patch.object(prehook, "DISPATCH_PREAMBLE", self.scratch / "PREAMBLE.txt")
        patcher.start()
        self.addCleanup(patcher.stop)

    def apply(self, text, runner="codex"):
        stderr, stdout = io.StringIO(), io.StringIO()
        with contextlib.redirect_stderr(stderr), contextlib.redirect_stdout(stdout):
            result = prehook.apply(text, runner)
        self.assertEqual(stdout.getvalue(), "")
        return result, stderr.getvalue()

    def cli(self, *args):
        return subprocess.run(
            [sys.executable, "-B", str(SCRIPT), *map(str, args)],
            capture_output=True, text=True, encoding="utf-8", timeout=10,
        )

    def test_idempotency_for_both_runners(self):
        prehook.DISPATCH_PREAMBLE.write_text("Existing dispatch instruction.\n", encoding="utf-8")
        for runner in ("codex", "devin"):
            with self.subTest(runner=runner):
                first, _ = self.apply("\nBrief with trailing whitespace.  \r\n", runner)
                second, _ = self.apply(first, runner)
                self.assertEqual(first, second)
                self.assertEqual(first.count("## re-got prehook"), 1)

    def test_codex_contract(self):
        result, _ = self.apply("Inspect fixture.")
        self.assertIn("model=gpt-6.2-sol; effort=ultra", result)
        self.assertNotIn("model=swe-2-max", result)
        self.assertTrue(result.startswith("## re-got prehook\n"))

    def test_devin_contract(self):
        result, _ = self.apply("Inspect fixture.", "devin")
        self.assertIn("model=swe-2-max", result)
        self.assertIn("--prompt-file", result)
        self.assertIn("accept-edits", result)
        self.assertNotIn("model=gpt-6.2-sol", result)

    def test_switching_runner_replaces_generated_contract(self):
        first, _ = self.apply("Inspect fixture.", "codex")
        second, _ = self.apply(first, "devin")
        self.assertEqual(second.count("## re-got prehook"), 1)
        self.assertIn("model=swe-2-max", second)
        self.assertNotIn("model=gpt-6.2-sol", second)

    def test_mandatory_safety_and_result_contract(self):
        result, _ = self.apply("Inspect fixture.")
        for expected in (
            ".env/.env.shared/.secrets/auth.json", "never kill, suspend",
            "401/403/429", "permission", "[AWX][api-spend]", "Stateless",
            "result.json", "result.md", "<=30 lines",
            "id, runner, status, exit_code, model, effort, cmd, elapsed_ms, error_class, last_message_path",
            "ok|fail|timeout|dry_run|cap_full|blocked", "0=ok/dry_run",
            "2=child failed/blocked/cap_full", "3=timeout", "1=internal",
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, result)

    def test_secret_lines_are_removed_and_counted_once_per_line(self):
        lines = [
            "key=" + "sk-" + "synthetic-unit-test-key",
            "aws=" + "AKIA" + "1234567890ABCDEF",
            "Authorization: " + "Bearer " + "synthetic-token",
            "PASSWORD = synthetic-pass and " + "sk-" + "second-synthetic-key",
        ]
        result, stderr = self.apply("Safe before\n" + "\n".join(lines) + "\nSafe after\n")
        self.assertEqual(stderr, "re-got prehook: redacted_lines=4\n")
        self.assertEqual(result.count("[REDACTED]"), 4)
        for line in lines:
            self.assertNotIn(line, result + stderr)
        self.assertTrue(result.endswith("Safe after\n"))

    def test_redaction_is_itself_idempotent(self):
        first, _ = self.apply("password=" + "synthetic-value\r\nSafe\r\n")
        second, stderr = self.apply(first)
        self.assertEqual(first, second)
        self.assertEqual(stderr, "re-got prehook: redacted_lines=0\n")
        self.assertTrue(second.endswith("[REDACTED]\r\nSafe\r\n"))

    def test_missing_dispatch_preamble_uses_fallback(self):
        result, stderr = self.apply("Brief")
        self.assertIn("Dispatch preamble unavailable; built-in safeguards apply.", result)
        self.assertTrue(result.endswith("\n\nBrief"))
        self.assertEqual(stderr, "re-got prehook: redacted_lines=0\n")

    def test_existing_dispatch_text_is_reused_read_only(self):
        content = "Existing dispatch instruction.\nKorean: \uc548\uc804 \ud655\uc778.\n"
        prehook.DISPATCH_PREAMBLE.write_bytes(content.encode("utf-8"))
        before = prehook.DISPATCH_PREAMBLE.read_bytes()
        result, _ = self.apply("Brief")
        self.assertIn(content.rstrip("\n"), result)
        self.assertEqual(prehook.DISPATCH_PREAMBLE.read_bytes(), before)

    def test_dispatch_secret_lines_are_also_redacted(self):
        prehook.DISPATCH_PREAMBLE.write_text("Keep this.\npassword=synthetic-dispatch\n", encoding="utf-8")
        result, stderr = self.apply("Bearer synthetic-brief\n")
        self.assertIn("Keep this.", result)
        self.assertNotIn("synthetic-dispatch", result + stderr)
        self.assertNotIn("synthetic-brief", result + stderr)
        self.assertEqual(stderr, "re-got prehook: redacted_lines=2\n")

    def test_empty_brief_is_supported(self):
        first, _ = self.apply("")
        second, _ = self.apply(first)
        self.assertEqual(first, second)

    def test_marker_alone_does_not_bypass_safety(self):
        result, _ = self.apply("## re-got prehook\npassword=synthetic-value\n")
        self.assertIn("[AWX][api-spend]", result)
        self.assertNotIn("synthetic-value", result)

    def test_invalid_runner_is_rejected(self):
        with self.assertRaises(ValueError):
            self.apply("Brief", "other")

    def test_cli_exact_flags_write_final_text_for_each_runner(self):
        source = self.scratch / "brief.txt"
        source.write_text("Inspect fixture.\nBearer synthetic-cli-token\n", encoding="utf-8")
        for runner in ("codex", "devin"):
            with self.subTest(runner=runner):
                target = self.scratch / (runner + ".txt")
                process = self.cli("--in", source, "--out", target, "--runner", runner)
                self.assertEqual(process.returncode, 0, process.stderr)
                self.assertEqual(process.stdout, "")
                self.assertRegex(process.stderr, r"^re-got prehook: redacted_lines=\d+\n$")
                result = target.read_text(encoding="utf-8")
                self.assertIn("Runner: " + runner, result)
                self.assertNotIn("synthetic-cli-token", result + process.stderr)
                again = self.cli("--in", target, "--out", target, "--runner", runner)
                self.assertEqual(again.returncode, 0, again.stderr)
                self.assertEqual(target.read_text(encoding="utf-8"), result)

    def test_cli_missing_file_is_sanitized_exit_one(self):
        target = self.scratch / "final.txt"
        process = self.cli("--in", self.scratch / "missing.txt", "--out", target, "--runner", "codex")
        self.assertEqual(process.returncode, 1)
        self.assertEqual(process.stdout, "")
        self.assertNotIn("Traceback", process.stderr)
        self.assertFalse(target.exists())

    def test_cli_invalid_utf8_is_sanitized_exit_one(self):
        source, target = self.scratch / "invalid.txt", self.scratch / "final.txt"
        source.write_bytes(b"\xff\xfe\xff")
        process = self.cli("--in", source, "--out", target, "--runner", "codex")
        self.assertEqual(process.returncode, 1)
        self.assertNotIn("Traceback", process.stderr)
        self.assertFalse(target.exists())

    def test_cli_argument_errors_do_not_echo_secret_values(self):
        process = self.cli("--runner", "sk-" + "synthetic-invalid-runner")
        self.assertEqual(process.returncode, 2)
        self.assertNotIn("synthetic-invalid-runner", process.stderr + process.stdout)
        self.assertNotIn("Traceback", process.stderr)

    def test_cli_sensitive_input_path_is_rejected_before_reading(self):
        process = self.cli("--in", self.scratch / ".env", "--out", self.scratch / "final.txt", "--runner", "codex")
        self.assertEqual(process.returncode, 1)
        self.assertIn("PermissionError", process.stderr)
        self.assertEqual(process.stdout, "")


if __name__ == "__main__":
    unittest.main()
