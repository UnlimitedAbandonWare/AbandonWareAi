#!/usr/bin/env python3
"""test_grok_devin_supervisor_bridge.py — Unit tests for the Grok DevinSupervisor bridge.

All filesystem and subprocess effects are mocked: no locks are reaped, no
processes are killed, and devin_sub's queue is never ticked.
"""
from __future__ import annotations

import io
import json
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import grok_devin_supervisor_bridge as bridge


def _circ(name="run-a", brief="b.txt", code="RUNNING_ACTIVE", desc="working",
          steps=1, pid=1234, cache=12.5, terminal=False, exit_code=None):
    return SimpleNamespace(
        name=name, brief_name=brief, circumstance_code=code, circumstance_desc=desc,
        total_steps=steps, pid=pid, status="running", cache_pct=cache,
        idle_sec=0.0, elapsed_min=1.5, exit_code=exit_code, verdict="DONE" if terminal else "",
        is_terminal=terminal, run_dir=Path("x") / name,
    )


class TestPulse(unittest.TestCase):
    def setUp(self):
        self.supervisor = mock.Mock()

    def test_table_capped_at_25_lines(self):
        self.supervisor.get_fleet_circumstances.return_value = [
            _circ(name=f"run-{i}", code="RUNNING_ACTIVE") for i in range(60)
        ]
        out = io.StringIO()
        with redirect_stdout(out):
            rc = bridge.cmd_pulse(self.supervisor, as_json=False)
        self.assertEqual(rc, 0)
        lines = out.getvalue().splitlines()
        self.assertLessEqual(len(lines), 25)
        self.assertTrue(lines[-1].startswith("... (+"))
        self.assertIn("Circumstance", lines[0])

    def test_table_fits_and_counts_active(self):
        self.supervisor.get_fleet_circumstances.return_value = [
            _circ(code="RUNNING_ACTIVE"), _circ(name="r2", code="COMPLETED_PASS", terminal=True),
        ]
        out = io.StringIO()
        with redirect_stdout(out):
            bridge.cmd_pulse(self.supervisor)
        lines = out.getvalue().splitlines()
        self.assertEqual(lines[-1], "tracked=2 active=1")

    def test_json_payload(self):
        self.supervisor.get_fleet_circumstances.return_value = [_circ()]
        out = io.StringIO()
        with redirect_stdout(out):
            rc = bridge.cmd_pulse(self.supervisor, as_json=True)
        self.assertEqual(rc, 0)
        data = json.loads(out.getvalue())
        self.assertTrue(data["ok"])
        self.assertEqual(data["command"], "pulse")
        self.assertEqual(data["tracked"], 1)
        self.assertEqual(data["circumstances"][0]["code"], "RUNNING_ACTIVE")


class TestManageReap(unittest.TestCase):
    def setUp(self):
        self.supervisor = mock.Mock()

    def test_manage_json(self):
        self.supervisor.perform_management_pass.return_value = {
            "total_tracked": 2, "active_count": 1, "stalled_count": 0,
            "hot_loop_count": 0, "completed_count": 1,
            "circumstances": [{"run": "r", "brief": "b", "code": "RUNNING_ACTIVE",
                               "desc": "d", "steps": 3, "elapsed_min": 2.0}],
        }
        out = io.StringIO()
        with redirect_stdout(out):
            rc = bridge.cmd_manage(self.supervisor, as_json=True)
        self.assertEqual(rc, 0)
        data = json.loads(out.getvalue())
        self.assertTrue(data["ok"])
        self.assertEqual(data["result"]["active_count"], 1)
        self.supervisor.perform_management_pass.assert_called_once_with()

    def test_manage_table_capped(self):
        self.supervisor.perform_management_pass.return_value = {
            "total_tracked": 50, "active_count": 50, "stalled_count": 0,
            "hot_loop_count": 0, "completed_count": 0,
            "circumstances": [{"run": f"r{i}", "brief": f"b{i}", "code": "RUNNING_ACTIVE",
                               "desc": "d", "steps": i, "elapsed_min": i} for i in range(50)],
        }
        out = io.StringIO()
        with redirect_stdout(out):
            bridge.cmd_manage(self.supervisor)
        self.assertLessEqual(len(out.getvalue().splitlines()), 25)

    def test_reap_success_and_failure(self):
        self.supervisor.reap_stale_and_dead_locks.return_value = 0
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(bridge.cmd_reap(self.supervisor, as_json=True), 0)
        self.assertTrue(json.loads(out.getvalue())["ok"])
        self.supervisor.reap_stale_and_dead_locks.assert_called_once_with(force=True)

        self.supervisor.reap_stale_and_dead_locks.return_value = 3
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(bridge.cmd_reap(self.supervisor, as_json=True), 1)
        data = json.loads(out.getvalue())
        self.assertFalse(data["ok"])
        self.assertEqual(data["reapExitCode"], 3)


class TestApprovalsBatch(unittest.TestCase):
    def setUp(self):
        self.ds = mock.Mock()

    def test_approvals_requires_input(self):
        out = io.StringIO()
        with redirect_stdout(out):
            rc = bridge.cmd_approvals(devin_sub=self.ds, as_json=True)
        self.assertEqual(rc, 1)
        self.assertFalse(json.loads(out.getvalue())["ok"])
        self.ds.approval_rollup.assert_not_called()

    def test_approvals_rollup_passive(self):
        self.ds.approval_rollup.return_value = {
            "ok": True, "runCount": 2, "observedRequests": 3,
            "observedPendingRequests": 1, "observedPendingCommandRequests": 1,
            "runs": [{"run_id": "20261125-1-a", "status": "OBSERVED",
                      "observedPendingRequests": 1, "observedPendingCommandRequests": 1}],
        }
        out = io.StringIO()
        with redirect_stdout(out):
            rc = bridge.cmd_approvals(run_ids=["20261125-1-a", "20261125-1-b"],
                                      devin_sub=self.ds, as_json=True)
        self.assertEqual(rc, 0)
        self.ds.approval_rollup.assert_called_once_with(["20261125-1-a", "20261125-1-b"])
        data = json.loads(out.getvalue())
        self.assertEqual(data["result"]["observedPendingRequests"], 1)

    def test_approvals_rollup_failure_maps_exit(self):
        self.ds.approval_rollup.return_value = {"ok": False, "reason": "full Devin run ID required"}
        with redirect_stdout(io.StringIO()):
            self.assertEqual(bridge.cmd_approvals(run_ids=["bad"], devin_sub=self.ds), 1)

    def test_approvals_trace_path(self):
        self.ds.observe_approvals.return_value = {"status": "OBSERVED", "observedRequests": 2,
                                                  "observedPendingRequests": 0,
                                                  "observedPendingCommandRequests": 0}
        out = io.StringIO()
        with redirect_stdout(out):
            rc = bridge.cmd_approvals(acp_trace="trace.jsonl", devin_sub=self.ds, as_json=True)
        self.assertEqual(rc, 0)
        self.ds.observe_approvals.assert_called_once_with("trace.jsonl")
        self.assertTrue(json.loads(out.getvalue())["ok"])

    def test_batch_requires_run_id(self):
        with redirect_stdout(io.StringIO()):
            self.assertEqual(bridge.cmd_batch(devin_sub=self.ds), 1)
        self.ds.batch_status.assert_not_called()

    def test_batch_table_and_json(self):
        self.ds.batch_status.return_value = {
            "ok": True,
            "counts": {"requested": 1, "registered": 1, "queued": 0, "started": 1,
                       "terminal": 1, "returned": 1, "accepted": 1},
            "runs": [{"run_id": "20261125-1-a", "state": "DONE", "terminal": True,
                      "accepted": True, "acceptanceStatus": "PASS", "verdict": "DONE"}],
        }
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(bridge.cmd_batch(run_ids=["20261125-1-a"], devin_sub=self.ds, as_json=True), 0)
        data = json.loads(out.getvalue())
        self.assertEqual(data["result"]["counts"]["accepted"], 1)

        out = io.StringIO()
        with redirect_stdout(out):
            bridge.cmd_batch(run_ids=["20261125-1-a"], devin_sub=self.ds)
        lines = out.getvalue().splitlines()
        self.assertLessEqual(len(lines), 25)
        self.assertIn("accepted=1", lines[0])
        self.assertIn("DONE", lines[-1])


class _FakeClock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def advance(self, s):
        self.t += s


class TestWatch(unittest.TestCase):
    def setUp(self):
        self.supervisor = mock.Mock()
        self.clock = _FakeClock()
        self.sleep = mock.Mock(side_effect=lambda s: self.clock.advance(s))

    def test_json_watch_terminal_pass(self):
        seq = [
            [_circ(code="RUNNING_ACTIVE", steps=1)],
            [_circ(code="RUNNING_ACTIVE", steps=2)],
            [_circ(code="COMPLETED_PASS", terminal=True, exit_code=0, steps=3)],
        ]
        self.supervisor.get_fleet_circumstances.side_effect = seq
        out = io.StringIO()
        with redirect_stdout(out):
            rc = bridge._watch_json(self.supervisor, "run-a", timeout_sec=30, poll_sec=5,
                                    clock=self.clock, sleep=self.sleep)
        self.assertEqual(rc, 0)
        events = [json.loads(l) for l in out.getvalue().splitlines()]
        self.assertEqual(events[-1]["code"], "COMPLETED_PASS")
        self.assertTrue(events[-1]["final"])
        self.assertEqual([e["steps"] for e in events[:-1]], [1, 2])

    def test_json_watch_terminal_fail_exit_code(self):
        self.supervisor.get_fleet_circumstances.return_value = [
            _circ(code="COMPLETED_FAIL", terminal=True, exit_code=4)
        ]
        with redirect_stdout(io.StringIO()):
            rc = bridge._watch_json(self.supervisor, "run-a", 10, 1,
                                    clock=self.clock, sleep=self.sleep)
        self.assertEqual(rc, 4)

    def test_json_watch_timeout_returns_8(self):
        self.supervisor.get_fleet_circumstances.return_value = []
        out = io.StringIO()
        with redirect_stdout(out):
            rc = bridge._watch_json(self.supervisor, "missing", timeout_sec=10, poll_sec=5,
                                    clock=self.clock, sleep=self.sleep)
        self.assertEqual(rc, 8)
        self.assertTrue(json.loads(out.getvalue().splitlines()[-1])["final"])

    def test_table_watch_delegates(self):
        self.supervisor.watch_run.return_value = 0
        self.assertEqual(bridge.cmd_watch(self.supervisor, "x", 30, 2, as_json=False), 0)
        self.supervisor.watch_run.assert_called_once_with("x", timeout_sec=30, poll_sec=2)


class TestSafetyAndSelfTest(unittest.TestCase):
    def test_views_never_answer_prompts_or_reap_processes(self):
        supervisor = mock.Mock()
        supervisor.get_fleet_circumstances.return_value = [_circ()]
        supervisor.perform_management_pass.return_value = {"circumstances": []}
        supervisor.reap_stale_and_dead_locks.return_value = 0
        supervisor.watch_run.return_value = 0
        with redirect_stdout(io.StringIO()):
            bridge.cmd_pulse(supervisor)
            bridge.cmd_manage(supervisor)
            bridge.cmd_reap(supervisor)
            bridge.cmd_watch(supervisor, "x", 1, 1)
        supervisor.unblock_console_prompts.assert_not_called()
        supervisor.ensure_auto_approve_daemon.assert_not_called()
        # The bridge must stay passive: only the dedicated reap path may touch locks.
        self.assertEqual(supervisor.reap_stale_and_dead_locks.call_count, 1)

    def test_main_routes_approvals_without_supervisor(self):
        ds = mock.Mock()
        ds.approval_rollup.return_value = {"ok": True, "runCount": 1,
                                           "observedRequests": 0, "observedPendingRequests": 0,
                                           "observedPendingCommandRequests": 0, "runs": []}
        out = io.StringIO()
        with mock.patch.object(bridge, "_devin_sub_module", return_value=ds), \
             mock.patch.object(bridge, "_supervisor_module") as sup_mod, \
             redirect_stdout(out):
            rc = bridge.main(["approvals", "--run-id", "20261125-1-a", "--json"])
        self.assertEqual(rc, 0)
        sup_mod.assert_not_called()
        self.assertTrue(json.loads(out.getvalue())["ok"])

    def test_main_error_is_json_not_traceback(self):
        with mock.patch.object(bridge, "_supervisor_module", side_effect=RuntimeError("boom")):
            out = io.StringIO()
            with redirect_stdout(out):
                rc = bridge.main(["pulse", "--json"])
        self.assertEqual(rc, 1)
        self.assertFalse(json.loads(out.getvalue())["ok"])

    def test_self_test_json_ok(self):
        out = io.StringIO()
        with redirect_stdout(out):
            rc = bridge.cmd_self_test(as_json=True)
        self.assertEqual(rc, 0)
        data = json.loads(out.getvalue())
        self.assertTrue(data["ok"])
        self.assertTrue(all(c["ok"] for c in data["checks"]))

    def test_main_self_test(self):
        out = io.StringIO()
        with redirect_stdout(out):
            rc = bridge.main(["self-test", "--json"])
        self.assertEqual(rc, 0)
        self.assertTrue(json.loads(out.getvalue())["ok"])


if __name__ == "__main__":
    unittest.main()
