from __future__ import annotations

from pathlib import Path
import importlib.util
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import monotonic
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import grok_fleet_cadence as cadence


class CadenceTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name).resolve() / "bounded-task"
        self.folder.mkdir()
        self.store = cadence.Store(self.folder / "cadence")
        self.time = 100000.0
        clock = patch.object(cadence.time, "time", side_effect=lambda: self.time)
        clock.start()
        self.addCleanup(clock.stop)
        doc = patch.object(cadence, "checkpoint", return_value={"taskStatus": "active", "instructionRef": "test"})
        self.checkpoint = doc.start()
        self.addCleanup(doc.stop)

    def action(self, action, **values):
        args = dict(action=action, design=False, verify_task=None, slots=10, credit_limit=0,
                    lifetime_minutes=90, step_seconds=90, interval_minutes=10)
        return cadence.control(self.folder, SimpleNamespace(**(args | values)))

    def test_timer_reopened_does_not_reissue_and_status_is_passive(self):
        self.action("configure")
        first_due = self.time
        self.time += 15
        outcome = {"status": "LOCAL_ONLY", "modelCalls": 0}
        with patch.object(cadence, "advance_due", return_value=outcome) as advance:
            with self.store.mutex():
                with self.assertRaises(cadence.CoordError):
                    self.action("tick")
            advance.assert_not_called()
            self.assertEqual(self.action("tick")["cycles"], 1)
            self.assertEqual(self.action("status")["last"]["modelCalls"], 0)
            self.assertEqual(self.action("tick")["status"], "NOT_DUE")
            self.time = first_due + 601
            self.assertEqual(self.action("tick")["cycles"], 2)
            self.assertEqual(advance.call_count, 2)

    def test_armed_campaign_waits_for_one_hash_bound_activation(self):
        plan_hash = "a" * 64
        with patch.object(cadence, "check_plan", return_value=plan_hash), patch.object(cadence, "advance_due") as advance:
            state = self.action("configure", armed=True, design=True, verify_task="proof")
            self.assertEqual(state["mode"], "armed")
            self.assertEqual(self.action("tick")["workInvocations"], 0)
            advance.assert_not_called()
            with self.assertRaisesRegex(ValueError, "cadence_plan_digest_mismatch"):
                self.action("activate", expected_plan_sha256="b" * 64)
            self.time += 60
            activation = {"expected_plan_sha256": plan_hash, "activation_ref": "c" * 32}
            state = self.action("activate", **activation)
            self.assertEqual(state["mode"], "running")
            self.assertEqual(state["activationRef"], activation["activation_ref"])
            self.assertEqual(state["nextDueAt"], self.time)
            self.assertEqual(state["until"], self.time + 90 * 60)
            self.assertEqual(self.action("activate", **activation)["activatedAt"], self.time)
            with self.assertRaisesRegex(ValueError, "cadence_already_activated"):
                self.action("activate", expected_plan_sha256=plan_hash, activation_ref="d" * 32)

    def test_armed_campaign_rejects_run_without_a_designated_plan(self):
        with self.assertRaisesRegex(ValueError, "cadence_armed_plan_required"):
            self.action("configure", armed=True)

    def test_armed_campaign_waits_for_native_account_recovery_before_submission(self):
        cadence.save(self.folder / "fleet.plan.json", {"tasks": [{"worker": "proof", "access": "read-only",
                     "goal": "Check the pinned plan.", "acceptance": ["Check the plan -> PASS"]}]})
        state = self.action("configure", armed=True, design=True, verify_task="proof")
        self.action("activate", expected_plan_sha256=state["planSha256"])
        pool = {"ok": True, "schema": "managed-agent-pool.v1", "devin": {"accountPaused": True}}
        with patch.object(cadence, "design_step", return_value=True), patch("grok_devin_fleet.run_tool", return_value=pool) as status, \
                patch.object(cadence, "run_fleet") as fleet:
            self.assertEqual(self.action("tick")["last"]["status"], "WAIT_PROVIDER_RECOVERY")
            self.assertEqual(status.call_args.args[1], ["pool-status"])
            fleet.assert_not_called()

    def test_registered_armed_campaign_keeps_collecting_during_native_account_recovery(self):
        cadence.save(self.folder / "fleet.plan.json", {"tasks": [{"worker": "proof", "access": "read-only",
                     "goal": "Check the pinned plan.", "acceptance": ["Check the plan -> PASS"]}]})
        state = self.action("configure", armed=True, design=True, verify_task="proof")
        self.action("activate", expected_plan_sha256=state["planSha256"])
        cadence.save(self.folder / "fleet.fleet-progress.json", {
            "schema": cadence.SCHEMA, "planSha256": state["planSha256"], "instructionRef": state["instructionRef"],
        })
        with patch.object(cadence, "design_step", return_value=True), \
                patch.object(cadence, "native_admission_hold", return_value="WAIT_PROVIDER_RECOVERY") as status, \
                patch.object(cadence, "codex_subscription_ready", return_value=True), \
                patch.object(cadence, "run_fleet", return_value=({"status": "CONTINUE"}, {"exit": 0})) as fleet, \
                patch.object(cadence, "evidence", return_value={}):
            self.assertEqual(self.action("tick")["last"]["status"], "CONTINUE")
            status.assert_not_called()
            self.assertEqual(fleet.call_args.args[0][0], "advance")

    def test_resume_allows_one_exact_partial_design_with_an_accepted_native_receipt(self):
        cadence.save(self.folder / "fleet.plan.json", {"tasks": [{"worker": "proof", "access": "read-only",
                     "goal": "Check the pinned plan.", "acceptance": ["Check the plan -> PASS"]}]})
        state = self.action("configure", armed=True, design=True, verify_task="proof")
        state = self.action("activate", expected_plan_sha256=state["planSha256"])
        native = {"modelSeen": "gpt-6.2-sol", "childExit": 0, "accepted": True}
        state.update(mode="held", design={"state": "REVIEW_HOLD", "routeId": "exact", "receipt": native})
        cadence.save(self.store.state_path, state)
        row = {"route_id": "exact", "lane": "codex", "phase": "END", "state": "CODEX_PARTIAL",
               "decision": "CONTINUE_SAME_CHAT", "receipt_status": "PASS"}
        with patch("grok_devin_fleet.run_tool", return_value=row) as status, \
                patch.object(cadence, "design_receipt", return_value=native):
            resumed = self.action("resume")
            self.assertEqual(resumed["mode"], "running")
            self.assertEqual(resumed["design"], {"state": "READY",
                             "priorReview": {"routeId": "exact", "receipt": native}})
            resumed["mode"] = "held"
            resumed["design"].update(state="REVIEW_HOLD", routeId="other", receipt=native)
            cadence.save(self.store.state_path, resumed)
            with self.assertRaisesRegex(ValueError, "cadence_resume_requires_paused_unexpired"):
                self.action("resume")
            status.assert_called_once()

    def test_sol_plan_handoff_requires_native_evidence_and_supervisor_markers(self):
        state = {"taskId": "bounded-task", "planSha256": "a" * 64, "design": {"state": "READY"}}
        routed = {"ok": True, "route_id": "test-route"}
        with patch.object(cadence, "codex_subscription_ready", return_value=True), \
                patch("grok_devin_fleet._route_sol", return_value=routed) as submit:
            self.assertFalse(cadence.design_step({"goal": "Review the approved plan."}, state, lambda: None))
        task, handoff, _ = submit.call_args.args
        self.assertEqual(task["access"], "read-only")
        context = handoff["summary"]
        for required in ("RESULT: PASS", "ACCEPTANCE_JSON", "exit 0", "path:line", "LOOP_STATE: DONE"):
            self.assertIn(required, context)
        self.assertIn("a" * 64, context)

    def test_completion_wakes_once_before_adaptive_timer(self):
        plan = self.folder / "fleet.plan.json"
        cadence.save(plan, {"tasks": [{"worker": "proof", "access": "read-only",
                                    "goal": "Prove local pinned plan inspection.",
                                    "acceptance": ["Inspect approved files -> PASS"]}]})
        state = self.action("configure", verify_task="proof")
        rid = "20261130-090001-proof-123abc"
        cadence.save(self.folder / "fleet.fleet-progress.json", {
            "schema": cadence.SCHEMA, "planSha256": state["planSha256"], "instructionRef": "test",
            "jobs": {"proof": {"run_id": rid, "stage": "ACTIVE"}}})
        bridge = self.folder / "devin_sub.py"
        record = self.folder / "runs" / rid / "sub-run.json"
        foreign = record.parent.parent / "20261130-090001-other-123abc" / "sub-run.json"
        for path in (record, foreign):
            path.parent.mkdir(parents=True)
        cadence.save(record, {"id": rid, "state": "RUNNING"})
        outcome = {"status": "CONTINUE", "managed": {"counts": {"running": 1}, "jobs": []}}
        with patch("grok_devin_fleet.DEVIN_SUB", str(bridge)), \
             patch.object(cadence, "advance_due", return_value=outcome) as advance:
            first = self.action("tick", watching=True)
            self.assertEqual(first["last"]["wakeReason"], "timer")
            self.assertLess(first["nextDueAt"], self.time + 600)
            self.time += 1
            cadence.save(foreign, {"id": foreign.parent.name, "state": "DONE"})
            self.assertEqual(self.action("tick", watching=True)["status"], "NOT_DUE")
            cadence.save(record, {"id": rid, "state": "DONE", "verdict": "DONE"})
            second = self.action("tick", watching=True)
            self.assertEqual(second["last"]["wakeReason"], "worker_completion")
            cadence.save(record, {"id": rid, "state": "DONE", "verdict": "DONE", "storageRevision": 8})
            self.assertEqual(self.action("tick", watching=True)["status"], "NOT_DUE")
            self.assertEqual(advance.call_count, 2)
            self.time = second["nextDueAt"]
            third = self.action("tick", watching=True)
            self.assertEqual(third["last"]["wakeReason"], "timer")
            self.assertEqual(advance.call_count, 3)

    @unittest.skipUnless(sys.platform == "win32" and importlib.util.find_spec("win32file"),
                         "requires Windows directory notifications")
    def test_native_notification_wakes_before_timeout_on_atomic_receipt(self):
        record = self.folder / "sub-run.json"
        armed = Event()

        def publish():
            if armed.wait(2):
                cadence.save(record, {"state": "DONE"})

        producer = Thread(target=publish)
        producer.start()
        try:
            began = monotonic()
            cadence.wait_for_change([record.parent], 4, armed.set)
            self.assertLess(monotonic() - began, 3)
        finally:
            producer.join(timeout=3)
        self.assertEqual(cadence.object_file(record)["state"], "DONE")

    def test_watcher_survives_a_control_lock_and_observes_stop(self):
        stopped = {"status": "STOPPED", "mode": "stopped", "workInvocations": 0}
        with patch.object(cadence, "control", side_effect=[cadence.CoordError("state-lock-busy"), stopped]) as control, \
             patch.object(cadence, "bound_config", return_value={"mode": "stopped"}), \
             patch.object(cadence.time, "sleep") as wait:
            self.assertEqual(cadence.watch(self.folder, SimpleNamespace(action="watch")), stopped)
        self.assertEqual(control.call_count, 2)
        wait.assert_called_once_with(1)

    def test_terminal_unaccepted_fallbacks_hold_without_retrying(self):
        self.action("configure")
        jobs = [{"run_id": "one", "terminal": True, "stage": "NO_RESULT", "fallbackExited": True,
                 "returned": False, "awaitingLatePublication": False},
                {"run_id": None, "stage": "READY"}]
        outcome = {"status": "HOLD", "managed": {"jobs": jobs}}
        with patch.object(cadence, "advance_due", return_value=outcome) as advance:
            result = self.action("tick", watching=True)
            self.assertEqual(result["mode"], "held")
            self.assertEqual(result["last"]["reason"], "fallback_results_unaccepted")
            self.time += 600
            self.assertEqual(self.action("tick", watching=True)["status"], "HELD")
            advance.assert_called_once()

    def test_fallback_hold_keeps_waiting_for_live_or_late_publication(self):
        finished = {"run_id": "one", "terminal": True, "stage": "NO_RESULT", "fallbackExited": True,
                    "returned": False, "awaitingLatePublication": False}
        for other in ({"run_id": "two", "terminal": False, "stage": "ACTIVE"},
                      {**finished, "run_id": "two", "awaitingLatePublication": True},
                      {**finished, "run_id": "two", "returned": True},
                      {**finished, "run_id": "two", "stage": "REVIEW"}):
            with self.subTest(other=other):
                self.assertFalse(cadence.exhausted_fallbacks(
                    {"status": "HOLD", "managed": {"jobs": [finished, other]}}))

    def test_interrupted_cycle_preserves_due_and_does_not_replay(self):
        self.action("configure")
        with patch.object(cadence, "advance_due", side_effect=OSError("stopped")):
            with self.assertRaises(OSError):
                self.action("tick")
        self.assertEqual(self.action("status")["last"]["status"], "TICK_STARTED")
        with patch.object(cadence, "advance_due") as advance:
            self.assertEqual(self.action("tick")["status"], "NOT_DUE")
            advance.assert_not_called()
        self.time += 600
        with patch.object(cadence, "advance_due", return_value={"status": "LOCAL_ONLY"}):
            recovered = self.action("tick")
        self.assertEqual([(row["cycle"], row["status"]) for row in recovered["history"]],
                         [(1, "TICK_INTERRUPTED"), (2, "LOCAL_ONLY")])
        self.assertEqual(recovered["nextDueAt"], self.time + 600)

    def test_slot_change_preserves_manifest_binding_and_due_time(self):
        plan = self.folder / "fleet.plan.json"
        cadence.save(plan, {"tasks": [{"worker": "proof", "access": "read-only",
                                    "goal": "Prove local pinned plan inspection.",
                                    "acceptance": ["Inspect approved files -> PASS"]}]})
        first = self.action("configure", slots=3, verify_task="proof")
        self.assertEqual(first["slots"], 10)
        self.assertEqual(first["admissionSlots"], 3)
        self.action("pause")
        with self.assertRaisesRegex(ValueError, "slots_required"):
            self.action("slots", slots=None)
        changed = self.action("slots", slots=6)
        for field in ("slots", "nextDueAt", "planSha256", "until", "cycles", "creditLimit"):
            self.assertEqual(changed[field], first[field])
        self.assertEqual(changed["mode"], "paused")
        self.assertEqual(changed["admissionSlots"], 6)
        state = self.action("resume")
        with patch.object(cadence, "codex_subscription_ready", return_value=True), \
             patch.object(cadence, "run_fleet", return_value=({}, {"exit": 0})) as fleet:
            cadence.advance_due(self.folder, state, lambda: None)
        argv = fleet.call_args.args[0]
        self.assertEqual(argv[argv.index("--slots") + 1], "10")
        self.assertEqual(argv[argv.index("--admission-slots") + 1], "6")

    def test_old_manifest_ceiling_caps_slot_updates(self):
        self.action("configure")
        state = self.action("status")
        state.pop("admissionSlots", None)
        state["slots"] = 3
        cadence.save(self.store.state_path, state)
        with self.assertRaisesRegex(ValueError, "slots_exceed_bound"):
            self.action("slots", slots=4)
        self.assertEqual(self.action("slots", slots=2)["admissionSlots"], 2)

    def test_timeout_returns_while_descendant_has_stdout(self):
        ready = self.folder / "child-ready"
        command = (
            "import pathlib, subprocess, sys, time; "
            "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(5)']); "
            "pathlib.Path(sys.argv[1]).touch(); time.sleep(5)"
        )
        popen = subprocess.Popen
        with patch.object(cadence.subprocess, "Popen", side_effect=lambda _, **kwargs: popen(
                [sys.executable, "-B", "-c", command, str(ready)], **kwargs)):
            result, process = cadence.run_fleet([], 1.5)
        self.assertTrue(ready.is_file(), "the child must launch its descendant before the timeout")
        self.assertEqual(result["reason"], "cadence_step_timeout")
        self.assertGreater(process["pid"], 0)
        self.assertNotEqual(process["exit"], 0)
        self.assertLess(process["elapsedMs"], 4000)

    def test_controls_leave_existing_runs_and_prevent_next_launch(self):
        self.action("configure")
        self.action("pause")
        self.assertEqual(self.action("tick")["status"], "PAUSED")
        self.action("interval", interval_minutes=30)
        self.assertEqual(self.action("status")["nextDueAt"], self.time + 1800)
        self.action("resume")
        self.assertEqual(self.action("status")["nextDueAt"], self.time)
        self.assertEqual(self.action("budget", lifetime_minutes=20)["until"], self.time + 1200)
        self.assertEqual(self.action("status")["nextDueAt"], self.time)
        self.action("stop")
        self.assertEqual(self.action("tick"), {"status": "STOPPED", "mode": "stopped", "workInvocations": 0})
        with self.assertRaisesRegex(ValueError, "resume_requires"):
            self.action("resume")
        with self.assertRaisesRegex(ValueError, "pause_requires"):
            self.action("pause")

    def test_local_check_passes_through_verified_tool_without_model(self):
        self.action("configure")
        with patch("grok_scoped_exec.run_action", return_value={"ownerOutputVerified": True, "childExit": 0}) as local, \
             patch.object(cadence, "run_fleet") as fleet:
            out = self.action("tick")["last"]
        self.assertEqual(out["status"], "LOCAL_ONLY")
        self.assertEqual(out["modelCalls"], 0)
        local.assert_called_once_with("git-status", None)
        fleet.assert_not_called()
        self.time += 601
        with patch("grok_scoped_exec.run_action", return_value={"ownerOutputVerified": True, "childExit": 3}):
            self.assertEqual(self.action("tick")["last"]["status"], "LOCAL_HOLD")

    def test_owner_plan_binding_and_free_cap_precede_dispatch(self):
        plan = self.folder / "fleet.plan.json"
        spec = {"worker": "proof", "access": "read-only", "goal": "Prove local pinned plan inspection.",
                "acceptance": ["Inspect the approved files -> PASS"]}
        cadence.save(plan, {"tasks": [spec]})
        state = self.action("configure", verify_task="proof")
        self.assertEqual(self.action("check-plan")["planSha256"], state["planSha256"])
        manifest = self.folder / "fleet.fleet-progress.json"
        with cadence.Store(manifest.with_name(manifest.name + ".supervisor")).mutex(), \
             patch.object(cadence, "codex_subscription_ready", return_value=True), \
             patch.object(cadence, "run_fleet") as fleet:
            with self.assertRaises(cadence.CoordError):
                cadence.advance_due(self.folder, state, lambda: None)
            fleet.assert_not_called()
        cadence.save(plan, {"tasks": [{**spec, "worker": "foreign"}]})
        with patch.object(cadence, "run_fleet") as fleet:
            self.assertEqual(self.action("tick")["last"]["status"], "PLAN_HOLD")
            fleet.assert_not_called()

    def test_billing_observation_keeps_explicit_zero_distinct_from_unknown(self):
        self.assertIsNone(cadence.billing_observation({"costTier": "Free"})["chargedAmount"])
        self.assertEqual(cadence.billing_observation({"chargeObserved": True, "chargedAmount": 0})["chargedAmount"], 0)
        self.assertIsNone(cadence.billing_observation({"chargeObserved": True, "chargedAmount": False})["chargedAmount"])
        self.assertEqual(cadence.elapsed_seconds({"startedAt": "2026-11-30 10:00:00 KST",
                                                 "endedAt": "2026-11-30 10:00:47 KST"}), 47.0)

    def test_configure_again_keeps_cycle_and_expiry_without_reset(self):
        original = self.action("configure")
        self.time += 50
        self.assertEqual(self.action("configure")["until"], original["until"])
        with self.assertRaisesRegex(ValueError, "binding_mismatch"):
            self.action("configure", slots=5)

    def test_sol_cpu_queue_advances_exact_route_without_replaying_ambiguous_delivery(self):
        design = {"state": "ACTIVE", "routeId": "test-route"}
        state = {"design": design}
        row = {"route_id": "test-route", "lane": "codex", "decision": "HOLD_NO_REDISPATCH"}
        with patch("grok_devin_fleet.run_tool", side_effect=[
            {**row, "phase": "ADMISSION_PENDING", "state": "CPU_PENDING"}, {},
            {**row, "phase": "DELIVERY_PENDING", "state": "CPU_DISPATCHING"},
            {**row, "phase": "DELIVERY_PENDING", "state": "DELIVERY_UNKNOWN"},
        ]) as dispatcher:
            self.assertFalse(cadence.design_step({}, state, lambda: None))
            self.assertEqual(design["state"], "ACTIVE")
            self.assertFalse(cadence.design_step({}, state, lambda: None))
            self.assertEqual(design["state"], "ACTIVE")
            self.assertFalse(cadence.design_step({}, state, lambda: None))
            self.assertEqual(design["state"], "REVIEW_HOLD")
            self.assertEqual([call.args[1] for call in dispatcher.call_args_list], [
                ["status", "test-route", "--observe"], ["status", "test-route"],
                ["status", "test-route", "--observe"], ["status", "test-route", "--observe"],
            ])


if __name__ == "__main__":
    unittest.main()
