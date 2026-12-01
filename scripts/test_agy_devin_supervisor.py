#!/usr/bin/env python3
"""test_agy_devin_supervisor.py — Unit and integration tests for Antigravity Devin Supervisor."""
from __future__ import annotations

import json
import io
import os
from contextlib import redirect_stdout
from pathlib import Path
import shutil
import sys
import tempfile
import time
import unittest
from unittest import mock

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from agy_devin_supervisor import DevinCircumstance, DevinSupervisor, cmd_pulse, _has_current_approval


class TestAgyDevinSupervisor(unittest.TestCase):
    def test_approval_waiter_remains_active_in_management_and_pulse(self):
        circ = DevinCircumstance(self.runs_dir / "synthetic")
        circ.circumstance_code = "AWAITING_APPROVAL"
        supervisor = DevinSupervisor()
        with mock.patch.object(supervisor, "get_fleet_circumstances", return_value=[circ]), \
             mock.patch.object(supervisor, "reap_stale_and_dead_locks"), \
             mock.patch("agy_devin_supervisor.log_event"):
            self.assertEqual(supervisor.perform_management_pass()["active_count"], 1)
            output = io.StringIO()
            with redirect_stdout(output):
                cmd_pulse(supervisor)
            self.assertIn("Active: 1", output.getvalue())

    def test_foreign_run_cannot_open_approval_reader(self):
        run = self.temp_dir / "foreign"
        run.mkdir()
        (run / "meta.json").write_text(json.dumps({"pid": 44, "runDir": str(run)}))
        with mock.patch("agy_devin_supervisor._approval_reader") as reader:
            reader.return_value.return_value = {"status": "OBSERVED", "observedPendingRequests": 1}
            self.assertFalse(_has_current_approval(run, 44))
            reader.assert_not_called()

    def test_current_bound_command_approval_is_not_normal_activity(self):
        run = self.runs_dir / "approval"
        (run / "runner-output").mkdir(parents=True)
        (run / "meta.json").write_text(json.dumps({"pid": 44, "runDir": str(run), "brief": "synthetic.md"}))
        (run / "runner-output" / "command.live.log").write_text(
            "\x1b[32m○ Running command\x1b[0m\n$ synthetic-private-command\n"
            "\x1b[36m❭ 1 Yes (Approve once)\x1b[0m\n2 No\n↑↓ select · ↵ confirm · esc cancel\n", encoding="utf-8")
        with mock.patch.object(DevinCircumstance, "_check_pid_alive", return_value=True):
            circ = DevinCircumstance(run)
        self.assertTrue(circ.is_prompt_blocked)
        self.assertEqual(circ.circumstance_code, "AWAITING_APPROVAL")
        self.assertNotIn("synthetic-private-command", circ.circumstance_desc)

        with mock.patch.object(DevinCircumstance, "_check_pid_alive", return_value=False):
            self.assertFalse(DevinCircumstance(run).is_prompt_blocked)
        (run / "runner-output" / "run.json").write_text(json.dumps({
            "status": "completed", "processExit": {"confirmed": True}}))
        with mock.patch.object(DevinCircumstance, "_check_pid_alive", return_value=True):
            self.assertFalse(DevinCircumstance(run).is_prompt_blocked)
        (run / "runner-output" / "run.json").unlink()
        (run / "meta.json").write_text(json.dumps({"pid": 44, "runDir": str(run / "foreign")}))
        with mock.patch.object(DevinCircumstance, "_check_pid_alive", return_value=True):
            self.assertFalse(DevinCircumstance(run).is_prompt_blocked)

    def test_partial_approval_trace_cannot_mark_current_wait(self):
        run = self.runs_dir / "partial-approval"
        run.mkdir()
        (run / "meta.json").write_text(json.dumps({"pid": 44, "runDir": str(run)}))
        frame = {"direction": "agent_to_client", "message": {"jsonrpc": "2.0", "id": 1,
                 "method": "session/request_permission", "params": {"sessionId": "synthetic",
                 "toolCall": {"toolCallId": "one", "kind": "execute"}}}}
        (run / "acp-events.jsonl").write_text(json.dumps(frame) + "\ninvalid\n")
        with mock.patch.object(DevinCircumstance, "_check_pid_alive", return_value=True):
            self.assertFalse(DevinCircumstance(run).is_prompt_blocked)

    def test_automatic_management_and_watch_do_not_answer_approvals(self):
        supervisor = DevinSupervisor()
        with mock.patch.multiple(
            supervisor, unblock_console_prompts=mock.DEFAULT,
            ensure_auto_approve_daemon=mock.DEFAULT, get_fleet_circumstances=mock.DEFAULT,
            reap_stale_and_dead_locks=mock.DEFAULT,
        ) as fakes, mock.patch("agy_devin_supervisor.log_event"), \
             mock.patch("agy_devin_supervisor.time.time", side_effect=[0, 0, 0, 2]), \
             mock.patch("agy_devin_supervisor.time.sleep"):
            fakes["get_fleet_circumstances"].return_value = []
            supervisor.perform_management_pass()
            self.assertEqual(supervisor.watch_run("synthetic", timeout_sec=1), 8)
            self.assertEqual(fakes["get_fleet_circumstances"].call_count, 2)
            fakes["unblock_console_prompts"].assert_not_called()
            fakes["ensure_auto_approve_daemon"].assert_not_called()

    def setUp(self):
        self.temp_dir = Path(tempfile.mkdtemp(prefix="test_devin_sup_"))
        self.runs_dir = self.temp_dir / "runs"
        self.locks_dir = self.temp_dir / "locks"
        self.runs_dir.mkdir(parents=True)
        self.locks_dir.mkdir(parents=True)
        self.root_patch = mock.patch("agy_devin_supervisor.DEFAULT_RUNS_DIR", self.runs_dir)
        self.root_patch.start()

    def tearDown(self):
        self.root_patch.stop()
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_circumstance_evaluation_completed(self):
        run_folder = self.runs_dir / "20261111-120000_PASTE_DEVIN_test-task_abc123"
        run_folder.mkdir(parents=True)

        meta = {
            "brief": "C:\\Downloads\\PASTE_DEVIN_test-task.txt",
            "startedAt": "2026-11-11T12:00:00+00:00",
            "pid": 999999,
        }
        (run_folder / "meta.json").write_text(json.dumps(meta), encoding="utf-8")

        summary = {
            "status": "passed",
            "exitCode": 0,
            "launchedPid": 999999,
            "processExit": {"confirmed": True},
        }
        (run_folder / "runner-summary.json").write_text(json.dumps(summary), encoding="utf-8")
        (run_folder / "verdict.txt").write_text("DONE\n", encoding="utf-8")

        circ = DevinCircumstance(run_folder)
        self.assertEqual(circ.circumstance_code, "COMPLETED_PASS")
        self.assertEqual(circ.brief_name, "PASTE_DEVIN_test-task.txt")
        self.assertEqual(circ.exit_code, 0)
        self.assertTrue(circ.is_terminal)

    def test_circumstance_evaluation_atif_steps(self):
        run_folder = self.runs_dir / "20261111-120000_PASTE_DEVIN_test-active_def456"
        run_folder.mkdir(parents=True)

        meta = {
            "brief": "C:\\Downloads\\PASTE_DEVIN_test-active.txt",
            "startedAt": "2026-11-11T12:00:00+00:00",
            "pid": 999999,
        }
        (run_folder / "meta.json").write_text(json.dumps(meta), encoding="utf-8")

        atif_data = {
            "schema_version": "1.7",
            "steps": [
                {
                    "source": "agent",
                    "step_id": 1,
                    "tool_calls": [{"function_name": "bash", "arguments": {"command": "dir"}}],
                    "metrics": {"prompt_tokens": 100, "cached_tokens": 50, "completion_tokens": 20},
                },
                {
                    "source": "agent",
                    "step_id": 2,
                    "tool_calls": [{"function_name": "write", "arguments": {"file_path": "test.txt"}}],
                    "metrics": {"prompt_tokens": 100, "cached_tokens": 50, "completion_tokens": 20},
                },
            ],
        }
        (run_folder / "conversation.export").write_text(json.dumps(atif_data), encoding="utf-8")

        circ = DevinCircumstance(run_folder)
        self.assertEqual(circ.total_steps, 2)
        self.assertEqual(circ.recent_tool, "write:test.txt")
        self.assertAlmostEqual(circ.cache_pct, 33.3, places=1)

    def test_supervisor_fleet_collection(self):
        run_folder = self.runs_dir / "20261111-120000_PASTE_DEVIN_sample_001"
        run_folder.mkdir(parents=True)
        (run_folder / "meta.json").write_text(json.dumps({"brief": "sample.txt"}), encoding="utf-8")

        supervisor = DevinSupervisor()
        supervisor.runs_dir = self.runs_dir
        supervisor.locks_dir = self.locks_dir

        fleet = supervisor.get_fleet_circumstances()
        self.assertEqual(len(fleet), 1)
        self.assertEqual(fleet[0].brief_name, "sample.txt")

    def test_stop_no_retry_guard_for_401_403_429(self):
        for code, reason in (("401", "401 unauthorized"), ("403", "HTTP 403 forbidden"), ("429", "HTTP 429 rate_limit")):
            run = self.runs_dir / f"stop-{code}"
            (run / "runner-output").mkdir(parents=True)
            (run / "meta.json").write_text(
                json.dumps({"pid": 44, "runDir": str(run), "brief": "t.md"}), encoding="utf-8")
            (run / "runner-output" / "run.json").write_text(json.dumps({
                "status": "failed", "exitCode": 1, "reason": reason,
                "processExit": {"confirmed": True}}), encoding="utf-8")
            circ = DevinCircumstance(run)
            self.assertEqual(circ.circumstance_code, "STOP_NO_RETRY", reason)
            self.assertTrue(circ.stop_no_retry)
            self.assertEqual(circ.health_action, "STOP_NO_RETRY")
            self.assertIsNone(circ.continuation)

    def test_watch_reports_stop_no_retry_once_without_retry(self):
        circ = DevinCircumstance(self.runs_dir / "stopwatch")
        circ.circumstance_code = "STOP_NO_RETRY"
        circ.is_terminal = True
        circ.stop_no_retry = True
        circ.exit_code = 1
        supervisor = DevinSupervisor()
        with mock.patch.object(supervisor, "get_fleet_circumstances", return_value=[circ]) as gfc, \
             mock.patch.object(supervisor, "reap_stale_and_dead_locks"), \
             mock.patch("agy_devin_supervisor.log_event"):
            out = io.StringIO()
            with redirect_stdout(out):
                rc = supervisor.watch_run("stopwatch", timeout_sec=60, poll_sec=0)
        self.assertEqual(rc, 1)
        self.assertEqual(gfc.call_count, 1)
        self.assertIn("NO-RETRY", out.getvalue().upper())

    def test_atif_degradation_signals_and_replaces_lineage(self):
        run = self.runs_dir / "degraded"
        run.mkdir()
        (run / "meta.json").write_text(json.dumps(
            {"pid": 44, "runDir": str(run), "brief": "t.md", "run_id": "run-degraded-1"}),
            encoding="utf-8")
        steps = [
            {"source": "agent", "step_id": i,
             "tool_calls": [{"function_name": f"tool{i}", "arguments": {}}],
             "metrics": {"prompt_tokens": 10000, "cached_tokens": 100, "completion_tokens": 50}}
            for i in range(1, 101)
        ]
        (run / "conversation.export").write_text(
            json.dumps({"schema_version": "1.7", "steps": steps}), encoding="utf-8")
        with mock.patch.object(DevinCircumstance, "_check_pid_alive", return_value=True), \
             mock.patch("agy_devin_supervisor._has_current_approval", return_value=False):
            circ = DevinCircumstance(run)
        self.assertEqual(circ.circumstance_code, "DEGRADED")
        self.assertIn("step_bloat_100", circ.atif_signals)
        self.assertTrue(any(s.startswith("cache_drop_") for s in circ.atif_signals))
        self.assertEqual(circ.health_action, "RECOMMEND_COMPACT_REPLACE")
        self.assertIsNotNone(circ.continuation)
        self.assertEqual(circ.continuation["replaces"], "run-degraded-1")
        self.assertIn("[replaces=run-degraded-1]", circ.continuation["goal"])
        self.assertIn("replaces=run-degraded-1", circ.continuation["context"])
        self.assertLessEqual(len(circ.continuation["context"]), 1200)

    def test_live_stall_signal_marks_stalled_with_lineage(self):
        run = self.runs_dir / "staller"
        run.mkdir()
        (run / "meta.json").write_text(
            json.dumps({"pid": 44, "runDir": str(run), "brief": "t.md"}), encoding="utf-8")
        steps = [
            {"source": "agent", "step_id": i,
             "tool_calls": [{"function_name": f"tool{i}", "arguments": {}}],
             "metrics": {"prompt_tokens": 100, "cached_tokens": 90, "completion_tokens": 10}}
            for i in range(1, 4)
        ]
        export = run / "conversation.export"
        export.write_text(json.dumps({"schema_version": "1.7", "steps": steps}), encoding="utf-8")
        old = time.time() - 900
        os.utime(export, (old, old))
        with mock.patch.object(DevinCircumstance, "_check_pid_alive", return_value=True), \
             mock.patch("agy_devin_supervisor._has_current_approval", return_value=False):
            circ = DevinCircumstance(run)
        self.assertEqual(circ.circumstance_code, "STALLED")
        self.assertTrue(any(s.startswith("live_stall_") for s in circ.atif_signals))
        self.assertEqual(circ.health_action, "RECOMMEND_COMPACT_REPLACE")
        self.assertIsNotNone(circ.continuation)

    def test_hot_loop_signal_and_health_action(self):
        run = self.runs_dir / "hotloop"
        run.mkdir()
        (run / "meta.json").write_text(
            json.dumps({"pid": 44, "runDir": str(run), "brief": "t.md"}), encoding="utf-8")
        steps = [
            {"source": "agent", "step_id": i,
             "tool_calls": [{"function_name": "bash", "arguments": {"command": "same"}}],
             "metrics": {"prompt_tokens": 100, "cached_tokens": 90, "completion_tokens": 10}}
            for i in range(1, 5)
        ]
        (run / "conversation.export").write_text(
            json.dumps({"schema_version": "1.7", "steps": steps}), encoding="utf-8")
        with mock.patch.object(DevinCircumstance, "_check_pid_alive", return_value=True), \
             mock.patch("agy_devin_supervisor._has_current_approval", return_value=False):
            circ = DevinCircumstance(run)
        self.assertEqual(circ.circumstance_code, "HOT_LOOP")
        self.assertIn("hot_loop_detected", circ.atif_signals)
        self.assertIn("hot_loop_detected", circ.circumstance_desc)
        self.assertEqual(circ.health_action, "RECOMMEND_COMPACT_REPLACE")

    def test_management_pass_surfaces_triage_fields(self):
        stop = DevinCircumstance(self.runs_dir / "a")
        stop.circumstance_code = "STOP_NO_RETRY"
        deg = DevinCircumstance(self.runs_dir / "b")
        deg.circumstance_code = "DEGRADED"
        deg.atif_signals = ["step_bloat_100"]
        deg.continuation = {"replaces": "b"}
        supervisor = DevinSupervisor()
        with mock.patch.object(supervisor, "get_fleet_circumstances", return_value=[stop, deg]), \
             mock.patch.object(supervisor, "reap_stale_and_dead_locks"), \
             mock.patch("agy_devin_supervisor.log_event"):
            res = supervisor.perform_management_pass()
        self.assertEqual(res["stop_no_retry_count"], 1)
        self.assertEqual(res["degraded_count"], 1)
        self.assertEqual(res["active_count"], 1)
        entries = {e["run"]: e for e in res["circumstances"]}
        self.assertEqual(entries["b"]["signals"], ["step_bloat_100"])
        self.assertEqual(entries["b"]["replaces"], "b")


if __name__ == "__main__":
    unittest.main()
