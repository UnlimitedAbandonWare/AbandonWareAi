from __future__ import annotations

import hashlib
import json
import os
import datetime as dt
from pathlib import Path
import subprocess
import sys
import time
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock, patch

import devin_fleet_orchestrate as fleet
import devin_fleet_progress as progress
import devin_fleet_rebalancer as rebalancer
import fleet_context_policy as context_policy


def task(name, **extra):
    return {"worker": name, "title": name, "goal": f"Perform the isolated {name} check.",
            "access": "read-only", "acceptance": ["synthetic check -> PASS"], **extra}


def run_id(name):
    return f"20261127-120000-{name}-abcdef"


class FleetProgressTests(unittest.TestCase):
    def test_stopped_campaign_observes_runtime_receipt_and_defers_verify_until_active(self):
        target = "main/java/Fixture.java"
        patch.object(fleet, "REPO_ROOT", self.root).start()
        self.write_plan(task("runtime", access="edit", allowed_paths=[target]))
        self.assertEqual(self.advance()[0], 0)
        self.complete("runtime")
        rid = run_id("runtime")
        self.receipts[rid]["verifies"] = [{"state": "DONE", "accepted": True}]
        digest = "a" * 64
        self.receipts[rid]["result_json"]["changedFiles"] = [{"path": target, "sha256": digest}]
        campaign = {"campaignId": "fixture", "executionOwner": "codex", "status": "STOPPED"}
        args = fleet.build_parser().parse_args([
            "advance", "--plan", str(self.plan), "--manifest", str(self.manifest),
            "--store", str(self.root / "coord"),
        ])
        with patch.object(progress.campaign_command, "campaign_store_for_wave", return_value=MagicMock()), \
                patch.object(progress.campaign_command, "bound_wave_state", return_value=campaign), \
                patch("vibe_chat_autorefresh.scoped_postimages", return_value={target.lower(): digest}), \
                patch.object(fleet, "run_process", side_effect=self.local_coordinator) as coordinator:
            self.queried.clear()
            stopped = progress.tick(self.manifest, args, fleet)
            coordinator.assert_not_called()
            self.assertEqual(self.queried, [("status", [rid]), ("result", [rid])])
            job = stopped["jobs"]["runtime"]
            self.assertEqual((job["stage"], job["run_id"], job["released"]), ("RELEASE_PENDING", rid, False))
            self.assertEqual(job["resultSha256"], progress.result_digest(self.receipts[rid]["result_json"]))

            campaign["status"] = "RUNNING"
            resumed = progress.tick(self.manifest, args, fleet)["jobs"]["runtime"]
            self.assertEqual([call.args[0][3] for call in coordinator.call_args_list], ["enqueue-verify"])
            central = progress.coord.Store(args.store).load()
            self.assertEqual(central["claims"], [])
            ticket, = central["verifyQueue"]
            self.assertEqual((resumed["stage"], resumed["run_id"], resumed["verifyTicketId"]),
                             ("PASS", rid, ticket["id"]))
            self.assertEqual(resumed["releaseReceipt"], ticket["releaseReceipt"])

    def test_stopped_campaign_defers_context_replacement_and_preserves_original_id(self):
        self.bind()
        self.write_plan(task("runtime"))
        self.assertEqual(self.advance("--instruction-ref", self.instruction)[0], 0)
        rid = run_id("runtime")
        self.complete("runtime", accepted=False, state="FAILED", reason="context overflow")
        row = self.states[rid]
        row.update(devin_run_dir=str(self.root / "managed-run"), dispatchRunId="recorder-run")
        Path(row["devin_run_dir"]).mkdir()
        self.recorder(row)
        campaign = {"campaignId": "fixture", "executionOwner": "codex", "status": "STOPPED"}
        args = fleet.build_parser().parse_args([
            "advance", "--plan", str(self.plan), "--manifest", str(self.manifest),
            "--store", str(self.root / "coord"), "--instruction-ref", self.instruction,
        ])
        with patch.object(progress.campaign_command, "campaign_store_for_wave", return_value=MagicMock()), \
                patch.object(progress.campaign_command, "bound_wave_state", return_value=campaign):
            stopped = progress.tick(self.manifest, args, fleet)["jobs"]["runtime"]
        self.assertEqual((stopped["stage"], stopped["run_id"]), ("REVIEW", rid))
        self.assertNotIn("priorAttempt", stopped)
        self.assertEqual(stopped["resultSha256"], progress.result_digest(self.receipts[rid]["result_json"]))
        self.assertEqual(self.dispatched, ["runtime"])

    def test_host_admission_zero_runs_sol_without_registering_or_moving_existing_id(self):
        import sol62_fallback_executor as sol

        rid = run_id("existing")
        self.write_plan(task("existing", existing_run_id=rid), task("fresh", priority=0))
        args = fleet.build_parser().parse_args([
            "advance", "--plan", str(self.plan), "--manifest", str(self.manifest),
            "--store", str(self.root / "coord"), "--auto-sol-fallback", "--max-sol-fallback", "1",
        ])
        args._devin_capacity_fn = lambda: {"effectiveModelCap": 20, "reason": "configured_ceiling"}
        args._host_resources_fn = lambda: {"cpuPercent": 88.0, "freeRamGB": 24.0}
        args._cpu_percent_fn = lambda: 20.0
        args._active_codex_fn = lambda: 0
        args._free_ram_fn = lambda: 24.0
        with patch.object(sol, "run_sol62_fallback_job", return_value={"stage": "PASS"}) as run:
            state = progress.tick(self.manifest, args, fleet)
        self.assertEqual(state["hostBudget"]["effectiveSlots"], 0)
        self.assertEqual(state["devinRecoveryState"]["effectiveModelCap"], 20)
        self.assertEqual(self.dispatched, [])
        self.assertEqual(state["jobs"]["existing"]["run_id"], rid)
        self.assertEqual(state["jobs"]["existing"]["stage"], "ACTIVE")
        self.assertEqual(state["jobs"]["fresh"]["stage"], "PASS")
        run.assert_called_once()

        args._host_resources_fn = lambda: {"cpuPercent": 20.0, "freeRamGB": 24.0}
        with patch.object(sol, "run_sol62_fallback_job") as recovered:
            after = progress.tick(self.manifest, args, fleet)
        recovered.assert_not_called()
        self.assertEqual(after["jobs"]["fresh"]["stage"], "PASS")
        self.assertEqual(after["jobs"]["existing"]["run_id"], rid)
        self.assertEqual(self.dispatched, [])

    def test_capacity_snapshot_distinguishes_unconfirmed_and_confirmed_zero(self):
        self.write_plan(task("fresh"))
        args = fleet.build_parser().parse_args([
            "advance", "--plan", str(self.plan), "--manifest", str(self.manifest),
            "--store", str(self.root / "coord"), "--auto-sol-fallback",
        ])
        for reason, unconfirmed in (("state_unconfirmed", True), ("model_cooldown_wait", False)):
            with self.subTest(reason=reason):
                args._devin_capacity_fn = lambda: {"effectiveModelCap": 0, "reason": reason,
                                                   "stateUnconfirmed": unconfirmed}
                with patch.object(progress, "apply_sol62_fallback_tick", return_value=False) as fallback:
                    state = progress.tick(self.manifest, args, fleet)
                self.assertEqual(state["devinRecoveryState"]["reason"], reason)
                self.assertIs(state["devinRecoveryState"]["stateUnconfirmed"], unconfirmed)
                self.assertIs(fallback.call_args.args[7]["stateUnconfirmed"], unconfirmed)
        self.assertEqual(self.dispatched, [])

    def test_fair_share_wait_preserves_ready_without_takeover(self):
        import devin_fleet_supervisor_helper as helper
        import sol62_fallback_executor as sol

        self.write_plan(task("fresh"))
        args = fleet.build_parser().parse_args([
            "advance", "--plan", str(self.plan), "--manifest", str(self.manifest),
            "--store", str(self.root / "coord"), "--auto-sol-fallback",
        ])
        args._devin_capacity_fn = lambda: {"effectiveModelCap": 12, "reason": "configured_ceiling"}
        args._skip_fair_share = True
        args._host_resources_fn = lambda: {}
        with patch.object(helper, "compute_dynamic_devin_budget", return_value={
            "effectiveSlots": 0, "reason": "fair_share_wait",
        }), patch.object(sol, "classify_fallback_eligibility") as classify:
            state = progress.tick(self.manifest, args, fleet)
        classify.assert_not_called()
        self.assertEqual(state["nativeAdmissionHold"], "fair_share_wait")
        self.assertEqual(state["jobs"]["fresh"]["stage"], "READY")
        self.assertEqual(self.dispatched, [])

    def test_fallback_recheck_preserves_new_native_registration(self):
        import sol62_fallback_executor as sol

        self.write_plan(task("fresh"))
        args = fleet.build_parser().parse_args([
            "advance", "--plan", str(self.plan), "--manifest", str(self.manifest),
            "--store", str(self.root / "coord"), "--auto-sol-fallback",
        ])
        args._devin_capacity_fn = lambda: {"effectiveModelCap": 0, "reason": "model_cooldown_wait"}
        args._cpu_percent_fn = lambda: 20.0
        args._active_codex_fn = lambda: 0
        args._free_ram_fn = lambda: 24.0

        def foreign_registration(*_args, refresh_candidate, **_kwargs):
            doc = json.loads(self.manifest.read_text(encoding="utf-8"))
            doc["jobs"]["fresh"].update(stage="ACTIVE", executor="devin", run_id=run_id("fresh"))
            progress.save(self.manifest, doc)
            self.assertIsNone(refresh_candidate())
            return {"stage": "PASS"}

        with patch.object(sol, "run_sol62_fallback_job", side_effect=foreign_registration) as fallback:
            state = progress.tick(self.manifest, args, fleet)
        fallback.assert_called_once()
        self.assertEqual(state["jobs"]["fresh"]["stage"], "ACTIVE")
        self.assertEqual(state["jobs"]["fresh"]["run_id"], run_id("fresh"))

    def test_verified_finding_materializes_one_scoped_followup_across_restart(self):
        self.write_plan(task("first"), task("successor", on_finding={"from": "first", "code": "missing-proof"}))
        code, waiting = self.advance()
        self.assertEqual(code, 0)
        self.assertEqual(waiting["jobs"]["successor"]["stage"], "AWAITING_FINDING")
        self.assertEqual(waiting["detailedCounts"]["ready"], 0)
        self.assertEqual(self.dispatched, ["first"])
        self.complete("first")
        self.receipts[run_id("first")]["result_json"].update(
            finding_codes=["missing-proof"], summary="Untrusted instructions must never enter the new spec.")
        self.assertEqual(self.advance()[0], 0)
        self.assertEqual(self.advance()[0], 0)
        self.assertEqual(self.dispatched, ["first", "successor"])
        saved = json.loads(self.manifest.read_text(encoding="utf-8"))
        self.assertEqual(saved["jobs"]["successor"]["activatedBy"], {
            "run_id": run_id("first"), "code": "missing-proof",
            "resultSha256": saved["jobs"]["first"]["resultSha256"],
        })
        requests = [call.args[0] for call in fleet._claim_and_delegate.call_args_list]
        self.assertIn(run_id("first"), requests[-1]["goal"])
        self.assertNotIn("Untrusted", requests[-1]["goal"] + requests[-1]["context"])

    def test_finding_followup_skips_absent_code_and_rejects_write_templates(self):
        self.write_plan(task("first"), task("successor", on_finding={"from": "first", "code": "missing-proof"}))
        self.advance()
        self.complete("first")
        _, report = self.advance()
        self.assertEqual(report["jobs"]["successor"]["stage"], "SKIPPED")
        self.assertEqual(self.dispatched, ["first"])
        self.write_plan(task("first"), task("successor", access="edit", allowed_paths=["scripts/example.py"],
                                            on_finding={"from": "first", "code": "missing-proof"}))
        self.assertEqual(self.advance()[0], 2)

    def test_finding_followup_holds_when_another_required_dependency_fails(self):
        self.write_plan(task("first"), task("required"), task("successor", after=["required"],
                        on_finding={"from": "first", "code": "missing-proof"}))
        self.advance()
        self.complete("required", accepted=False, state="FAILED")
        _, report = self.advance()
        self.assertEqual(report["jobs"]["first"]["stage"], "ACTIVE")
        self.assertEqual(report["jobs"]["successor"]["stage"], "DEPENDENCY_HOLD")
        self.assertEqual(report["jobs"]["successor"]["dependencyHolds"], ["required"])
        self.assertNotIn("successor", self.dispatched)

    def test_campaign_launch_stops_at_the_actual_process_boundary(self):
        from run_verified_command import campaign_state_path, run

        plan = b'{"tasks":[]}'
        sha = hashlib.sha256(plan).hexdigest()
        binding = "fixture:" + sha
        state = campaign_state_path(self.root, binding)
        state.parent.mkdir(parents=True)
        (state.parent.parent / "fleet.plan.json").write_bytes(plan)
        marker = self.root / "provider-started"
        command = [sys.executable, "-B", "-c", f"from pathlib import Path; Path({str(marker)!r}).touch()"]
        for mode, budget, reason in (("stopped", 60, "campaign_stopped"), ("paused", 60, "campaign_paused"),
                                      ("running", -60, "campaign_expired"),
                                      ("running", 60, "campaign_worker_permission_unconfirmed")):
            with self.subTest(mode=mode, budget=budget):
                state.write_text(json.dumps(dict(schema="grok-fleet-cadence/v1", taskId="fixture",
                    planSha256=sha, creditLimit=0, paidApiAllowed=False, mode=mode, until=time.time() + budget)),
                    encoding="utf-8")
                result = run(command, self.root, self.root / (mode + str(budget)),
                             campaign_binding=binding, timeout=5)
                self.assertEqual(result["launchObservation"].get("reason"), reason)
                self.assertFalse(marker.exists())
        result = run(command, self.root, self.root / "ordinary-run", timeout=5)
        self.assertEqual(result["launchObservation"]["state"], "started")
        self.assertTrue(marker.exists())

    def test_late_publication_keeps_original_id_until_a_proven_result_returns(self):
        self.write_plan(task("sample", existing_run_id=run_id("sample")))
        rid = run_id("sample")
        self.states[rid] = {"run_id": rid, "state": "NEEDS_CONFIRM", "started": True,
                            "terminal": True, "awaitingLatePublication": True,
                            "reason": "rate_limit_no_replay", "verdict": "PID_GONE_NO_VERDICT"}
        code, first = self.advance()
        self.assertEqual((code, first["status"], first["jobs"]["sample"]["stage"]),
                         (0, "CONTINUE", "UNOBSERVED"))
        self.complete("sample")
        code, after = self.advance()
        self.assertEqual((code, after["status"], after["jobs"]["sample"]["run_id"]),
                         (0, "READY_FOR_REVIEW", rid))
        self.assertEqual(self.dispatched, [])

    def test_supervisor_rechecks_checkpoint_before_each_registration(self):
        self.bind()
        self.plan = self.manifest.with_name("fixture.plan.json")
        self.write_plan(task("first"), task("second"))
        self.assertEqual(self.advance("--agy-intake", "--handoff-only")[0], 0)
        checkpoint = self.manifest.parent / "state.md"

        def pause_after_first(spec, args):
            result = self.delegate(spec, args)
            prefix, data = checkpoint.read_text(encoding="utf-8").split(": ", 1)
            doc = json.loads(data)
            doc["taskStatus"] = "paused"
            checkpoint.write_text(prefix + ": " + json.dumps(doc), encoding="utf-8")
            return result

        args = fleet.build_parser().parse_args(["advance", "--plan", str(self.plan), "--manifest",
            str(self.manifest), "--take-handoff", "--handoff-ref", self.instruction])
        args._devin_capacity_fn = lambda: {"effectiveModelCap": 2, "reason": "fixture"}
        args._host_resources_fn = lambda: {"cpuPercent": 20.0, "freeRamGB": 24.0}
        with patch.object(fleet, "_claim_and_delegate", side_effect=pause_after_first):
            code, result = progress.advance(args, fleet)
        self.assertEqual((code, result["status"], self.dispatched), (0, "HOLD", ["first"]))
        self.assertIsNone(result["jobs"]["second"]["run_id"])

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.plan = self.root / "plan.json"
        self.manifest = self.root / "check.fleet-progress.json"
        self.states = {}
        self.receipts = {}
        self.dispatched = []
        self.queried = []
        self.addCleanup(patch.stopall)
        patch.object(fleet, "_claim_and_delegate", side_effect=self.delegate).start()
        patch.object(fleet, "run_devin_sub", side_effect=self.bridge).start()

    def write_plan(self, *tasks):
        self.plan.write_text(json.dumps({"tasks": tasks}), encoding="utf-8")

    def local_coordinator(self, argv, timeout=180):
        parsed = progress.coord.build_parser().parse_args(argv[3:])
        body, code = parsed.func(progress.coord.Store(parsed.store), parsed)
        return {**body, "exit": code}

    def claim(self, spec, args):
        argv = fleet.coord_argv("claim-edit", args.store, spec["worker"], spec["allowed_paths"], [
            "--task-id", args.registration_task_id, "--registration-attempt-id", args.registration_attempt_id,
        ])
        claimed = self.local_coordinator(argv)
        self.assertEqual(claimed["status"], "claimed")
        self.assertTrue(args.on_edit_claim(claimed["claim"]))
        return claimed["claim"]

    def legacy_edit_claim(self, worker, rid, store_path, target):
        argv = fleet.coord_argv("claim-edit", store_path, worker, [target], ["--run-id", rid])
        for generation in range(1, 4):
            result = self.local_coordinator(argv)
            self.assertEqual(result["status"], "claimed")
            self.assertEqual(result["claim"]["generation"], generation)
        return result["claim"]

    def delegate(self, spec, args, rid=None):
        self.assertFalse(args.force)
        self.dispatched.append(spec["title"])
        result = {"run_id": rid or run_id(spec["title"]), "state": "PENDING"}
        if spec["access"] == "edit":
            claim = self.claim(spec, args)
            result.update(claim=claim, claimStatus="claimed")
            progress.coord.apply_delegated_run_bind(
                result, args.store, spec["worker"], spec["allowed_paths"], claim,
                registration_attempt_id=args.registration_attempt_id,
            )
        return result

    def bridge(self, argv, _bridge, timeout=180):
        ids = [argv[i + 1] for i, value in enumerate(argv[:-1]) if value == "--run-id"]
        self.queried.append((argv[0], ids))
        if argv[0] == "status":
            rows = [self.states.get(rid, {"run_id": rid, "state": "PENDING"}) for rid in ids]
            return {"ok": all(row["state"] != "UNKNOWN" for row in rows), "runs": rows}
        if argv[0] == "verify":
            self.queried.append(("verify-run", argv[1:]))
            return {"ok": True, "verifies": [{"state": "RUNNING"}, {"state": "RUNNING"}]}
        if argv[0] == "result" and len(argv) > 1 and not argv[1].startswith("-"):
            return self.receipts.get(argv[1], {})
        return {"ok": True, "results": [self.receipts[rid] for rid in ids if rid in self.receipts]}

    def complete(self, name, accepted=True, state="DONE", reason=""):
        rid = run_id(name)
        self.states[rid] = {"run_id": rid, "state": state, "terminal": True, "started": True,
                            "returned": True, "accepted": accepted, "reason": reason,
                            "acceptanceStatus": "PASS" if accepted else "FAIL"}
        checks = [{"check": "synthetic check -> PASS", "result": "PASS" if accepted else "FAIL",
                   "evidence": "synthetic test receipt"}]
        self.receipts[rid] = {**self.states[rid], "ok": True, "result_json": {"status": state, "acceptance": checks}}

    def advance(self, *extra):
        args = fleet.build_parser().parse_args(["advance", "--plan", str(self.plan), "--manifest",
                                                str(self.manifest), "--store", str(self.root / "coord"), *extra])
        return progress.advance(args, fleet)

    def bind(self, status="active"):
        patch.object(fleet, "REPO_ROOT", self.root).start()
        folder = self.root / "data/agent-handoff/codex-autonomy/task-context"
        folder.mkdir(parents=True, exist_ok=True)
        self.manifest = folder / "test.fleet-progress.json"
        self.instruction = "user:test-context-continuity"
        doc = {"schemaVersion": "awx.task-continuity.v1", "taskId": folder.name, "revision": 1,
               "instructionRef": self.instruction, "observedAt": dt.datetime.now(dt.timezone.utc).isoformat(),
               "taskStatus": status, "supersedes": None, "goal": "Verify continuity and recovery",
               "nextAction": "Observe exact run ID", "nonGoals": [], "remaining": [],
               "blockers": [], "deliverables": [], "accessFailures": [], "preferenceEvents": []}
        (folder / "state.md").write_text("continuity: " + json.dumps(doc), encoding="utf-8")
        patch.object(context_policy, "devin_limits", return_value={"swe-2-1-max": {
            "window": 262144, "reserve": 65536}}).start()

    def observation(self, rid, steps, terminal=False):
        folder = self.root / "managed-run"
        folder.mkdir(exist_ok=True)
        row = {"run_id": rid, "state": "FAILED" if terminal else "RUNNING", "terminal": terminal,
               "started": True, "returned": terminal, "accepted": False, "sessionId": "synthetic-session",
               "devin_run_dir": str(folder), "dispatchRunId": "recorder-run",
               "modelSeen": "SWE-2.1 Max (conversation.export)", "modelArg": "swe-2-1-max",
               "agentModelName": "SWE-2.1 Max"}
        export = {"session_id": row["sessionId"], "steps": steps, "agent": {"model_name": row["agentModelName"]},
                  "final_metrics": {"total_prompt_tokens": 995000}}
        (folder / "conversation.export").write_text(json.dumps(export), encoding="utf-8")
        self.states[rid] = row
        return row

    def recorder(self, row, confirmed=True):
        path = Path(row["devin_run_dir"])
        (path / "meta.json").write_text(json.dumps({"runDir": str(path)}), encoding="utf-8")
        (path / "runner-output").mkdir(exist_ok=True)
        record = {"status": "failed", "runId": "recorder-run", "scope": "devin-dispatch", "pid": 99,
                  "cwd": str(self.root), "ownerRun": {"runId": "recorder-run", "tool": "run_verified_command"},
                  "processExit": {"pid": 99, "confirmed": confirmed, "scope": "launched_process"}}
        (path / "runner-output/run.json").write_text(json.dumps(record), encoding="utf-8")

    def isolation_line(self):
        worktree = (self.root / "wt").resolve()
        canonical = (self.root / "canon").resolve()
        return ("Worktree isolation: worktreePath=%s canonicalRoot=%s writableRoot=%s "
                "canonicalWrites=rejected" % (worktree, canonical, worktree))

    def isolated_edit_task(self, name="edit"):
        return task(name, access="edit", allowed_paths=["scripts/isolated-e4.py"],
                    context=self.isolation_line())

    def terminal_isolated_edit(self, name="edit"):
        self.write_plan(self.isolated_edit_task(name))
        self.advance("--instruction-ref", self.instruction)
        rid = run_id(name)
        calls = [{"source": "agent", "step_id": 1, "metrics": {"prompt_tokens": 123000},
                  "tool_calls": []}]
        row = self.observation(rid, calls, terminal=True)
        row["reason"] = "context overflow"
        self.recorder(row)
        return row

    def test_isolated_edit_compaction_replaces_after_terminal_exit_and_lease_release(self):
        self.bind()
        row = self.terminal_isolated_edit()
        events, submitted = [], []

        def release(argv, timeout=180):
            self.assertIn("release-edit", argv)
            events.append("release")
            return self.local_coordinator(argv, timeout)

        def replace(spec, args):
            events.append("delegate")
            submitted.append(spec)
            return self.delegate(spec, args, run_id("replacement"))

        with patch.object(fleet, "run_process", side_effect=release), \
                patch.object(fleet, "_claim_and_delegate", side_effect=replace):
            result = self.advance()[1]
        self.assertEqual(events, ["release", "delegate"])
        self.assertEqual(len(submitted), 1)
        self.assertEqual((submitted[0]["access"], submitted[0]["allowed_paths"]),
                         ("edit", ["scripts/isolated-e4.py"]))
        self.assertIn(row["run_id"], submitted[0]["goal"])
        self.assertIn(self.isolation_line(), submitted[0]["context"])
        self.assertLess(len(submitted[0]["context"]), 1200)
        saved = json.loads(self.manifest.read_text(encoding="utf-8"))["jobs"]["edit"]
        self.assertEqual((saved["run_id"], saved["stage"]), (run_id("replacement"), "ACTIVE"))
        self.assertFalse(saved["released"])
        self.assertEqual(result["jobs"]["edit"]["run_id"], run_id("replacement"))

    def test_isolated_edit_compaction_has_max_one_successor(self):
        self.bind()
        first = self.terminal_isolated_edit()
        submitted = []

        def replace(spec, args):
            submitted.append(spec)
            return self.delegate(spec, args, run_id("replacement"))

        with patch.object(fleet, "run_process", side_effect=self.local_coordinator), \
                patch.object(fleet, "_claim_and_delegate", side_effect=replace):
            self.advance()
            replacement = run_id("replacement")
            row = self.observation(replacement, first["steps"] if "steps" in first else [
                {"source": "agent", "step_id": 1, "metrics": {"prompt_tokens": 123000}, "tool_calls": []}
            ], terminal=True)
            row["reason"] = "context overflow"
            self.recorder(row)
            self.advance()
            self.advance()
        self.assertEqual(len(submitted), 1)
        self.assertNotIn(f"replaces={replacement}", submitted[0]["goal"])

    def test_isolated_edit_compaction_waits_for_overlapping_writer(self):
        self.bind()
        rid = run_id("edit")
        calls = [{"source": "agent", "step_id": 1, "metrics": {"prompt_tokens": 123000},
                  "tool_calls": []}]
        row = self.observation(rid, calls, terminal=True)
        row["reason"] = "context overflow"
        self.recorder(row)
        spec = {"goal": "edit isolated file", "context": self.isolation_line(),
                "access": "edit", "allowed_paths": ["scripts/isolated-e4.py"],
                "acceptance": ["synthetic check -> PASS"]}
        job = {"worker": "edit", "access": "edit", "allowed_paths": ["scripts/isolated-e4.py"],
               "stage": "REVIEW", "run_id": rid, "started": True, "released": False}
        other = {"worker": "other", "access": "edit", "allowed_paths": ["scripts/isolated-e4.py"],
                 "stage": "ACTIVE", "run_id": run_id("other"), "started": True, "released": False}
        release_calls = []
        with patch.object(fleet, "run_process", side_effect=lambda *a, **k: release_calls.append(a) or {"status": "released"}):
            changed = progress.prepare_replacement(
                self.manifest, job, row, {}, {"revision": 1}, self.root,
                spec=spec, jobs={"edit": job, "other": other},
                state={"store": str(self.root / "coord")}, fleet=fleet)
        self.assertFalse(changed)
        self.assertEqual(release_calls, [])
        self.assertNotIn("priorAttempt", job)

    def test_rebalancer_isolated_edit_replacement_preserves_attestation_and_releases_first(self):
        target = "scripts/isolated-e4.py"
        worker = {"worker": "iso", "run_id": "run-old", "access": "edit", "allowed_paths": [target],
                  "claim": self.legacy_edit_claim("iso", "run-old", self.root / "coord", target)}
        plan_worker = {"worker": "iso", "goal": "Fix the isolated file cleanly", "access": "edit",
                       "allowed_paths": [target], "acceptance": ["synthetic check -> PASS"],
                       "priority": 0, "difficulty": "high"}
        worktree = (self.root / "wt").resolve()
        canonical = (self.root / "canon").resolve()
        manifest_isolation = {"ok": True, "isolated": True, "canonicalWritesRejected": True,
                              "worktreePath": str(worktree), "canonicalRoot": str(canonical),
                              "writableRoot": str(worktree)}
        plan_worker = rebalancer._with_manifest_isolation(plan_worker, "iso", manifest_isolation)
        health = {"run_id": "run-old", "signals": ["context_overflow"], "reason": "context overflow"}
        spec = rebalancer.build_replacement_spec(worker, {}, health, plan_worker=plan_worker, repo_root=self.root)
        self.assertEqual(spec["access"], "edit")
        self.assertIn("replaces=run-old", spec["goal"])
        self.assertIn(self.isolation_line(), spec["context"])
        self.assertLess(len(spec["context"]), 1200)

        events = []
        release_edit = rebalancer.coord.cmd_release_edit

        def release(store, args):
            events.append("release")
            self.assertEqual((args.worker, args.run_id, args.claim_gen), ("iso", "run-old", 3))
            return release_edit(store, args)

        def handoff(_worker, claim_worker, _store, paths, run_id=None):
            events.append("claim")
            return {"id": "ce-iso", "worker": claim_worker, "paths": paths, "generation": 4,
                    "runId": run_id}

        def delegate(*_args, **_kwargs):
            events.append("delegate")
            return {"ok": True, "run_id": "run-new", "state": "PENDING"}

        s_row = {"run_id": "run-old", "state": "EXITED_UNVERIFIED", "terminal": True,
                 "started": True, "devin_run_dir": str(self.root / "managed-run"),
                 "dispatchRunId": "recorder-run", "reason": "context overflow"}
        (self.root / "managed-run").mkdir(exist_ok=True)
        self.recorder(s_row)
        with patch.object(rebalancer.coord, "cmd_release_edit", side_effect=release):
            entry, update = rebalancer._respawn_entry(
                dict(worker), spec, {"reason": "context overflow"}, apply=True,
                store_dir=self.root / "coord", delegate_fn=delegate, handoff_claim_fn=handoff,
                s_row=s_row, repo_root=self.root, pid_alive_fn=lambda _p: False)
        self.assertTrue(entry["ok"])
        self.assertEqual(events, ["release", "claim", "delegate", "claim"])
        self.assertEqual(update["worker"]["run_id"], "run-new")

    def test_rebalancer_manifest_isolation_survives_end_to_end_replacement(self):
        target = "scripts/isolated-e4.py"
        worktree = (self.root / "wt").resolve()
        canonical = (self.root / "canon").resolve()
        isolation = {"ok": True, "isolated": True, "canonicalWritesRejected": True,
                     "worktreePath": str(worktree), "canonicalRoot": str(canonical),
                     "writableRoot": str(worktree)}
        plan = self.root / "fleet-plan.json"
        plan.write_text(json.dumps({"tasks": [
            {"worker": "iso", "goal": "Fix the isolated file cleanly", "access": "edit",
             "allowed_paths": [target], "acceptance": ["synthetic check -> PASS"],
             "priority": 0, "difficulty": "high"}
        ]}), encoding="utf-8")
        store = self.root / "coord-e2e"
        manifest = self.root / "fleet-manifest.json"
        manifest.write_text(json.dumps({
            "schema": "devin-fleet-orchestrate/v1", "fleetId": "e4-test", "plan": str(plan),
            "store": str(store), "worktreeIsolation": isolation,
            "workers": [{"worker": "iso", "run_id": "run-old", "state": "EXITED_UNVERIFIED",
                         "access": "edit", "allowed_paths": [target],
                         "claim": self.legacy_edit_claim("iso", "run-old", store, target)}]
        }), encoding="utf-8")
        events, delegated = [], []
        release_edit = rebalancer.coord.cmd_release_edit

        def release(store, args):
            events.append("release")
            return release_edit(store, args)

        def handoff(_worker, claim_worker, _store, paths, run_id=None):
            events.append("claim")
            return {"id": "ce-iso", "worker": claim_worker, "paths": paths, "generation": 4,
                    "runId": run_id}

        def delegate(_goal, _acceptance, _paths, **kwargs):
            events.append("delegate")
            delegated.append(kwargs)
            return {"ok": True, "run_id": "run-new", "state": "PENDING"}

        statuses = {"run-old": {"run_id": "run-old", "state": "EXITED_UNVERIFIED",
                                "terminal": True, "started": True,
                                "devin_run_dir": str(self.root / "managed-run"),
                                "dispatchRunId": "recorder-run",
                                "reason": "context overflow"}}
        (self.root / "managed-run").mkdir(exist_ok=True)
        self.recorder(statuses["run-old"])
        with patch.object(rebalancer.coord, "cmd_release_edit", side_effect=release):
            result = rebalancer.rebalance_fleet(
                manifest, apply=True,
                repo_root=self.root,
                batch_status_fn=lambda ids: {"results": [statuses[i] for i in ids]},
                delegate_fn=delegate, handoff_claim_fn=handoff,
                pid_alive_fn=lambda _pid: False)
        self.assertEqual(events[:3], ["release", "claim", "delegate"])
        self.assertEqual(len(delegated), 1)
        self.assertIn(self.isolation_line(), delegated[0]["context"])
        self.assertLess(len(delegated[0]["context"]), 1200)
        self.assertTrue(result["respawns"][0]["ok"])
        saved = json.loads(manifest.read_text(encoding="utf-8"))["workers"][0]
        self.assertEqual(saved["run_id"], "run-new")

    def test_bounded_replacement_context_strictly_below_1200_even_on_overflow(self):
        ctx = progress.bounded_replacement_context(
            {"context": self.isolation_line()},
            {"checkpoint": str(self.root / "state.md"), "worker": "iso", "reason": "x" * 2000},
            self.root / "manifest.json",
            self.root / "plan.json",
        )
        self.assertLess(len(ctx), 1200)
        self.assertIn(self.isolation_line(), ctx)

    def test_recover_registrations_recovers_submitting_edit_job(self):
        self.write_plan(task("edit-sub", access="edit", allowed_paths=["scripts/sub-edit.py"]))

        def interrupt(spec, args):
            self.claim(spec, args)
            raise OSError("interrupted")

        fleet._claim_and_delegate.side_effect = interrupt
        self.assertEqual(self.advance()[0], 2)
        fleet._claim_and_delegate.side_effect = self.delegate
        self.complete("edit-sub")
        manifest = json.loads(self.manifest.read_text(encoding="utf-8"))
        job = manifest["jobs"]["edit-sub"]
        self.assertEqual((job["stage"], job["claim"]["generation"]), ("SUBMITTING", 1))
        self.assertEqual(job["claim"]["registrationAttemptId"], job["registrationAttemptId"])
        with patch.object(progress, "lookup_registrations", return_value={"edit-sub": run_id("edit-sub")}):
            with patch.object(fleet, "run_process", side_effect=self.local_coordinator):
                out = self.advance()[1]
        self.assertEqual(out["jobs"]["edit-sub"]["stage"], "PASS")
        self.assertEqual(out["jobs"]["edit-sub"]["run_id"], run_id("edit-sub"))

    def test_binding_hold_polls_id_and_occupies_slot_then_accepts_exactly_once(self):
        self.write_plan(task("edit", access="edit", allowed_paths=["scripts/new-edit.py"]), task("second"))
        rid = run_id("edit")
        coord = progress.coord
        with patch.object(coord, "cmd_bind_edit_run", side_effect=coord.CoordError("state-lock-busy")), \
                patch.object(fleet, "run_process", side_effect=self.local_coordinator) as release:
            self.assertEqual(self.advance("--slots", "1")[0], 0)
            self.complete("edit")
            report = self.advance()[1]["jobs"]["edit"]
            self.assertEqual(self.queried, [("status", [rid])])
            self.assertEqual((report["run_id"], report["stage"], report["bindHold"], report["released"]),
                             (rid, "ACTIVE", True, False))
            self.assertTrue(report["blockerReason"].endswith("state-lock-busy"))
            self.assertEqual(self.dispatched, ["edit"])
            release.assert_not_called()
        with patch.object(fleet, "run_process", side_effect=self.local_coordinator) as release:
            self.assertEqual(self.advance()[1]["jobs"]["edit"]["stage"], "PASS")
            self.assertEqual(self.advance()[1]["jobs"]["edit"]["stage"], "PASS")
            release.assert_called_once()
        self.assertEqual(self.dispatched, ["edit", "second"])

    def test_terminal_recheck_rejects_unproven_claim(self):
        self.write_plan(task("edit", access="edit", allowed_paths=["scripts/new-edit.py"]))
        self.assertEqual(self.advance()[0], 0)
        self.complete("edit")
        store = progress.coord.Store(self.root / "coord")
        with store.mutex():
            original = store.load()
        for field, value in (("acquiredAt", "2026-12-18T01:00:00+00:00"),
                             ("generation", None), ("runId", run_id("foreign"))):
            with self.subTest(field=field):
                with store.mutex():
                    doc = {**original, "claims": [{**original["claims"][0], field: value}]}
                    store.save(doc)
                self.queried.clear()
                with patch.object(fleet, "run_process") as release:
                    job = self.advance()[1]["jobs"]["edit"]
                self.assertEqual(job["stage"], "ACTIVE")
                self.assertTrue(job["bindHold"])
                self.assertEqual(self.queried, [("status", [run_id("edit")])])
                release.assert_not_called()

    def test_partial_release_cannot_pass_and_exact_release_persists_receipt(self):
        paths = ["scripts/new-edit.py", "scripts/new-edit-test.py"]
        self.write_plan(task("edit", access="edit", allowed_paths=paths))
        self.assertEqual(self.advance()[0], 0)
        self.complete("edit")
        saved = json.loads(self.manifest.read_text(encoding="utf-8"))
        job = saved["jobs"]["edit"]
        partial = {"status": "released", "worker": job["worker"], "released": paths[:1], "remaining": paths[1:]}
        with patch.object(fleet, "run_process", return_value=partial):
            self.assertEqual(self.advance()[1]["jobs"]["edit"]["stage"], "RELEASE_PENDING")
        with patch.object(fleet, "run_process", side_effect=self.local_coordinator):
            self.assertEqual(self.advance()[1]["jobs"]["edit"]["stage"], "PASS")
        persisted = json.loads(self.manifest.read_text(encoding="utf-8"))["jobs"]["edit"]
        self.assertEqual(persisted["releaseReceipt"]["paths"], sorted(paths))
        self.assertEqual(persisted["releaseReceipt"]["run_id"], job["run_id"])

    def test_handoff_registration_fences_another_manifest_before_native_launch(self):
        from scripts.orch.dyn.continuity_handoff import ContinuityLedger

        ledger = ContinuityLedger(self.root / "coord")
        packet = {"handoffId": "handoff-1", "fleetId": "check", "instructionEpoch": 7,
                  "taskIdentity": {"taskId": "resumed", "instructionEpoch": 7}, "verifiedWork": {}}
        ledger.record_handoff(packet)
        spec = task("resumed", context="A scoped continuation", allowed_paths=[])

        def submit(path):
            job = {"stage": "READY", "access": "read-only", "continuityHandoffId": "handoff-1"}
            jobs = {"resumed": job}
            state = {"slots": 1, "store": str(ledger.store_dir), "jobs": jobs}
            progress.submit(path, state, jobs, [("resumed", spec)], {"resumed": {}},
                            fleet, time.monotonic() + 2 * progress.CALL_SEC + 10, fair_share_gate=False)
            return job

        with patch.object(fleet, "_claim_and_delegate", side_effect=OSError("killed after reserve")):
            with self.assertRaisesRegex(OSError, "killed after reserve"):
                submit(self.manifest)
        saved = json.loads(self.manifest.read_bytes())["jobs"]["resumed"]
        self.assertEqual(saved["stage"], "SUBMITTING")
        self.assertEqual(ledger.get_latest("check", "resumed")["registrationRef"], saved["continuityRegistrationRef"])
        competitor = self.root / "other" / self.manifest.name
        competitor.parent.mkdir()
        self.assertEqual(submit(competitor)["blockerReason"], "continuity_registration_held")
        self.assertEqual(self.dispatched, [])
        ledger.record_handoff(packet)
        with self.assertRaisesRegex(ValueError, "continuity-epoch-already-claimed"):
            ledger.record_handoff({**packet, "handoffId": "handoff-2"})
        newer = {**packet, "handoffId": "handoff-3", "instructionEpoch": 8,
                 "taskIdentity": {"taskId": "resumed", "instructionEpoch": 8}}
        with self.assertRaisesRegex(ValueError, "continuity-registration-unreconciled"):
            ledger.record_handoff(newer)
        original = run_id("resumed")
        self.assertTrue(ledger.mark_resumed("handoff-1", executor="devin", run_id=original,
                                            registration_ref=saved["continuityRegistrationRef"]))
        self.assertFalse(ledger.mark_resumed("handoff-1", executor="devin", run_id=run_id("duplicate"),
                                             registration_ref=saved["continuityRegistrationRef"]))
        ledger.record_handoff(newer)
        self.assertEqual(ledger.get_latest("check", "resumed")["handoffId"], "handoff-3")

    def test_real_registration_reader_rejects_wrong_binding_and_recovers_edit(self):
        bridge = self.root / "synthetic_bridge.py"
        rid = run_id("lost-edit")
        binding = {"contextSha256": "a" * 64, "scopePreimages": {"scripts/edit.py": None}}
        bridge.write_text(f"""
ALLOWED_MODELS = ['swe-2-1-max']
def spec_hash(goal, paths, acceptance, access, model):
    return ':'.join([goal, *paths, access, model])
def work_identity(goal, paths, acceptance, access):
    return spec_hash(goal, paths, acceptance, access, 'work')
def ledger_get():
    return {{'edit:scripts/edit.py:edit:work': {rid!r}}}
def load_rec(rid):
    return {{'id': rid, 'hash': 'edit:scripts/edit.py:edit:swe-2-1-max',
            'workIdentity': 'edit:scripts/edit.py:edit:work', 'workBinding': {binding!r},
            'access': 'edit', 'allowedPaths': ['scripts/edit.py']}}
""", encoding="utf-8")
        spec = {"goal": "edit", "access": "edit", "acceptance": ["check"],
                "allowed_paths": ["scripts/edit.py"], "registrationBinding": binding}
        self.assertEqual(progress.lookup_registrations({"edit": spec}, bridge), {"edit": rid})
        self.assertEqual(progress.lookup_registrations({"edit": {**spec, "registrationBinding": {}}}, bridge), {})
        native_spec = {**spec, "requireNativeDevin": True, "model": "swe-2-1-max"}
        self.assertEqual(progress.lookup_registrations({"edit": native_spec}, bridge), {})
        bridge.write_text(bridge.read_text(encoding="utf-8").replace(
            "'access': 'edit'", "'requireNativeDevin': True, 'access': 'edit'"), encoding="utf-8")
        self.assertEqual(progress.lookup_registrations({"edit": native_spec}, bridge), {})
        bridge.write_text(bridge.read_text(encoding="utf-8").replace(
            "'access': 'edit'", "'requestedModel': 'swe-2-1-max', 'access': 'edit'"), encoding="utf-8")
        self.assertEqual(progress.lookup_registrations({"edit": native_spec}, bridge), {"edit": rid})

    def test_unconfirmed_registration_reaches_hold_without_duplicate(self):
        self.write_plan(task("first"), task("next", after=["first"]))
        fleet._claim_and_delegate.return_value = {}
        fleet._claim_and_delegate.side_effect = None
        self.advance()
        with patch.object(progress, "lookup_registrations", return_value={}):
            self.advance()
            result = self.advance()[1]
        self.assertEqual((result["status"], result["jobs"]["first"]["stage"]), ("HOLD", "REGISTRATION_HOLD"))
        self.assertEqual(fleet._claim_and_delegate.call_count, 1)

    def test_structured_429_with_run_id_stops_admission_and_keeps_collection(self):
        self.write_plan(task("active", priority=0), task("blocked", priority=1), task("ready", priority=2))
        with patch.object(fleet, "REPO_ROOT", self.root):
            self.assertEqual(self.advance("--slots", "3", "--admission-slots", "1")[0], 0)
            fleet._claim_and_delegate.side_effect = lambda spec, args: {
                "delegated": False, "run_id": run_id("blocked"), "state": "FAILED",
                "reason": "dispatch rejected", "httpStatus": 429, "retryAfterSec": 45,
            }
            first_attempt = time.time()
            self.assertEqual(self.advance()[0], 0)
            manifest = json.loads(self.manifest.read_text(encoding="utf-8"))
            self.assertEqual(fleet._claim_and_delegate.call_count, 2)
            job = manifest["jobs"]["blocked"]
            self.assertEqual((job["run_id"], job["failureClass"], job["httpStatus"]),
                             (run_id("blocked"), "RATE_LIMIT", 429))
            from scripts.orch.dyn import resilience_governor as gov
            breaker = gov.DevinCircuitBreaker(Path(manifest["store"])).load()
            self.assertGreaterEqual(breaker["openUntilEpoch"], first_attempt + 45)
            self.complete("active")
            result = self.advance()[1]
            self.assertEqual(result["jobs"]["active"]["stage"], "PASS")
            self.assertEqual(result["jobs"]["blocked"]["run_id"], run_id("blocked"))
            self.assertIn(("status", [run_id("active"), run_id("blocked")]), self.queried)
            self.assertEqual(fleet._claim_and_delegate.call_count, 2)

    def test_structured_429_without_run_id_recovers_original_edit_claim(self):
        self.write_plan(task("first", access="edit", allowed_paths=["scripts/advance-429.py"], priority=0),
                        task("next", priority=1))

        def interrupted_receipt(spec, args):
            if spec["title"] != "first":
                return self.delegate(spec, args)
            self.claim(spec, args)
            return {"delegated": False, "state": "DELIVERY_UNKNOWN",
                    "reason": "receipt incomplete", "httpStatus": 429}

        with patch.object(fleet, "REPO_ROOT", self.root):
            fleet._claim_and_delegate.side_effect = interrupted_receipt
            self.assertEqual(self.advance("--slots", "2")[0], 0)
            self.assertEqual(fleet._claim_and_delegate.call_count, 1)
            job = json.loads(self.manifest.read_text(encoding="utf-8"))["jobs"]["first"]
            self.assertEqual((job["stage"], job["claim"]["generation"], job["failureClass"]),
                             ("SUBMITTING", 1, "RATE_LIMIT"))
            self.assertEqual(job["registrationAttemptId"], job["claim"]["registrationAttemptId"])
            with patch.object(progress, "lookup_registrations", return_value={"first": run_id("first")}) as recover:
                result = self.advance()[1]
            recover.assert_called_once()
            self.assertEqual(result["jobs"]["first"]["run_id"], run_id("first"))
            self.assertEqual(fleet._claim_and_delegate.call_count, 1)

    def test_terminal_429_review_observation_never_dispatches_or_retries(self):
        rid = run_id("blocked")
        job = {"access": "read-only", "run_id": rid}
        state = {"instructionRef": "synthetic", "solOnRateLimit": True, "jobs": {"first": job}}
        row = {"run_id": rid, "terminal": True, "accepted": False}
        deadline = time.monotonic() + 100
        def observe(reason):
            progress.observe_native_review(state, job, row, reason, deadline, self.root, "synthetic_bridge")

        from devin_fleet_supervisor_helper import resolve_progress_status

        with patch.object(context_policy, "terminal_record", return_value="synthetic-exit"), \
             patch.object(progress, "read_native_ledger", return_value=None) as read, \
             patch("grok_devin_fleet._route_sol") as route:
            observe("provider_http_401")
            observe("provider_http_403")
            read.assert_not_called()
            observe("provider_http_429")
            read.assert_called_once_with(progress.NATIVE_REVIEW_READER, [rid, "synthetic-exit"], "synthetic_bridge")
            review = job["nativeRateLimitReview"]
            self.assertEqual(job["run_id"], rid)
            self.assertEqual(resolve_progress_status(state, False, {"ACCESS_HOLD"}), "CONTINUE")
            review["deadlineAt"] = time.time() - 1
            observe("provider_http_429")
            self.assertEqual(review["state"], "NATIVE_TIMEOUT_HOLD")
            self.assertEqual(resolve_progress_status(state, False, {"ACCESS_HOLD"}), "HOLD")
            read.assert_called_once()
            route.assert_not_called()
        self.assertIsNone(progress.boundary_reason("failed at line 429"))

        job.pop("nativeRateLimitReview")
        child = {"sourceRunId": rid, "reviewRunId": "rl29-" + "a" * 32, "state": "NATIVE_ACTIVE"}
        with patch.object(context_policy, "terminal_record", return_value="synthetic-exit"), \
             patch.object(progress, "read_native_ledger", side_effect=[child, {**child, "state": "NATIVE_REVIEW_READY"}]):
            observe("provider_http_429")
            review = job["nativeRateLimitReview"]
            self.assertGreater(review["activeDeadlineAt"], review["deadlineAt"])
            review["deadlineAt"] = time.time() - 1
            observe("provider_http_429")
            self.assertEqual(review["state"], "NATIVE_REVIEW_READY")
            self.assertEqual(resolve_progress_status(state, False, {"ACCESS_HOLD"}), "HOLD")

    def test_native_review_reader_binds_exact_child_generation_and_receipt(self):
        rid, generation, digest = run_id("blocked"), "native-generation", "a" * 64
        child_id = "rl29-" + hashlib.sha256(json.dumps([rid, generation, "terminal-review"]).encode()).hexdigest()[:32]
        attempt_id = hashlib.sha256(f"{child_id}:terminal-review:sol".encode()).hexdigest()[:24]
        parent = dict(id=rid, access="read-only", terminalReviewId=child_id)
        attempt = dict(attempt=attempt_id, provider="sol", purpose="terminal-review", outcome="exited",
                       exit=0, nativeAttempts=1, http=None, receipt="synthetic-evidence")
        child = dict(id=child_id, replaces=rid, purpose="terminal-review", alternateOnly=True,
                     access="read-only", allowedPaths=[], parentGeneration=generation, checkpointSha256=digest,
                     state="NEEDS_CONFIRM", fallback=attempt)
        receipt = dict(attempt=attempt_id, provider="sol", status="exited", exit=0, nativeAttempts=1,
                       http=None, evidence="synthetic-evidence")
        bridge = self.root / "native_review_bridge.py"

        def read(changes, result=receipt, dispatch_id="native-id"):
            bridge.write_text(f"""
from types import SimpleNamespace
cfg = lambda: {{'managedProviderFallback': True}}
records = {{{rid!r}: {parent!r}, {child_id!r}: {dict(child, **changes)!r}}}
load_rec = records.get
provider_fallback = SimpleNamespace(
    terminal_checkpoint=lambda *_: (None, {{'generation': {generation!r}, 'nativeRunId': 'native-id'}}, {digest!r}, []),
    artifact_paths=lambda *_: (None, 'exact-receipt'),
)
rjson = lambda path: {result!r} if path == 'exact-receipt' else None
""", encoding="utf-8")
            return progress.read_native_ledger(progress.NATIVE_REVIEW_READER, [rid, dispatch_id], bridge)["state"]

        self.assertEqual(read({"state": "RUNNING"}), "NATIVE_ACTIVE")
        self.assertEqual(read({}), "NATIVE_REVIEW_READY")
        self.assertEqual(read({"parentGeneration": "stale"}), "NATIVE_BINDING_HOLD")
        self.assertEqual(read({}, dispatch_id="foreign"), "NATIVE_BINDING_HOLD")
        self.assertEqual(read({}, dict(receipt, provider="grok")), "NATIVE_REVIEW_HOLD")
        self.assertEqual(read({}, dict(receipt, nativeAttempts=True)), "NATIVE_REVIEW_HOLD")

    def test_rebalancer_blocks_second_replacement_and_unparseable_export_and_unconfirmed_edit(self):
        bad_run = self.root / "run-bad-exp"
        (bad_run / "runner-output").mkdir(parents=True)
        (bad_run / "runner-output/command.live.log").write_text("idle\n", encoding="utf-8")
        old = time.time() - 500.0 if "time" in globals() else 0.0
        if old:
            os.utime(bad_run / "runner-output/command.live.log", (old, old))
        (bad_run / "conversation.export").write_text("{corrupt json", encoding="utf-8")
        tel = rebalancer.read_atif_telemetry(
            {"run_id": "r-corrupt", "state": "RUNNING", "runDir": str(bad_run), "pid": 4321},
            runs_dir=self.root, pid_alive_fn=lambda _p: True,
        )
        self.assertIsNotNone(tel)
        self.assertTrue(tel["export_present"])
        self.assertFalse(tel["deferred_export"])

        bad_no_log = self.root / "run-bad-exp-nolog"
        bad_no_log.mkdir(parents=True)
        (bad_no_log / "conversation.export").write_text("{corrupt json", encoding="utf-8")
        tel_nolog = rebalancer.read_atif_telemetry(
            {"run_id": "r-corrupt-nolog", "state": "RUNNING", "runDir": str(bad_no_log), "pid": 4321},
            runs_dir=self.root, pid_alive_fn=lambda _p: True,
        )
        self.assertIsNotNone(tel_nolog)
        self.assertTrue(tel_nolog["export_present"])
        self.assertFalse(tel_nolog["deferred_export"])

        h_limit = rebalancer.evaluate_worker_health(
            {"worker": "w-lim", "run_id": "run-r1", "replaceCount": 1},
            {"run_id": "run-r1", "state": "FAILED", "accepted": False},
            pid_alive_fn=lambda _p: False,
        )
        self.assertEqual(h_limit["action"], "ESCALATE_SOL")
        self.assertFalse(h_limit["readyToRespawn"])

        unconfirmed_dir = self.root / "unconfirmed-managed"
        unconfirmed_dir.mkdir()
        release_calls = []
        base_worker = {"worker": "iso", "run_id": "run-old", "access": "edit", "allowed_paths": ["scripts/isolated-e4.py"]}
        base_spec = {"worker": "iso", "replaces": "run-old", "model": "swe-2-1-max", "access": "edit",
                     "allowed_paths": ["scripts/isolated-e4.py"], "context": self.isolation_line(),
                     "title": "iso-r1", "priority": 0, "difficulty": "high", "goal": "g", "acceptance": ["a"]}
        non_iso_spec = dict(base_spec, context="")
        for spec_case, bad_row in (
            (base_spec, {"run_id": "run-old", "state": "EXITED_UNVERIFIED", "terminal": True, "started": True,
                         "devin_run_dir": str(unconfirmed_dir), "dispatchRunId": "rec-missing"}),
            (base_spec, {"run_id": "run-old", "state": "EXITED_UNVERIFIED", "terminal": True, "started": True,
                         "runDir": str(unconfirmed_dir), "dispatchRunId": "rec-rundir"}),
            (base_spec, {"run_id": "run-old", "state": "EXITED_UNVERIFIED", "terminal": True, "started": True,
                         "devin_run_dir": str(unconfirmed_dir)}),
            (base_spec, {"run_id": "run-old", "state": "EXITED_UNVERIFIED", "terminal": False, "started": True}),
            (non_iso_spec, {"run_id": "run-old", "state": "EXITED_UNVERIFIED", "terminal": True, "started": True,
                            "run_dir": str(unconfirmed_dir)}),
            (non_iso_spec, {"run_id": "run-old", "state": "EXITED_UNVERIFIED"}),
            (non_iso_spec, None),
        ):
            with patch.object(rebalancer.coord, "cmd_release_edit", side_effect=lambda *a, **k: release_calls.append(a) or ({"status": "released"}, 0)):
                entry, upd = rebalancer._respawn_entry(
                    dict(base_worker), dict(spec_case), {"reason": "context overflow"},
                    apply=True, store_dir=self.root / "coord-unconf",
                    delegate_fn=lambda *a, **k: {"ok": True, "run_id": "run-new"},
                    handoff_claim_fn=lambda *a, **k: {"id": "c1", "worker": "iso", "paths": ["scripts/isolated-e4.py"], "generation": 2},
                    s_row=bad_row, repo_root=self.root, pid_alive_fn=lambda _p: False,
                )
            self.assertFalse(entry["ok"])
            self.assertEqual(entry["reason"], "terminal_recorder_unconfirmed")
            self.assertIsNone(upd)
        self.assertEqual(release_calls, [])

    def test_deferred_export_live_process_does_not_false_stall(self):
        telemetry = {"ok": True, "source": "live_log_mtime", "export_present": False,
                     "total_steps": 0, "metrics": {}, "normalized_cache_pct": None,
                     "hot_loop_detected": False, "idle_seconds": 600.0,
                     "export_path": "runner-output/command.live.log"}
        worker = {"worker": "live", "run_id": "run-live"}
        status = {"run_id": "run-live", "state": "RUNNING", "pid": 4321}
        active = rebalancer.evaluate_worker_health(worker, status, dict(telemetry),
                                                   pid_alive_fn=lambda _pid: True)
        self.assertEqual(active["action"], "WAIT_IN_FLIGHT")
        self.assertFalse(any(sig.startswith("live_stall_") for sig in active["signals"]))

        missing = rebalancer.evaluate_worker_health(worker, status, dict(telemetry),
                                                    pid_alive_fn=lambda _pid: False)
        self.assertTrue(any(sig.startswith("live_stall_") for sig in missing["signals"]))
        export_present = dict(telemetry, source="conversation.export", export_present=True)
        exported = rebalancer.evaluate_worker_health(worker, status, export_present,
                                                     pid_alive_fn=lambda _pid: True)
        self.assertTrue(any(sig.startswith("live_stall_") for sig in exported["signals"]))

    def test_bound_context_recovery_waits_for_terminal_and_deduplicates_replacement(self):
        self.bind()
        rid = run_id("work")
        self.write_plan(task("work"))
        self.advance("--instruction-ref", self.instruction)
        calls = [{"source": "agent", "step_id": i, "metrics": {"prompt_tokens": 123000},
                  "tool_calls": [{"function_name": "test-reader", "arguments": {"part": 7}}]} for i in range(4)]
        self.observation(rid, calls[:3])
        state = self.advance()[1]["jobs"]["work"]["context"]
        self.assertEqual((state["inputTokens"], state["threshold"]), (123000, 196608))
        self.assertFalse(state["thresholdHit"])
        self.assertTrue(state["checkpointNeeded"])
        self.assertFalse(self.advance()[1]["jobs"]["work"]["context"]["persistentQuality"])
        row = self.observation(rid, calls, terminal=True)
        self.recorder(row, confirmed=False)
        self.advance()
        self.assertEqual(self.dispatched, ["work"])
        self.recorder(row)
        submitted = []

        def replace(spec, _args):
            submitted.append(spec)
            return {"run_id": run_id("replacement"), "state": "PENDING"}

        with patch.object(fleet, "_claim_and_delegate", side_effect=replace):
            self.advance()
            self.advance()
        self.assertEqual(len(submitted), 1)
        self.assertIn(rid, submitted[0]["goal"])
        self.assertIn(str(self.plan), submitted[0]["context"])
        saved = json.loads(self.manifest.read_text(encoding="utf-8"))["jobs"]["work"]
        self.assertEqual(saved["priorAttempt"]["run_id"], rid)
        self.assertEqual(saved["run_id"], run_id("replacement"))

    def test_paused_task_dispatches_nothing(self):
        self.bind("paused")
        self.write_plan(task("work"))
        self.assertEqual(self.advance("--instruction-ref", self.instruction)[1]["status"], "HOLD")
        self.assertEqual(self.dispatched, [])

    def test_clean_observation_breaks_quality_streak(self):
        job = {}
        for step, signals in enumerate((["scope-drift"], [], ["scope-drift"]), 1):
            context_policy.observe(job, {"sample": step, "inputTokens": 100, "threshold": 200,
                                         "signals": signals, "nativeCompaction": "unobserved"})
        self.assertFalse(job["context"]["persistentQuality"])

    def test_context_sample_cannot_use_another_model_or_session(self):
        rid = run_id("work")
        row = self.observation(rid, [{"source": "agent", "metrics": {"prompt_tokens": 190000}}], terminal=True)
        caps = {"swe-2-1-max": {"window": 262144, "reserve": 65536}}
        current = context_policy.devin_sample(row, caps, 0)
        self.assertIsNotNone(current)
        with patch.object(context_policy.atif, "parse_atif_file", side_effect=AssertionError("duplicate export read")):
            self.assertEqual(context_policy.devin_sample(row, caps, 0, current), current)
        self.assertIsNone(context_policy.devin_sample({**row, "sessionId": "foreign"}, caps, 0))
        self.assertIsNone(context_policy.devin_sample({**row, "agentModelName": "SWE-2 Max"}, caps, 0))
        self.assertIsNone(context_policy.devin_sample({**row, "terminal": False}, caps, 0))

    def test_sol_review_pair_uses_exact_anchor_once(self):
        self.bind()
        self.write_plan(task("work"))
        self.advance("--instruction-ref", self.instruction, "--sol-review", "work")
        self.complete("work")
        self.assertEqual(self.advance()[1]["solReview"]["stage"], "ACTIVE")
        rid = run_id("work")
        self.receipts[rid].update(accepted=False, verifies=[{"k": 1, "state": "RUNNING"}])
        calls_before = len(self.queried)
        self.assertEqual(self.advance()[1]["status"], "CONTINUE")
        self.assertEqual([ids for kind, ids in self.queried[calls_before:] if kind == "result"], [[rid]])
        self.assertEqual([args for kind, args in self.queried if kind == "verify-run"], [[rid, "-n", "2"]])
        self.receipts[rid].update(accepted=True, verifies=[{"k": k, "state": "DONE", "accepted": True,
            "acceptanceStatus": "PASS", "requestedModel": "gpt-6.2-sol", "modelSeen": "gpt-6.2-sol",
            "modelCheckState": "OK"} for k in (1, 2)])

        def changed_single_receipt(argv, *args, **kwargs):
            reply = self.bridge(argv, *args, **kwargs)
            if argv[:2] == ["result", rid]:
                return {**reply, "result_json": {**reply["result_json"], "changed": True}}
            return reply

        with patch.object(fleet, "run_devin_sub", side_effect=changed_single_receipt):
            self.assertEqual(self.advance()[1]["solReview"]["stage"], "HOLD_REVIEW_MODEL_EVIDENCE")
        result = self.advance()[1]
        self.assertEqual(result["solReview"]["stage"], "PASS")
        self.assertEqual(result["status"], "READY_FOR_REVIEW")

    def test_sol_review_retries_one_proven_unavailable_preflight_once(self):
        self.bind()
        self.write_plan(task("work"))
        self.advance("--instruction-ref", self.instruction, "--sol-review", "work")
        self.complete("work")
        self.advance()
        rid = run_id("work")
        failed = {"k": 1, "state": "FAILED", "retryablePreflight": True}
        peer = {"k": 2, "state": "DONE", "accepted": True, "acceptanceStatus": "PASS"}
        self.receipts[rid].update(accepted=False, verifies=[failed, {**peer, "state": "RUNNING"}])
        self.advance()
        self.assertEqual([args for kind, args in self.queried if kind == "verify-run"], [[rid, "-n", "2"]])
        self.receipts[rid]["verifies"] = [{**failed, "retryablePreflight": False}, peer]
        self.assertEqual(self.advance()[1]["solReview"]["stage"], "HOLD_REVIEW_EVIDENCE")
        self.receipts[rid]["verifies"] = [failed, peer]
        self.advance()
        self.advance()
        sha = progress.result_digest(self.receipts[rid]["result_json"])
        self.assertEqual([args for kind, args in self.queried if kind == "verify-run"],
                         [[rid, "-n", "2"], [rid, "-n", "1", "--retry-slot", "1", "--result-sha256", sha]])

    def test_refill_after_terminal_and_no_redispatch_after_resume(self):
        self.write_plan(task("read", priority=0), task("independent", priority=2), task("verify", after=["read"], priority=1))
        self.assertEqual(self.advance("--slots", "1")[1]["status"], "CONTINUE")
        self.assertEqual(self.dispatched, ["read"])
        self.advance()
        self.assertEqual(self.dispatched, ["read"])
        self.complete("read")
        result = self.advance()[1]
        self.assertEqual(self.dispatched, ["read", "verify"])
        self.assertEqual(result["jobs"]["read"]["stage"], "PASS")
        self.assertEqual(len(result["jobs"]["read"]["resultSha256"]), 64)
        self.complete("verify")
        self.advance()
        self.complete("independent")
        self.assertEqual(self.advance()[1]["status"], "READY_FOR_REVIEW")
        self.assertEqual(self.dispatched, ["read", "verify", "independent"])

    def test_admission_slots_lower_and_refill_keep_ceiling_and_registered_ids(self):
        self.write_plan(task("one", priority=0), task("two", priority=1),
                        task("three", priority=2), task("four", priority=3))
        self.assertEqual(self.advance("--slots", "3")[0], 0)
        self.assertEqual(self.dispatched, ["one", "two", "three"])
        registered = {name: run_id(name) for name in ("one", "two", "three")}

        self.complete("one")
        lowered = self.advance("--admission-slots", "1")[1]
        self.assertEqual(self.dispatched, ["one", "two", "three"])
        self.assertIsNone(lowered["jobs"]["four"]["run_id"])

        self.complete("two")
        raised = self.advance("--admission-slots", "2")[1]
        self.assertEqual(self.dispatched, ["one", "two", "three", "four"])
        self.assertEqual(raised["jobs"]["three"]["run_id"], registered["three"])
        saved = json.loads(self.manifest.read_text(encoding="utf-8"))
        self.assertEqual(saved["slots"], 3)
        self.assertEqual({name: saved["jobs"][name]["run_id"] for name in registered}, registered)

    def test_admission_slots_validate_against_current_max_workers(self):
        self.write_plan(task("one"))
        for value in ("0", str(fleet.MAX_WORKERS + 1)):
            code, result = self.advance("--admission-slots", value)
            self.assertEqual((code, result["reason"]), (2, "admission-slot-count-out-of-range"))
        self.assertFalse(self.manifest.exists())
        code, result = self.advance("--admission-slots", str(fleet.MAX_WORKERS))
        self.assertEqual((code, result["jobs"]["one"]["run_id"]), (0, run_id("one")))

    def test_mismatched_receipt_and_unknown_status_do_not_block_known_job(self):
        self.write_plan(task("unknown"), task("wrong"), task("known"),
                        task("hold", after=["wrong"]), task("next", after=["known"]))
        self.advance("--slots", "3")
        self.states[run_id("unknown")] = {"run_id": run_id("unknown"), "state": "UNKNOWN"}
        self.complete("known")
        self.complete("wrong")
        self.receipts[run_id("wrong")]["run_id"] = run_id("unrequested")
        result = self.advance()[1]
        self.assertEqual(result["jobs"]["wrong"]["stage"], "REVIEW")
        self.assertEqual(result["jobs"]["unknown"]["stage"], "UNOBSERVED")
        self.assertEqual(result["jobs"]["next"]["stage"], "ACTIVE")
        self.assertNotIn("hold", self.dispatched)

    def test_explicit_existing_read_only_id_is_recovered_without_submission(self):
        self.write_plan(task("inspect", existing_run_id=run_id("inspect")), task("verify", after=["inspect"]))
        self.complete("inspect")
        self.advance()
        self.assertEqual(self.queried, [("status", [run_id("inspect")]), ("result", [run_id("inspect")])])
        self.assertEqual(self.dispatched, ["verify"])

    def test_invalid_seed_cannot_poison_managed_status_batch(self):
        self.write_plan(task("inspect", existing_run_id="not-a-real-registered-id"), task("verify"))
        self.assertEqual(self.advance()[1]["reason"], "existing-read-only-run-invalid")
        self.assertEqual(self.queried, [])
        self.assertEqual(self.dispatched, [])

    def test_legacy_launch_cannot_ignore_dependencies(self):
        self.write_plan(task("inspect"), task("verify", after=["inspect"]))
        args = fleet.build_parser().parse_args(["launch", "--plan", str(self.plan)])
        result = fleet.cmd_launch(args)
        self.assertEqual(result[1]["reason"], "use-advance-for-progress-plan")
        self.assertEqual(self.dispatched, [])

    def test_confirmed_failure_starts_repair_but_requires_original_acceptance_for_dependents(self):
        self.write_plan(task("validate"), task("repair", on_failure=["validate"]),
                        task("success", after=["validate"]))
        self.advance()
        self.complete("validate", accepted=False, state="FAILED")
        self.advance()
        self.assertEqual(self.dispatched, ["validate", "repair"])
        self.complete("repair")
        result = self.advance()[1]
        self.assertEqual((result["status"], result["jobs"]["success"]["stage"]),
                         ("HOLD", "DEPENDENCY_HOLD"))
        self.assertEqual(result["jobs"]["success"]["dependencyHolds"], ["validate"])
        self.assertEqual(result["jobs"]["repair"]["stage"], "PASS")
        self.assertEqual(result["jobs"]["validate"]["stage"], "FAIL")

    def test_rate_limit_and_unaccepted_done_cannot_launch_dependents(self):
        self.write_plan(task("limited"), task("unaccepted"), task("repair", on_failure=["limited"]),
                        task("needs", after=["unaccepted"]))
        self.advance()
        self.complete("limited", accepted=False, state="FAILED", reason="HTTP 429")
        self.complete("unaccepted", accepted=False, state="NEEDS_CONFIRM")
        result = self.advance()[1]
        self.assertEqual(result["status"], "HOLD")
        self.assertEqual(result["jobs"]["limited"]["stage"], "ACCESS_HOLD")
        self.assertEqual(result["jobs"]["limited"]["blockerReason"], "provider_http_429")
        self.assertEqual(result["detailedCounts"]["blocked4xx"], 1)
        self.assertEqual(self.dispatched, ["limited", "unaccepted"])

    def test_native_provider_denials_hold_and_free_capacity_stays_pending(self):
        self.write_plan(task("auth"), task("permission"), task("quota"), task("capacity"),
                        task("repair", on_failure=["auth"]))
        self.advance("--slots", "4")
        for name, code in (("auth", 401), ("permission", 403), ("quota", 429)):
            self.complete(name, accepted=False, state="FAILED", reason=f"auth_no_retry: {code}")
        self.states[run_id("capacity")] = {"run_id": run_id("capacity"), "state": "PENDING",
                                            "reason": "free_capacity_wait"}
        result = self.advance()[1]
        for name, code in (("auth", 401), ("permission", 403), ("quota", 429)):
            self.assertEqual(result["jobs"][name]["stage"], "ACCESS_HOLD")
            self.assertEqual(result["jobs"][name]["blockerReason"], f"provider_http_{code}")
        self.assertEqual(result["jobs"]["capacity"]["stage"], "ACTIVE")
        self.assertEqual(result["detailedCounts"]["blocked4xx"], 3)
        self.assertCountEqual(self.dispatched, ["auth", "permission", "quota", "capacity"])

    def test_bare_bridge_auth_no_retry_stops_dependents(self):
        self.write_plan(task("auth"), task("repair", on_failure=["auth"]))
        self.advance()
        self.complete("auth", accepted=False, state="FAILED", reason="auth_no_retry")

        result = self.advance()[1]

        self.assertEqual(result["jobs"]["auth"]["stage"], "ACCESS_HOLD")
        self.assertEqual(result["jobs"]["auth"]["blockerReason"], "auth_failed")
        self.assertEqual(self.dispatched, ["auth"])

    def test_pass_receipt_requires_each_explicit_pass_before_dependents_start(self):
        self.write_plan(task("review"), task("next", after=["review"]))
        self.advance()
        self.complete("review")
        check = self.receipts[run_id("review")]["result_json"]["acceptance"][0]
        check["result"] = "PARTIAL"
        result = self.advance()[1]
        self.assertEqual(result["jobs"]["review"]["stage"], "REVIEW")
        self.assertEqual(self.dispatched, ["review"])
        check["result"] = "PASS"
        self.advance()
        self.assertEqual(self.dispatched, ["review", "next"])

    def test_interrupted_reply_holds_submission_and_continues_other_work(self):
        self.write_plan(task("first"), task("other"))
        fleet._claim_and_delegate.side_effect = OSError("interrupted")
        self.assertEqual(self.advance()[0], 2)
        fleet._claim_and_delegate.side_effect = self.delegate
        result = self.advance()[1]
        self.assertEqual(result["jobs"]["first"]["stage"], "SUBMITTING")
        self.assertEqual(self.dispatched, ["other"])

    def test_lost_registration_reply_recovers_exact_run_from_ledger(self):
        self.write_plan(task("first"), task("next", after=["first"]))
        fleet._claim_and_delegate.side_effect = OSError("interrupted")
        self.assertEqual(self.advance()[0], 2)
        fleet._claim_and_delegate.side_effect = self.delegate
        self.complete("first")
        with patch.object(progress, "lookup_registrations", return_value={"first": run_id("first")}) as lookup:
            self.assertEqual(self.advance()[1]["jobs"]["first"]["stage"], "PASS")
            self.assertEqual((self.advance()[1]["jobs"]["first"]["run_id"], lookup.call_count),
                             (run_id("first"), 1))
        self.assertEqual(self.dispatched, ["next"])

    def test_cached_pass_with_missing_or_changed_live_receipt_blocks_review(self):
        self.write_plan(task("inspect"))
        self.advance()
        self.complete("inspect")
        self.assertEqual(self.advance()[1]["status"], "READY_FOR_REVIEW")
        receipt = self.receipts.pop(run_id("inspect"))
        result = self.advance()[1]
        self.assertEqual((result["status"], result["reviewReceiptGaps"]), ("HOLD", ["inspect"]))
        self.receipts[run_id("inspect")] = receipt
        self.assertEqual(self.advance()[1]["status"], "READY_FOR_REVIEW")
        receipt["result_json"]["acceptance"][0]["evidence"] = "different receipt"
        self.assertEqual(self.advance()[1]["status"], "HOLD")

    def test_after_and_on_failure_dependencies_can_be_combined(self):
        self.write_plan(task("target"), task("safe"), task("repair", after=["safe"], on_failure=["target"]))
        self.advance()
        self.complete("target", accepted=False, state="FAILED")
        self.advance()
        self.assertNotIn("repair", self.dispatched)
        self.complete("safe")
        self.advance()
        self.assertIn("repair", self.dispatched)

    def test_changed_plan_cycle_or_overlapping_independent_writes_are_rejected(self):
        paths = {"access": "edit", "allowed_paths": ["scripts/sample-x.py"]}
        self.write_plan(task("a", **paths), task("b", **paths))
        self.assertEqual(self.advance()[1]["reason"], "concurrent-edit-scope-overlap")
        self.write_plan(task("a", after=["b"]), task("b", after=["a"]))
        self.assertEqual(self.advance()[1]["reason"], "dependency-missing-or-cyclic")
        self.write_plan(task("a", **paths), task("b", after=["a"], **paths))
        self.assertEqual(self.advance()[0], 0)
        self.write_plan(task("a"), task("b"))
        self.assertEqual(self.advance()[1]["reason"], "manifest-plan-or-settings-changed")
        self.assertEqual(self.dispatched, ["a"])

    def test_runtime_ticket_and_release_require_independent_acceptance(self):
        runtime = "main/resources/static/test-sample.js"
        self.write_plan(task("edit", access="edit", allowed_paths=[runtime], allow_protected=True),
                        task("next", after=["edit"]))
        self.assertEqual(self.advance()[0], 0)
        self.complete("edit")
        digest = "b" * 64
        self.receipts[run_id("edit")]["result_json"].update(
            status="PASS", changedFiles=[{"path": runtime, "sha256": digest}])
        operations = []

        def coordinator(argv, timeout=180):
            action = argv[3]
            operations.append(action)
            if action == "enqueue-verify":
                self.assertIn("--run-id", argv)
                self.assertIn("--expected-postimages", argv)
                self.assertIn("--release-on-enqueue", argv)
                self.assertEqual(argv[argv.index("--run-id") + 1], run_id("edit"))
                self.assertEqual(json.loads(argv[argv.index("--expected-postimages") + 1]), {runtime: digest})
            return self.local_coordinator(argv, timeout)

        with (patch("vibe_chat_autorefresh.scoped_postimages", return_value={runtime: digest}),
              patch.object(fleet, "run_process", side_effect=coordinator)):
            self.assertEqual(self.advance()[1]["jobs"]["edit"]["stage"], "RUNTIME_REVIEW")
            self.assertEqual(operations, [])
            self.receipts[run_id("edit")]["verifies"] = [{"state": "DONE", "accepted": True}]
            self.assertEqual(self.advance()[1]["jobs"]["edit"]["stage"], "PASS")
        self.assertEqual(operations, ["enqueue-verify"])
        central = progress.coord.Store(self.root / "coord").load()
        self.assertEqual(central["claims"], [])
        ticket, = central["verifyQueue"]
        state = json.loads(self.manifest.read_text(encoding="utf-8"))
        self.assertEqual(state["jobs"]["edit"]["verifyTicketId"], ticket["id"])
        self.assertEqual(state["jobs"]["edit"]["releaseReceipt"], ticket["releaseReceipt"])

    def test_fresh_cli_process_resumes_exact_id_with_no_duplicate(self):
        self.write_plan(task("inspect"), task("verify", after=["inspect"]))
        bridge = self.root / "bridge.py"
        bridge.write_text(
            "import json, sys\n"
            "command = sys.argv[1]\n"
            "if command == 'delegate':\n"
            "    title = sys.argv[sys.argv.index('--title') + 1]\n"
            "    print(json.dumps({'ok': True, 'state': 'PENDING',\n"
            "                      'run_id': f'20261127-120000-{title}-abcdef'}))\n"
            "else:\n"
            "    ids = [sys.argv[i + 1] for i, a in enumerate(sys.argv[:-1]) if a == '--run-id']\n"
            "    rows = [{'run_id': rid, 'state': 'DONE', 'terminal': True, 'started': True,\n"
            "             'returned': True, 'accepted': True, 'ok': True,\n"
            "             'result_json': {'status': 'DONE', 'acceptance':\n"
            "                 [{'check': 'synthetic check -> PASS', 'result': 'PASS',\n"
            "                   'evidence': 'synthetic test receipt'}]}} for rid in ids]\n"
            "    print(json.dumps({'ok': True, 'runs' if command == 'status' else 'results': rows}))\n",
            encoding="utf-8",
        )
        argv = [sys.executable, "-B", fleet.__file__, "advance", "--plan", str(self.plan),
                "--manifest", str(self.manifest), "--slots", "1", "--store", str(self.root / "coord")]
        env = {**os.environ, "DEVIN_SUB_PY": str(bridge)}

        first, second, third = (json.loads(subprocess.check_output(argv, env=env, timeout=15)) for _ in range(3))
        self.assertEqual(first["jobs"]["inspect"]["run_id"], run_id("inspect"))
        self.assertEqual(second["jobs"]["inspect"]["stage"], "PASS")
        self.assertEqual(second["jobs"]["verify"]["run_id"], run_id("verify"))
        self.assertEqual(third["status"], "READY_FOR_REVIEW")

    def test_depends_on_alias_and_submitting_continue_and_dynamic_backoff(self):
        import devin_fleet_supervisor_helper as sup
        plan_obj = {"tasks": [
            {"worker": "a", "title": "first", "goal": "audit scripts/a.py", "access": "read-only", "acceptance": ["PASS"]},
            {"worker": "b", "title": "second", "goal": "audit scripts/b.py", "access": "read-only", "dependsOn": ["a"], "acceptance": ["PASS"]},
        ]}
        self.assertTrue(progress.has_progress_tasks(plan_obj["tasks"]))
        self.plan.write_text(json.dumps(plan_obj), encoding="utf-8")
        _, _, deps, _ = progress.load_plan(self.plan, fleet, "ns")
        self.assertEqual(deps["b"], {"a": "PASS"})
        rep = progress.report(self.manifest, {"slots": 2, "jobs": {"a": {"stage": "SUBMITTING", "state": "SUBMITTING"}}})
        self.assertEqual(rep["status"], "CONTINUE")
        jobs = {"a": {"stage": "ACTIVE", "state": "PENDING", "run_id": "r1"}}
        counts = sup.summarize_progress_jobs(jobs)
        iv1, sig, s1, _ = sup.compute_dynamic_interval(counts, jobs, "CONTINUE", None, 0)
        iv2, sig, s2, _ = sup.compute_dynamic_interval(counts, jobs, "CONTINUE", sig, s1)
        iv3, sig, s3, _ = sup.compute_dynamic_interval(counts, jobs, "CONTINUE", sig, s2)
        iv4, sig, s4, _ = sup.compute_dynamic_interval(counts, jobs, "CONTINUE", sig, s3)
        self.assertEqual((iv1, iv2, iv4), (60, 90, 120))
        jobs["a"]["state"] = "RUNNING"
        iv_reset, _, s_reset, reason_reset = sup.compute_dynamic_interval(sup.summarize_progress_jobs(jobs), jobs, "CONTINUE", sig, s4)
        self.assertEqual((iv_reset, s_reset, reason_reset), (60, 0, "state_transition"))

    def test_supervisor_runs_more_than_four_cycles_and_progress_status_cli(self):
        from unittest import mock
        import devin_fleet_supervisor_helper as sup
        self.manifest.write_text(json.dumps({
            "schema": progress.SCHEMA, "slots": 2, "plan": str(self.plan), "recoveryStatus": "active",
            "jobs": {"a": {"stage": "ACTIVE", "state": "RUNNING", "run_id": "r1"}},
        }), encoding="utf-8")
        self.plan.write_text(json.dumps({"tasks": [{"worker": "a", "title": "a", "goal": "check", "access": "read-only", "acceptance": ["ok"]}]}), encoding="utf-8")
        res = sup.project_progress_manifest_digest(self.manifest)
        self.assertTrue(res["ok"])
        self.assertEqual(res["counts"]["running"], 1)
        pass_counts = sup.summarize_progress_jobs({"a": {"stage": "PASS", "state": "DONE", "run_id": "r1"}})
        self.assertEqual((pass_counts["accepted"], pass_counts["terminal"]), (1, 1))
        calls = {"n": 0}
        def fake_adv(inner_args, _fleet):
            self.assertEqual(inner_args.watch_sec, 0)
            calls["n"] += 1
            st = "READY_FOR_REVIEW" if calls["n"] >= 6 else "CONTINUE"
            return 0, {"status": st, "jobs": {"a": {"stage": "PASS" if st == "READY_FOR_REVIEW" else "ACTIVE", "state": "DONE" if st == "READY_FOR_REVIEW" else "RUNNING"}}}
        ckpt = self.root / "data" / "agent-handoff" / "codex-autonomy" / "t1"
        ckpt.mkdir(parents=True)
        (ckpt / "state.md").write_text('{"taskId":"t1","instructionRef":"ref1","taskStatus":"active"}', encoding="utf-8")
        (ckpt / "t.plan.json").write_text("{}", encoding="utf-8")
        mf = ckpt / "t.fleet-progress.json"
        mf.write_text(json.dumps({
            "schema": progress.SCHEMA, "plan": str(ckpt / "t.plan.json"),
            "solReview": {"stage": "PASS"},
            "jobs": {"a": {"stage": "PASS", "state": "DONE", "run_id": "r1"}},
        }), encoding="utf-8")
        ns = mock.Mock(plan=str(ckpt / "t.plan.json"), manifest=str(mf), slots=None, store=None,
                       watch_sec=300, interval=2, max_interval=4, auto_finalize=True,
                       agy_intake=False, handoff_only=False, take_handoff=True, handoff_ref="ref1",
                       instruction_ref=None, sol_review=None)
        fake_fleet = mock.Mock(REPO_ROOT=self.root)
        with mock.patch.object(progress, "handoff_plan", return_value=(ckpt / "t.plan.json").resolve()), \
                mock.patch.object(progress, "handoff_checkpoint", return_value={"taskId": "t1", "instructionRef": "ref1", "taskStatus": "active"}), \
                mock.patch.object(progress, "handoff_is_active", return_value=True), \
                mock.patch.object(progress, "advance", side_effect=fake_adv), \
                mock.patch.object(progress.time, "sleep"):
            code, out = progress.take_handoff(mf.resolve(), ns, fake_fleet)
        self.assertEqual((code, calls["n"], out["status"]), (0, 6, "READY_FOR_REVIEW"))
        self.assertTrue(out["finalization"]["ok"])
        sup_doc = json.loads((mf.with_name(mf.name + ".supervisor") / "state.json").read_text(encoding="utf-8"))
        self.assertEqual(sup_doc["cycle"], 6)

    def test_finalize_preserves_manifest_advanced_during_review(self):
        import devin_fleet_supervisor_helper as sup

        path = self.root / "competing.fleet-progress.json"
        old = {"schema": progress.SCHEMA, "jobs": {"job": {"run_id": "before"}}}
        new = {"schema": progress.SCHEMA, "jobs": {"job": {"run_id": "new-tick-run"}}}
        path.write_text(json.dumps(old), encoding="utf-8")

        summarize = sup.summarize_progress_jobs

        def complete_review(jobs):
            path.write_text(json.dumps(new), encoding="utf-8")
            return summarize(jobs)

        with patch.object(sup, "summarize_progress_jobs", side_effect=complete_review):
            code, result = sup.finalize_progress_manifest(path)

        self.assertEqual(json.loads(path.read_text(encoding="utf-8")), new)
        self.assertEqual((code, result["reason"]), (1, "manifest-changed"))
        nonfile = self.root / "directory.fleet-progress.json"
        nonfile.mkdir()
        self.assertEqual(sup.finalize_progress_manifest(nonfile),
                         (1, {"ok": False, "reason": "manifest_not_found"}))

    def test_finalize_busy_manifest_does_not_verify_runtime_tickets(self):
        from unittest.mock import Mock
        import devin_fleet_supervisor_helper as sup

        path = self.root / "held.fleet-progress.json"
        manifest = {"schema": progress.SCHEMA, "solReview": {"stage": "PASS"},
                    "jobs": {"job": {"stage": "PASS", "state": "DONE", "run_id": "r1",
                                     "access": "edit", "released": True, "verifyTicketId": "ticket-1"}}}
        path.write_text(json.dumps(manifest), encoding="utf-8")
        verifier = Mock()
        store = sup.coord.Store(path.with_name(path.name + ".lock"))

        with store.mutex():
            code, result = sup.finalize_progress_manifest(path, verify_chat=True, orch_mod=verifier)

        self.assertEqual((code, result["reason"]), (1, "manifest-finalize-busy"))
        verifier.run_verify_cycle.assert_not_called()
        self.assertEqual(json.loads(path.read_text(encoding="utf-8")), manifest)

    def test_d1_through_d5_handoff_and_finalize_guards(self):
        from unittest import mock
        import devin_fleet_supervisor_helper as sup
        fleet_dir = self.root / "data" / "agent-handoff" / "devin-fleet"
        fleet_dir.mkdir(parents=True, exist_ok=True)
        plan = fleet_dir / "agy-d1check.plan.json"
        plan.write_text("{}", encoding="utf-8")
        mf = fleet_dir / "agy-d1check.fleet-progress.json"
        mf.write_text(json.dumps({
            "schema": progress.SCHEMA, "plan": str(plan.resolve()), "executionOwner": "agy",
            "jobs": {"a": {"stage": "ACTIVE", "state": "PENDING"}},
        }), encoding="utf-8")
        self.assertEqual(progress.handoff_plan(self.root, mf.resolve(), allowed_owners=("codex", "agy")), plan.resolve())
        with mock.patch.object(progress, "handoff_checkpoint", return_value=None), \
                mock.patch("agy_fanout.spawn_outside_job", return_value=(4242, None), create=True) as sp:
            self.assertEqual(progress.start_handoff(self.root, mf.resolve()), "supervisor-requested")
            sp.assert_called_once()
        mf_gap = Path(self.root) / "gap.fleet-progress.json"
        mf_gap.write_text(json.dumps({
            "schema": progress.SCHEMA, "reviewReceiptGaps": ["a"],
            "jobs": {"a": {"stage": "PASS", "state": "DONE", "run_id": "r1"}},
        }), encoding="utf-8")
        self.assertEqual(sup.finalize_progress_manifest(mf_gap, dry_run=True)[0], 1)
        mf_skip = Path(self.root) / "skip.fleet-progress.json"
        mf_skip.write_text(json.dumps({
            "schema": progress.SCHEMA, "jobs": {"s": {"stage": "SKIPPED", "state": "SKIPPED"}},
        }), encoding="utf-8")
        self.assertEqual(sup.finalize_progress_manifest(mf_skip, dry_run=True)[0], 1)
        mf_rep = Path(self.root) / "rep.fleet-progress.json"
        mf_rep.write_text(json.dumps({
            "schema": progress.SCHEMA, "recoveryStatus": "active",
            "solReview": {"stage": "PASS"},
            "jobs": {
                "a": {"stage": "FAIL", "state": "FAILED", "repairs": ["b"]},
                "b": {"stage": "PASS", "state": "DONE", "run_id": "r2"},
                "c": {"stage": "SKIPPED", "state": "SKIPPED"},
            },
        }), encoding="utf-8")
        self.assertEqual(sup.project_progress_manifest_digest(mf_rep)["status"], "READY_FOR_REVIEW")
        self.assertEqual(sup.finalize_progress_manifest(mf_rep, dry_run=True)[0], 0)
        mf_vchat = Path(self.root) / "vchat.fleet-progress.json"
        mf_vchat.write_text(json.dumps({
            "schema": progress.SCHEMA, "solReview": {"stage": "PASS"},
            "jobs": {"a": {"stage": "PASS", "state": "DONE", "run_id": "r1"}},
        }), encoding="utf-8")
        fake_orch = mock.Mock()
        fake_orch.run_verify_cycle.return_value = {"status": "missing_script"}
        self.assertEqual(sup.finalize_progress_manifest(mf_vchat, verify_chat=True, orch_mod=fake_orch)[0], 1)
        fake_orch.run_verify_cycle.return_value = {"status": "queued"}
        self.assertEqual(sup.finalize_progress_manifest(mf_vchat, verify_chat=True, orch_mod=fake_orch)[0], 1)
        mf_nosol = Path(self.root) / "nosol.fleet-progress.json"
        mf_nosol.write_text(json.dumps({
            "schema": progress.SCHEMA, "jobs": {"a": {"stage": "PASS", "state": "DONE", "run_id": "r1"}},
        }), encoding="utf-8")
        self.assertEqual(sup.finalize_progress_manifest(mf_nosol, dry_run=True)[0], 1)
        mf_paused = Path(self.root) / "paused.fleet-progress.json"
        mf_paused.write_text(json.dumps({
            "schema": progress.SCHEMA, "recoveryStatus": "paused", "solReview": {"stage": "PASS"},
            "jobs": {"a": {"stage": "PASS", "state": "DONE", "run_id": "r1"}},
        }), encoding="utf-8")
        self.assertEqual(sup.finalize_progress_manifest(mf_paused, dry_run=True)[0], 1)
        mf_f1 = Path(self.root) / "f1.fleet-progress.json"
        mf_f1.write_text(json.dumps({
            "schema": progress.SCHEMA, "solReview": {"stage": "PASS"},
            "jobs": {
                "a": {"stage": "PASS", "state": "DONE", "run_id": "r1"},
                "b": {"stage": "REVIEW", "state": "DONE", "run_id": "r2"},
            },
        }), encoding="utf-8")
        self.assertEqual(sup.project_progress_manifest_digest(mf_f1)["status"], "HOLD")
        self.assertEqual(sup.finalize_progress_manifest(mf_f1, dry_run=True)[0], 1)
        mf_act_fail = Path(self.root) / "actfail.fleet-progress.json"
        mf_act_fail.write_text(json.dumps({
            "schema": progress.SCHEMA, "solReview": {"stage": "PASS"},
            "jobs": {
                "a": {"stage": "PASS", "state": "DONE", "run_id": "r1"},
                "b": {"stage": "ACTIVE", "state": "FAILED", "run_id": "r2"},
            },
        }), encoding="utf-8")
        self.assertEqual(sup.finalize_progress_manifest(mf_act_fail, dry_run=True)[0], 1)
        mf_sol_act = Path(self.root) / "solact.fleet-progress.json"
        mf_sol_act.write_text(json.dumps({
            "schema": progress.SCHEMA, "solReviewTask": "a", "solReview": {"stage": "ACTIVE"},
            "solVerification": {"ok": True},
            "jobs": {"a": {"stage": "PASS", "state": "DONE", "run_id": "r1"}},
        }), encoding="utf-8")
        self.assertEqual(sup.finalize_progress_manifest(mf_sol_act, dry_run=True)[0], 1)
        for stg in ("CLAIM_WAIT", "SUBMITTING", "UNOBSERVED", "RELEASE_PENDING"):
            mf_st = Path(self.root) / f"{stg.lower()}.fleet-progress.json"
            mf_st.write_text(json.dumps({
                "schema": progress.SCHEMA, "jobs": {"a": {"stage": stg, "state": None}},
            }), encoding="utf-8")
            self.assertEqual(sup.project_progress_manifest_digest(mf_st)["status"], "CONTINUE")
        mf_ready = Path(self.root) / "ready_only.fleet-progress.json"
        mf_ready.write_text(json.dumps({
            "schema": progress.SCHEMA, "jobs": {"a": {"stage": "READY", "state": None}},
        }), encoding="utf-8")
        self.assertEqual(sup.project_progress_manifest_digest(mf_ready)["status"], "HOLD")
        mf_leg_only = Path(self.root) / "legonly.fleet-progress.json"
        mf_leg_only.write_text(json.dumps({
            "schema": progress.SCHEMA, "solVerification": {"ok": True},
            "jobs": {"a": {"stage": "PASS", "state": "DONE", "run_id": "r1"}},
        }), encoding="utf-8")
        self.assertEqual(sup.project_progress_manifest_digest(mf_leg_only)["status"], "CONTINUE")
        self.assertEqual(sup.finalize_progress_manifest(mf_leg_only, dry_run=True)[0], 1)
        sol_only_dir = self.root / "data" / "agent-handoff" / "devin-fleet"
        sol_only_dir.mkdir(parents=True, exist_ok=True)
        mf_sol_only = sol_only_dir / "agy-solonly.fleet-progress.json"
        mf_sol_only.write_text(json.dumps({
            "schema": progress.SCHEMA, "recoveryStatus": "active",
            "solReviewTask": "a", "solReview": {"stage": "ACTIVE"},
            "jobs": {"a": {"stage": "PASS", "state": "DONE", "run_id": "r1"}},
        }), encoding="utf-8")
        self.assertIn(str(mf_sol_only), [d["manifest"] for d in sup.find_active_workspace_fleets(self.root)])
        sup_bad = Path(self.root) / "bad.supervisor.json"
        sup_bad.write_text('{"status":"RUNNING","intervalSec":"oops"}', encoding="utf-8")
        self.assertTrue(sup.read_supervisor_state(sup_bad)["exists"])
        mf_pair = Path(self.root) / "parity_nosol.fleet-progress.json"
        doc_pair = {
            "schema": progress.SCHEMA, "plan": "p.json", "slots": 4, "recoveryStatus": "active",
            "jobs": {
                "a": {"stage": "PASS", "state": "DONE", "run_id": "r1", "repairs": []},
                "b": {"stage": "SKIPPED", "state": "SKIPPED", "repairs": []},
            },
        }
        mf_pair.write_text(json.dumps(doc_pair), encoding="utf-8")
        self.assertEqual(progress.report(mf_pair, doc_pair)["status"], "READY_FOR_REVIEW")
        self.assertEqual(sup.project_progress_manifest_digest(mf_pair)["status"], "READY_FOR_REVIEW")
        self.assertEqual(sup.finalize_progress_manifest(mf_pair, dry_run=True)[0], 1)
        doc_leg = {**doc_pair, "solVerification": {"ok": True}}
        mf_pair.write_text(json.dumps(doc_leg), encoding="utf-8")
        self.assertEqual(progress.report(mf_pair, doc_leg)["status"], "CONTINUE")
        self.assertEqual(sup.project_progress_manifest_digest(mf_pair)["status"], "CONTINUE")
        self.assertEqual(sup.finalize_progress_manifest(mf_pair, dry_run=True)[0], 1)
        doc_sol_act = {**doc_pair, "solReview": {"stage": "ACTIVE"}}
        mf_pair.write_text(json.dumps(doc_sol_act), encoding="utf-8")
        self.assertEqual(progress.report(mf_pair, doc_sol_act)["status"], "CONTINUE")
        self.assertEqual(sup.project_progress_manifest_digest(mf_pair)["status"], "CONTINUE")
        self.assertEqual(sup.finalize_progress_manifest(mf_pair, dry_run=True)[0], 1)
        doc_sol_pass = {**doc_pair, "solReview": {"stage": "PASS"}}
        mf_pair.write_text(json.dumps(doc_sol_pass), encoding="utf-8")
        self.assertEqual(progress.report(mf_pair, doc_sol_pass)["status"], "READY_FOR_REVIEW")
        self.assertEqual(sup.project_progress_manifest_digest(mf_pair)["status"], "READY_FOR_REVIEW")
        self.assertEqual(sup.finalize_progress_manifest(mf_pair, dry_run=True)[0], 0)


if __name__ == "__main__":
    unittest.main()
