#!/usr/bin/env python3
"""test_devin_atif_telemetry.py — Unit tests for Devin ATIF Telemetry Engine."""
import json
import os
from pathlib import Path
import tempfile
import time
import unittest

from scripts.devin_atif_telemetry import parse_atif_file, scan_fleet_atif


class TestDevinAtifTelemetry(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.runs_dir = Path(self.tmp_dir.name)

    def tearDown(self):
        self.tmp_dir.cleanup()

    def test_rejects_corrupt_token_counts_in_final_and_step_metrics(self):
        path = self.runs_dir / "conversation.export"
        for value in (float("nan"), float("inf"), -7, True, "7"):
            for final in (True, False):
                with self.subTest(value=value, final=final):
                    step = {"source": "agent"}
                    data = {"schema_version": "ATIF-v1.7", "steps": [step]}
                    if final:
                        data["final_metrics"] = {"total_completion_tokens": value}
                    else:
                        step["metrics"] = {"completion_tokens": value}
                    path.write_text(json.dumps(data), encoding="utf-8")
                    self.assertEqual(parse_atif_file(path), {"ok": False, "error": "invalid_token_metrics"})

    def test_parse_valid_atif_file(self):
        sample_atif = {
            "schema_version": "ATIF-v1.7",
            "session_id": "test-session-swift-falcon",
            "agent": {
                "name": "devin",
                "version": "3000.10.48",
                "model_name": "SWE-2 Max",
            },
            "steps": [
                {
                    "step_id": 1,
                    "timestamp": "2026-11-11T08:00:00Z",
                    "source": "system",
                    "message": "system prompt",
                },
                {
                    "step_id": 2,
                    "timestamp": "2026-11-11T08:01:00Z",
                    "source": "agent",
                    "message": "I will inspect files",
                    "reasoning_content": "Looking for the target file",
                    "tool_calls": [
                        {
                            "function_name": "read",
                            "arguments": {"file_path": "scripts/sample.py"},
                        }
                    ],
                    "metrics": {
                        "prompt_tokens": 1000,
                        "completion_tokens": 100,
                        "cached_tokens": 900,
                    },
                },
                {
                    "step_id": 3,
                    "timestamp": "2026-11-11T08:02:00Z",
                    "source": "agent",
                    "message": "I will execute tests",
                    "reasoning_content": "Running test suite",
                    "tool_calls": [
                        {
                            "function_name": "exec",
                            "arguments": {"command": "pytest test_foo.py"},
                        }
                    ],
                    "metrics": {
                        "prompt_tokens": 1200,
                        "completion_tokens": 150,
                        "cached_tokens": 1000,
                    },
                },
            ],
            "final_metrics": {
                "total_prompt_tokens": 2200,
                "total_completion_tokens": 250,
                "total_cached_tokens": 1900,
                "total_steps": 3,
            },
        }

        export_file = self.runs_dir / "conversation.export"
        export_file.write_text(json.dumps(sample_atif), encoding="utf-8")

        parsed = parse_atif_file(export_file, stall_threshold_sec=3600.0)
        self.assertTrue(parsed["ok"])
        self.assertEqual(parsed["session_id"], "test-session-swift-falcon")
        self.assertEqual(parsed["agent_model"], "SWE-2 Max")
        self.assertEqual(parsed["reasoning_effort"], "max")
        self.assertEqual(parsed["metrics"]["total_tokens"], 2450)
        self.assertIn("billing", parsed)
        self.assertIn("agent_id", parsed)
        self.assertEqual(parsed["total_steps"], 3)
        self.assertEqual(parsed["agent_steps_count"], 2)
        self.assertEqual(parsed["tool_distribution"]["read"], 1)
        self.assertEqual(parsed["tool_distribution"]["exec"], 1)
        self.assertAlmostEqual(parsed["metrics"]["cache_hit_pct"], 46.3, delta=0.5)
        self.assertEqual(parsed["metrics"]["cached_prompt_pct"], 86.36)
        self.assertEqual(parsed["unread_token_burn"], 0)

    def test_post_edit_verification_is_distinct_from_repeated_reads(self):
        path = self.runs_dir / "conversation.export"
        def step(tool, arguments):
            return {"source": "agent", "tool_calls": [{"function_name": tool, "arguments": arguments}],
                    "metrics": {"prompt_tokens": 100, "cached_tokens": 90, "completion_tokens": 5}}

        path.write_text(json.dumps({"steps": [
            step("edit", {"file_path": "scripts/sample.py"}),
            step("exec", {"command": "python -B -m unittest test_sample"}),
            step("read", {"file_path": "scripts/sample.py", "start_line": 1, "end_line": 20}),
            step("read", {"file_path": "scripts/sample.py", "start_line": 21, "end_line": 40}),
            step("read", {"file_path": "scripts/sample.py", "start_line": 21, "end_line": 40}),
        ]}), encoding="utf-8")
        parsed = parse_atif_file(path)
        self.assertEqual(parsed["metrics"]["cached_prompt_pct"], 90.0)
        self.assertEqual(parsed["duplicate_read_regions"], 1)
        self.assertEqual(parsed["unread_token_burn"], 15)
        self.assertEqual(parsed["post_mutation_tokens_legacy"], 420)
        self.assertFalse(parsed["hot_loop_detected"])
        self.assertFalse(parsed["stalled"])

    def test_hot_loop_detection(self):
        sample_loop_atif = {
            "schema_version": "ATIF-v1.7",
            "session_id": "looping-bot",
            "agent": {"model_name": "SWE-2 Max"},
            "steps": [
                {
                    "step_id": i,
                    "source": "agent",
                    "tool_calls": [{"function_name": "exec", "arguments": {"command": "git status"}}],
                }
                for i in range(1, 5)
            ],
        }
        export_file = self.runs_dir / "conversation.export"
        export_file.write_text(json.dumps(sample_loop_atif), encoding="utf-8")

        parsed = parse_atif_file(export_file)
        self.assertTrue(parsed["ok"])
        self.assertTrue(parsed["hot_loop_detected"])

    def test_scan_fleet_atif(self):
        run_1 = self.runs_dir / "20261111-081000_PASTE_DEVIN_task1_12345678"
        run_1.mkdir()
        (run_1 / "conversation.export").write_text(
            json.dumps({"session_id": "sess-1", "steps": []}), encoding="utf-8"
        )
        (run_1 / "verdict.txt").write_text("DONE\n", encoding="utf-8")

        fleet = scan_fleet_atif(self.runs_dir, hours=1)
        self.assertEqual(len(fleet), 1)
        self.assertEqual(fleet[0]["session_id"], "sess-1")
        self.assertEqual(fleet[0]["verdict"], "DONE")
        self.assertFalse(fleet[0]["is_active"])

    def _write_export(self, run_dir: Path, stale: bool = True) -> Path:
        export_file = run_dir / "conversation.export"
        export_file.write_text(
            json.dumps({"session_id": "sess", "steps": [{"source": "agent", "step_id": 1}]}),
            encoding="utf-8",
        )
        if stale:
            old = time.time() - 3600
            os.utime(export_file, (old, old))
        return export_file

    def test_terminal_runner_output_run_json_suppresses_false_stall(self):
        run_dir = self.runs_dir / "run-terminal"
        (run_dir / "runner-output").mkdir(parents=True)
        export_file = self._write_export(run_dir)
        (run_dir / "runner-output" / "run.json").write_text(json.dumps({
            "status": "passed",
            "exitCode": 0,
            "endedAt": "2026-11-26T05:26:00+00:00",
            "processExit": {"confirmed": True},
        }), encoding="utf-8")

        parsed = parse_atif_file(export_file)
        self.assertTrue(parsed["ok"])
        self.assertTrue(parsed["terminal"])
        self.assertFalse(parsed["stalled"])
        self.assertFalse(parsed["live_stalled"])
        self.assertEqual(parsed["terminal_evidence"], "runner-output/run.json:process_exit")
        for key in ("metrics", "idle_seconds", "stalled", "hot_loop_detected",
                    "tool_distribution", "recent_tools_tail", "latest_step",
                    "terminal", "live_stalled"):
            self.assertIn(key, parsed)

    def test_terminal_result_json_suppresses_false_stall(self):
        export_file = self._write_export(self.runs_dir)
        (self.runs_dir / "result.json").write_text(json.dumps({
            "status": "DONE",
            "summary": "ok",
            "evidence": ["scripts/x.py:1"],
            "acceptance": [{"check": "c", "result": "PASS", "evidence": "e"}],
            "changedFiles": [],
        }), encoding="utf-8")

        parsed = parse_atif_file(export_file)
        self.assertTrue(parsed["ok"])
        self.assertTrue(parsed["terminal"])
        self.assertFalse(parsed["stalled"])
        self.assertFalse(parsed["live_stalled"])
        self.assertEqual(parsed["terminal_evidence"], "result.json:status=done")

    def test_running_run_json_does_not_suppress_stall(self):
        run_dir = self.runs_dir / "run-live"
        (run_dir / "runner-output").mkdir(parents=True)
        export_file = self._write_export(run_dir)
        (run_dir / "runner-output" / "run.json").write_text(json.dumps({
            "status": "running",
            "startedAt": "2026-11-26T05:00:00+00:00",
            "processExit": {"confirmed": False},
        }), encoding="utf-8")

        parsed = parse_atif_file(export_file)
        self.assertTrue(parsed["ok"])
        self.assertFalse(parsed["terminal"])
        self.assertTrue(parsed["stalled"])
        self.assertTrue(parsed["live_stalled"])
        self.assertIsNone(parsed["terminal_evidence"])

    def test_no_sibling_state_files_preserves_idle_stall(self):
        export_file = self._write_export(self.runs_dir)
        parsed = parse_atif_file(export_file)
        self.assertTrue(parsed["ok"])
        self.assertFalse(parsed["terminal"])
        self.assertTrue(parsed["stalled"])
        self.assertTrue(parsed["live_stalled"])

    def test_scan_fleet_terminal_run_without_verdict_not_active(self):
        run_dir = self.runs_dir / "20261126-120000_PASTE_DEVIN_task_abc12345"
        (run_dir / "runner-output").mkdir(parents=True)
        self._write_export(run_dir)
        (run_dir / "runner-output" / "run.json").write_text(json.dumps({
            "status": "passed",
            "endedAt": "2026-11-26T05:00:00+00:00",
            "processExit": {"confirmed": True},
        }), encoding="utf-8")

        fleet = scan_fleet_atif(self.runs_dir, hours=1)
        self.assertEqual(len(fleet), 1)
        self.assertTrue(fleet[0]["terminal"])
        self.assertFalse(fleet[0]["is_active"])
        self.assertFalse(fleet[0]["live_stalled"])


if __name__ == "__main__":
    unittest.main()
