"""Exercise the failure ledger on synthetic records without reading real sessions."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import debug_failure_ledger as ledger


NOW = datetime(2026, 11, 12, 10, tzinfo=timezone.utc)


def tool_record(text: str, call_id: str = "call-1", age: int = 0) -> dict:
    """Build a Codex tool result; input roles are deliberately separate."""
    return {
        "timestamp": (NOW - timedelta(hours=age)).isoformat(),
        "type": "response_item",
        "payload": {"type": "function_call_output", "call_id": call_id,
                    "output": text},
    }


class FailureLedgerTests(unittest.TestCase):
    """Verify classification, evidence boundaries, privacy and repeatability."""

    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.sessions = self.root / "sessions"
        self.runs = self.root / "runs"
        self.devin = self.root / "devin"
        self.handoffs = self.root / "handoffs"
        for path in (self.sessions, self.runs, self.devin, self.handoffs):
            path.mkdir()

    def config(self, **changes) -> ledger.ScanConfig:
        values = dict(root=self.root, sessions=self.sessions, codex_runs=self.runs,
                      devin_runs=self.devin, handoffs=self.handoffs,
                      output=self.root / "out", now=NOW, since_hours=72)
        values.update(changes)
        return ledger.ScanConfig(**values)

    def write(self, path: Path, records: list[dict]) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(json.dumps(row) + "\n" for row in records),
                        encoding="utf-8")
        os.utime(path, (NOW.timestamp(), NOW.timestamp()))
        return path

    def test_eight_debug_failure_categories(self) -> None:
        cases = {
            "compile_failure": "Execution failed for task ':compileJava'. Compilation failed; see the compiler error output.",
            "port_in_use": "java.net.BindException: Address already in use",
            "stale_artifact": "stale jar: source/build/runtime hash mismatch",
            "gradle_lock_daemon": "Timeout waiting to lock build logic queue. Another Gradle instance is currently using it.",
            "restart_collision_18180": "18180 restart collision: reload lock held by another agent",
            "concurrent_file_overwrite": "preimage changed: another agent overwrote the same file",
            "flaky_test": "flaky test: passed on rerun after failing assertion",
            "residual_process": "orphaned java process still running after test shutdown",
        }
        self.write(self.sessions / "rollout-categories.jsonl", [
            tool_record(text, str(index)) for index, text in enumerate(cases.values())
        ])
        report = ledger.scan(self.config())
        self.assertEqual(set(cases), {row["category"] for row in report["findings"]})
        self.assertTrue(all(row["evidence"]["line"] > 0 for row in report["findings"]))

    def test_messages_commands_and_success_claims_are_not_observed_failures(self) -> None:
        signature = "java.net.BindException: Address already in use"
        records = []
        for role in ("user", "assistant", "developer", "system"):
            records.append({"timestamp": NOW.isoformat(), "type": "response_item",
                            "payload": {"type": "message", "role": role,
                                        "content": [{"text": signature}]}})
        records.append({"type": "response_item", "payload": {
            "type": "function_call", "name": "exec_command",
            "arguments": json.dumps({"cmd": "echo " + signature})}})
        self.write(self.sessions / "rollout-inputs.jsonl", records)
        self.assertEqual([], ledger.scan(self.config())["findings"])

    def test_recent_mtime_does_not_revive_old_timestamped_failures(self) -> None:
        self.write(self.sessions / "rollout-resumed.jsonl", [
            tool_record("java.net.BindException: Address already in use", age=73),
            tool_record("BUILD SUCCESSFUL", "new-call"),
        ])
        report = ledger.scan(self.config())
        self.assertEqual([], report["findings"])
        self.assertEqual(1, report["coverage"]["old_records"])

    def test_cli_command_output_and_nested_exec_envelopes(self) -> None:
        self.write(self.runs / "run-a" / "events.jsonl", [
            {"type": "item.completed", "item": {"type": "command_execution",
             "aggregated_output": "Execution failed for task ':compileTestJava'.",
             "exit_code": 1}},
            {"type": "item.completed", "item": {"type": "agent_message",
             "text": "Address already in use"}},
        ])
        wrapped = json.dumps({"output": "java.net.BindException: Address already in use",
                              "exit_code": 1})
        self.write(self.sessions / "rollout-nested.jsonl", [tool_record(wrapped)])
        report = ledger.scan(self.config())
        self.assertEqual({"compile_failure", "port_in_use"},
                         {row["category"] for row in report["findings"]})
        self.assertEqual({"record_timestamp", "file_mtime"},
                         {row["time_basis"] for row in report["findings"]})

    def test_repeated_lines_in_one_call_coalesce_but_new_calls_remain(self) -> None:
        text = "java.net.BindException: Address already in use\n" * 3
        self.write(self.sessions / "rollout-repeat.jsonl", [
            tool_record(text), tool_record(text), tool_record(text, "call-2")])
        report = ledger.scan(self.config())
        self.assertEqual(2, len(report["findings"]))

    def test_no_raw_body_secret_or_private_path_in_artifacts(self) -> None:
        secret = "sk-synthetic-do-not-publish-987654321"
        text = "java.net.BindException: Address already in use Authorization: Bearer " + secret
        self.write(self.sessions / "rollout-privacy.jsonl", [tool_record(text)])
        report = ledger.scan(self.config())
        ledger.write_report(report, self.config())
        written = "\n".join(path.read_text(encoding="utf-8")
                            for path in (self.root / "out").iterdir())
        self.assertNotIn(secret, written)
        self.assertNotIn("Authorization:", written)
        self.assertNotIn(text, written)
        self.assertIn("port_in_use", written)

    def test_malformed_json_and_size_limits_are_visible_coverage_gaps(self) -> None:
        path = self.write(self.sessions / "rollout-bad.jsonl", [])
        path.write_text('{"broken":\n' + "x" * 500 + "\n", encoding="utf-8")
        os.utime(path, (NOW.timestamp(), NOW.timestamp()))
        report = ledger.scan(self.config(max_line_bytes=200))
        self.assertEqual(1, report["coverage"]["malformed_records"])
        self.assertEqual(1, report["coverage"]["oversized_lines"])
        self.assertFalse(report["coverage"]["complete"])

    def test_file_budget_marks_incomplete_instead_of_silent_truncation(self) -> None:
        for index in range(3):
            self.write(self.sessions / f"rollout-{index}.jsonl", [tool_record("ok")])
        report = ledger.scan(self.config(max_files=1))
        self.assertEqual(1, report["coverage"]["files_scanned"])
        self.assertFalse(report["coverage"]["complete"])
        self.assertIn("file_limit", report["coverage"]["limits_hit"])

    def test_devin_report_is_imported_as_reported_not_runtime_proof(self) -> None:
        self.write(self.sessions / "rollout-port.jsonl", [
            tool_record("java.net.BindException: Address already in use")])
        result = self.handoffs / "devin-dbgfail-ports" / "result.json"
        self.write(result, [])
        result.write_text(json.dumps({"findings": [
            {"category": "port_in_use", "summary": "private raw query", "count": 9000},
            {"category": "made_up_category", "summary": "ignore"}]}), encoding="utf-8")
        os.utime(result, (NOW.timestamp(), NOW.timestamp()))
        report = ledger.scan(self.config())
        self.assertEqual(2, len(report["findings"]))
        imported = [row for row in report["findings"] if row["source"] == "devin_analysis"]
        self.assertEqual(1, len(imported))
        self.assertEqual("reported", imported[0]["evidence_kind"])
        self.assertEqual("category_agreement_only", report["crosscheck"]["port_in_use"]["verdict"])
        self.assertNotIn("private raw query", json.dumps(report))

    def test_plain_for_grok_import_is_a_separate_reported_signal(self) -> None:
        path = self.handoffs / "devin-dbgfail-classes" / "FOR_GROK.md"
        path.parent.mkdir()
        path.write_text("stale_artifact: stale jar or class detected\n", encoding="utf-8")
        os.utime(path, (NOW.timestamp(), NOW.timestamp()))
        report = ledger.scan(self.config())
        self.assertEqual(1, len(report["findings"]))
        self.assertEqual("reported", report["findings"][0]["evidence_kind"])

    def test_plain_dispatch_logs_and_conversation_only_tool_sections(self) -> None:
        path = self.devin / "run-1" / "stderr.txt"
        path.parent.mkdir()
        path.write_text("java.net.BindException: Address already in use\n", encoding="utf-8")
        os.utime(path, (NOW.timestamp(), NOW.timestamp()))
        export = path.parent / "conversation.export"
        export.write_text("=== MESSAGE 1 - user ===\nCompilation failed;\n"
                          "=== MESSAGE 2 - tool ===\nExecution failed for task ':compileJava'.\n"
                          "=== MESSAGE 3 - assistant ===\nGradle daemon disappeared\n", encoding="utf-8")
        os.utime(export, (NOW.timestamp(), NOW.timestamp()))
        report = ledger.scan(self.config())
        self.assertEqual({"compile_failure", "port_in_use"},
                         {row["category"] for row in report["findings"]})

    def test_generic_assertion_is_not_flakiness(self) -> None:
        self.write(self.sessions / "rollout-test.jsonl", [
            tool_record("FooTest > assertion FAILED. 1 test failed")])
        findings = ledger.scan(self.config())["findings"]
        self.assertEqual(["test_failure"], [row["category"] for row in findings])

    def test_copied_output_is_not_independent_agent_confirmation(self) -> None:
        text = "java.net.BindException: Address already in use"
        self.write(self.sessions / "rollout-copy.jsonl", [tool_record(text)])
        self.write(self.runs / "run-copy" / "events.jsonl", [{"type": "item.completed",
            "item": {"type": "command_execution", "aggregated_output": text, "exit_code": 1}}])
        report = ledger.scan(self.config())
        self.assertEqual(1, report["crosscheck"]["port_in_use"]["distinct_signals"])
        self.assertEqual("signal_overlap_only", report["crosscheck"]["port_in_use"]["verdict"])

    def test_catalog_advice_reuses_existing_advisor_without_raw_symptoms(self) -> None:
        modes = [{"id": "shared-build", "symptoms": ["gradle"], "graft": "existing-tool"}]
        advice = ledger.catalog_advice("gradle_lock_daemon", modes)
        self.assertEqual("shared-build", advice[0]["id"])

    def test_forbidden_files_and_symlink_sources_are_not_followed(self) -> None:
        path = self.sessions / ".secrets" / "rollout-hidden.jsonl"
        self.write(path, [tool_record("java.net.BindException: Address already in use")])
        self.assertEqual([], ledger.scan(self.config())["findings"])
        target = self.root / "outside"
        target.mkdir()
        self.write(target / "rollout-outside.jsonl", [tool_record("Gradle daemon disappeared")])
        try:
            (self.sessions / "linked").symlink_to(target, target_is_directory=True)
        except OSError:
            self.skipTest("symlink creation requires unavailable Windows privilege")
        self.assertEqual([], ledger.scan(self.config())["findings"])

    def test_repeat_scan_and_write_are_deterministic(self) -> None:
        self.write(self.sessions / "rollout-stable.jsonl", [
            tool_record("Gradle daemon disappeared unexpectedly")])
        first = ledger.scan(self.config())
        ledger.write_report(first, self.config())
        before = (self.root / "out" / "LEDGER.jsonl").read_bytes()
        ledger.write_report(ledger.scan(self.config()), self.config())
        self.assertEqual(before, (self.root / "out" / "LEDGER.jsonl").read_bytes())


if __name__ == "__main__":
    unittest.main()
