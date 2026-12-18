import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parent
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import checkpoint_doctor as doctor
import task_completion_gate as gate


class CompletionGateTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.state = self.root / "data/agent-handoff/codex-autonomy/example/state.md"
        self.output = self.root / "verified.json"
        self.output.write_text('{"checks":"PASS"}', encoding="utf-8")
        self.digest = hashlib.sha256(self.output.read_bytes()).hexdigest()
        self.doc = {
            "schemaVersion": doctor.CONTINUITY_SCHEMA, "taskId": "example",
            "instructionRef": "user:req-1", "revision": 1, "observedAt": "2026-11-27T09:00:00Z",
            "goal": "Apply and test the candidate", "nonGoals": [], "taskStatus": "active",
            "supersedes": None, "nextAction": "Apply the reviewed candidate",
            "accessFailures": [], "preferenceEvents": [], "blockers": [],
            "remaining": [{"id": "source", "status": "PARTIAL"}],
            "deliverables": [{"id": "source", "version": "v1", "source": str(self.output),
                              "sha256": self.digest, "deliveries": [{
                                  "method": "file", "environment": "desktop", "required": True,
                                  "destination": str(self.output), "status": "NOT_STARTED", "evidence": {},
                              }]}],
        }
        self.save()
        self.event = {"session_id": "session-1", "turn_id": "turn-1", "cwd": str(self.root),
                      "hook_event_name": "Stop", "stop_hook_active": False}
        gate.arm(self.root, "codex", "session-1", "turn-1", "example", "user:req-1", "desktop")

    def save(self):
        doctor.write_contract(self.state, self.doc, expected_revision=self.doc["revision"] - 1)

    def update(self, **fields):
        self.doc.update(fields)
        self.doc["revision"] += 1
        self.save()

    def finish(self):
        delivery = self.doc["deliverables"][0]["deliveries"][0]
        delivery.update(status="VERIFIED", evidence={
            "sha256": self.digest, "version": "v1", "taskRevision": self.doc["revision"] + 1,
            "environment": "desktop", "observedAt": self.doc["observedAt"],
        })
        self.update(remaining=[], taskStatus="completed")

    def test_partial_and_pending_continue_even_after_reopening_state(self):
        self.assertEqual(gate.inspect(self.root, "codex", self.event)["status"], "CONTINUE")
        self.assertEqual(gate.hook(self.root, "codex", self.event)["decision"], "block")
        self.assertEqual(gate.hook(self.root, "codex", self.event), {})
        self.update(remaining=[{"id": "source", "status": "PENDING", "runId": "exact-worker-id"}])
        self.assertEqual(gate.hook(self.root, "codex", dict(self.event, stop_hook_active=True))["decision"], "block")

    def test_candidate_report_with_empty_remaining_needs_verified_delivery(self):
        self.update(remaining=[])
        self.assertEqual(gate.inspect(self.root, "codex", self.event)["status"], "VERIFYING")
        self.assertEqual(gate.hook(self.root, "codex", self.event)["decision"], "block")
        self.finish()
        self.assertEqual(gate.inspect(self.root, "codex", self.event)["status"], "COMPLETED")
        self.output.write_text('{"checks":"changed"}', encoding="utf-8")
        self.assertEqual(gate.inspect(self.root, "codex", self.event)["status"], "VERIFYING")

    def test_external_hold_requires_evidence_for_each_remaining_item(self):
        self.update(remaining=[{"id": "source", "status": "BLOCKED"}])
        self.assertEqual(gate.inspect(self.root, "codex", self.event)["status"], "CONTINUE")
        self.update(remaining=[{"id": "source", "status": "BLOCKED", "evidence": "service-offline",
                                "resumeWhen": "service returns", "fallbacksExhausted": True}])
        self.assertEqual(gate.inspect(self.root, "codex", self.event)["status"], "BLOCKED")
        self.assertEqual(gate.hook(self.root, "codex", self.event), {})

    def test_external_hold_continues_independent_lanes_with_exact_run_ids(self):
        held = {"id": "remote-write", "status": "BLOCKED", "evidence": "hosted write authority missing",
                "resumeWhen": "exact hosted write approval is granted", "fallbacksExhausted": True,
                "runId": "remote-run-keep-me"}
        runnable = {"id": "local-loopback", "status": "PENDING", "runId": "exact-worker-id"}
        dependent = {"id": "dependent-sync", "status": "PENDING", "dependencies": ["remote-write"],
                     "runId": "dependent-run-id"}
        self.update(remaining=[held, runnable, dependent])
        result = gate.inspect(self.root, "codex", self.event)
        self.assertEqual(result["status"], "CONTINUE")
        self.assertEqual(result["continuationReason"], "CONTINUE_INDEPENDENT_LANES")
        self.assertEqual(result["runnableLaneIds"], ["local-loopback"])
        self.assertEqual(result["heldLaneIds"], ["remote-write"])
        runnable_lanes = {lane["id"]: lane for lane in result["runnableLanes"]}
        self.assertEqual(runnable_lanes["local-loopback"]["runId"], "exact-worker-id")
        self.assertNotIn("remote-write", runnable_lanes)
        self.assertNotIn("dependent-sync", runnable_lanes)
        self.assertEqual(result["heldLanes"][0]["runId"], "remote-run-keep-me")
        self.assertEqual(result["nextRunnableLane"]["runId"], "exact-worker-id")
        self.assertIn("exact-worker-id", result["nextLaneGuidance"])

        lane_error = dict(self.event, error={"status": 429, "laneId": "remote-write"})
        self.assertEqual(gate.codex_stop_disposition(lane_error, {"remote-write"}), "lane")
        self.assertEqual(gate.codex_stop_disposition(dict(self.event, error={"status": 429}),
                                                     {"remote-write"}), "stop")
        generic_stop = dict(self.event, last_assistant_message="RESULT: BLOCKED - no lane attribution")
        self.assertEqual(gate.hook(self.root, "codex", generic_stop), {})
        lane_stop = dict(self.event, last_assistant_message=(
            "RESULT: BLOCKED lane=remote-write - exact hosted approval missing"))
        continued = gate.hook(self.root, "codex", lane_stop)
        self.assertEqual(continued["decision"], "block")
        self.assertIn("CONTINUE_INDEPENDENT_LANES", continued["reason"])
        self.assertIn("local-loopback", continued["reason"])
        self.assertIn("exact-worker-id", continued["reason"])
        self.update(nextAction="Reworded prose without a lane or receipt transition")
        self.assertEqual(gate.hook(self.root, "codex", lane_stop), {})

    def test_all_external_lanes_blocked_stop_even_with_lane_block_wording(self):
        held = [{"id": "remote-write", "status": "BLOCKED", "evidence": "authority missing",
                 "resumeWhen": "approval is granted", "fallbacksExhausted": True},
                {"id": "provider-sync", "status": "BLOCKED", "evidence": "provider unavailable",
                 "resumeWhen": "provider recovers", "fallbacksExhausted": True}]
        self.update(remaining=held)
        result = gate.inspect(self.root, "codex", self.event)
        self.assertEqual(result["status"], "BLOCKED")
        self.assertNotIn("continuationReason", result)
        lane_stop = dict(self.event, last_assistant_message="RESULT: BLOCKED lane=remote-write - held")
        self.assertEqual(gate.hook(self.root, "codex", lane_stop), {})

    def test_postcompact_injects_preask_and_lane_continuation_posture(self):
        event = dict(self.event, hook_event_name="PostCompact", trigger="auto")
        output = gate.record_codex_compaction(self.root, event)
        context = output["hookSpecificOutput"]
        self.assertEqual(context["hookEventName"], "PostCompact")
        posture = context["additionalContext"]
        self.assertLessEqual(len(posture.encode("utf-8")), 1200)
        for phrase in ("8-step pre-ask investigation", "parse request", "approval scope",
                       "local evidence", "approved alternative", "reversibility/cost/risk",
                       "delegate or verify", "record and act", "lane-isolated continuation",
                       "independent runnable lanes", "resumeWhen", "401/403/429"):
            self.assertIn(phrase, posture)

    def test_postcompact_carries_exact_lane_probe_and_copyable_resume_hint(self):
        source = self.root / "scripts/example.py"
        source.parent.mkdir()
        source.write_text("local_boundary = True\n", encoding="utf-8")
        probe = {"kind": "source-check", "path": "scripts/example.py",
                 "sha256": doctor.file_digest(source), "selector": "local_boundary"}
        held = {"id": "remote-write", "status": "BLOCKED", "evidence": "hosted write authority missing",
                "resumeWhen": "exact hosted write approval is granted", "fallbacksExhausted": True,
                "runId": "remote-run-keep-me"}
        runnable = {"id": "local-loopback", "status": "PENDING", "runId": "exact-worker-id",
                    "nextProbe": probe}
        dependent = {"id": "dependent-sync", "status": "PENDING", "dependencies": ["remote-write"],
                     "runId": "dependent-run-id"}
        self.update(remaining=[held, runnable, dependent])
        event = dict(self.event, hook_event_name="PostCompact", trigger="auto")
        posture = gate.record_codex_compaction(self.root, event)["hookSpecificOutput"]["additionalContext"]
        digest = doctor.file_digest(self.state)
        resume = f"AWX_RESUME example user:req-1 {self.doc['revision']} {digest}"
        for text in ('"statePath":"data/agent-handoff/codex-autonomy/example/state.md"',
                     '"copyableResumeHint":"' + resume + '"',
                     '"runnableLaneIds":["local-loopback"]', '"heldLaneIds":["remote-write"]',
                     '"local-loopback":"exact-worker-id"', '"remote-write":"remote-run-keep-me"',
                     '"dependent-sync":"dependent-run-id"',
                     '"nextProbe"', '"kind":"source-check"', '"path":"scripts/example.py"',
                     '"selector":"local_boundary"', probe["sha256"]):
            self.assertIn(text, posture)

    def test_postcompact_over_budget_lane_details_keep_exact_checkpoint_bounded(self):
        lanes = [{"id": f"lane-{index:02d}", "status": "PENDING", "runId": f"run-{index:02d}"}
                 for index in range(40)]
        self.update(remaining=lanes)
        event = dict(self.event, hook_event_name="PostCompact", trigger="auto")
        posture = gate.record_codex_compaction(self.root, event)["hookSpecificOutput"]["additionalContext"]
        digest = doctor.file_digest(self.state)
        resume = f"AWX_RESUME example user:req-1 {self.doc['revision']} {digest}"
        self.assertLessEqual(len(posture.encode("utf-8")), gate.POST_COMPACT_CONTEXT_LIMIT)
        self.assertIn('"statePath":"data/agent-handoff/codex-autonomy/example/state.md"', posture)
        self.assertIn('"copyableResumeHint":"' + resume + '"', posture)
        self.assertIn('"runnableLaneCount":40', posture)
        self.assertIn('"runIdCount":40', posture)
        self.assertNotIn('"lanes"', posture)

    def test_postcompact_non_grammar_instruction_ref_is_not_copyable(self):
        digest = "c" * 64
        state_path = "data/agent-handoff/codex-autonomy/example/state.md"
        for instruction_ref in ("user:manual review", "manual-review"):
            with self.subTest(instruction_ref=instruction_ref):
                doc = dict(self.doc, instructionRef=instruction_ref)
                posture = gate.post_compact_posture(doc, state_path, digest)
                payload = json.loads(posture.split(" Continuity state: ", 1)[1])
                self.assertIsNone(payload["copyableResumeHint"])
                self.assertEqual(payload["resumeHintUnavailableReason"],
                                 "instructionRef-outside-resume-grammar")
                self.assertNotIn(f"AWX_RESUME example {instruction_ref}", posture)

    def test_postcompact_max_length_resume_identifiers_stay_within_budget(self):
        task_id = "a" * 120
        instruction_ref = "user:" + "b" * 256
        revision = 1234567890
        digest = "c" * 64
        state_path = f"data/agent-handoff/codex-autonomy/{task_id}/state.md"
        doc = dict(self.doc, taskId=task_id, instructionRef=instruction_ref,
                   revision=revision, remaining=[], blockers=[])
        posture = gate.post_compact_posture(doc, state_path, digest)
        self.assertLessEqual(len(posture.encode("utf-8")), gate.POST_COMPACT_CONTEXT_LIMIT)
        payload = json.loads(posture.split(" Continuity state: ", 1)[1])
        self.assertEqual(payload["statePath"], state_path)
        self.assertEqual(payload["stateSha256"], digest)
        expected = f"AWX_RESUME {task_id} {instruction_ref} {revision} {digest}"
        self.assertEqual(payload["copyableResumeHint"], expected)
        self.assertIsNotNone(gate.RESUME_REQUEST.fullmatch(payload["copyableResumeHint"]))

    def test_postcompact_bounded_candidate_keeps_probe_and_exact_lane_samples(self):
        digest = "c" * 64
        state_path = "data/agent-handoff/codex-autonomy/example/state.md"
        probe = {"kind": "focused-test", "path": "scripts/test_task_completion_gate.py",
                 "selector": "sample"}
        held = {"id": "held-remote-write", "status": "BLOCKED", "evidence": "approval missing",
                "resumeWhen": "approval granted", "fallbacksExhausted": True,
                "runId": "held-run-id"}
        runnable = []
        for index in range(18):
            lane = {"id": f"lane-{index:02d}-" + "x" * 24, "status": "PENDING",
                    "runId": f"run-{index:02d}-" + "y" * 24}
            if index == 0:
                lane["nextProbe"] = probe
            runnable.append(lane)
        doc = dict(self.doc, remaining=[held] + runnable, blockers=[])
        posture = gate.post_compact_posture(doc, state_path, digest)
        self.assertLessEqual(len(posture.encode("utf-8")), gate.POST_COMPACT_CONTEXT_LIMIT)
        payload = json.loads(posture.split(" Continuity state: ", 1)[1])
        self.assertEqual(payload["nextProbe"], probe)
        self.assertEqual(payload["runnableLaneCount"], 18)
        self.assertEqual(payload["heldLaneCount"], 1)
        self.assertEqual(payload["runIdCount"], 19)
        self.assertIs(payload["truncated"], True)
        self.assertTrue(payload["runnableLaneIds"])
        self.assertLess(len(payload["runnableLaneIds"]), 18)
        self.assertEqual(payload["heldLaneIds"], ["held-remote-write"])
        self.assertTrue(payload["runIds"])
        self.assertLess(len(payload["runIds"]), 19)
        expected_run_ids = {lane["id"]: lane["runId"] for lane in [held] + runnable}
        for lane_id in payload["runnableLaneIds"] + payload["heldLaneIds"]:
            self.assertIn(lane_id, expected_run_ids)
        for lane_id, run_id in payload["runIds"].items():
            self.assertEqual(expected_run_ids[lane_id], run_id)

    def test_turn_and_instruction_match_and_pause_are_enforced(self):
        self.assertIsNone(gate.inspect(self.root, "codex", dict(self.event, turn_id="turn-2")))
        self.assertIsNone(gate.inspect(self.root, "codex", dict(self.event, session_id="another")))
        self.update(taskStatus="paused")
        self.assertEqual(gate.inspect(self.root, "codex", self.event)["status"], "PAUSED")
        self.assertEqual(gate.hook(self.root, "codex", self.event), {})
        self.update(taskStatus="active", instructionRef="user:req-2", supersedes="user:req-1")
        self.assertEqual(gate.inspect(self.root, "codex", self.event)["status"], "STALE")
        resume = {"hook_event_name": "SessionStart", "source": "resume", "session_id": "session-1",
                  "cwd": str(self.root)}
        self.assertEqual(gate.resume_codex(self.root, resume), {})

    def test_antigravity_continues_model_stop_only(self):
        event = {"conversationId": "conversation-1", "workspacePaths": [str(self.root)],
                 "lastUserInput": "sample prompt", "executionNum": 1, "terminationReason": "model_stop",
                 "fullyIdle": True}
        session, execution = gate.agy_key(self.root, event)
        intake = gate.announce_agy(self.root, dict(event, invocationNum=0))
        self.assertIn(execution, json.dumps(intake))
        self.assertNotIn(event["lastUserInput"], json.dumps(intake))
        self.assertEqual(gate.announce_agy(self.root, dict(event, invocationNum=1)), {})
        gate.arm(self.root, "agy", session, execution, "example", "user:req-1", "desktop")
        self.assertEqual(gate.hook(self.root, "agy", event)["decision"], "continue")
        self.assertEqual(gate.hook(self.root, "agy", dict(event, executionNum=2)), {})
        unarmed = gate.hook(self.root, "agy", dict(event, lastUserInput="other prompt"))
        self.assertNotIn("decision", unarmed)
        self.assertEqual(unarmed["recoveryHint"]["kind"], "UNARMED")
        self.assertIs(unarmed["recoveryHint"]["authorizing"], False)
        gate.arm(self.root, "agy", session, execution, "example", "user:req-1", "desktop")
        self.assertEqual(gate.hook(self.root, "agy", dict(event, executionNum=3))["decision"], "continue")
        self.assertEqual(gate.hook(self.root, "agy", dict(event, terminationReason="error")), {})
        gate.arm(self.root, "agy", session, execution, "example", "user:req-1", "desktop")
        self.assertEqual(gate.hook(self.root, "agy", dict(event, executionNum=4))["decision"], "continue")

    def test_antigravity_continues_native_no_tool_call_stop(self):
        event = {"conversationId": "conversation-1", "workspacePaths": [str(self.root)],
                 "lastUserInput": "sample prompt", "executionNum": 0,
                 "terminationReason": "NO_TOOL_CALL", "fullyIdle": True}
        session, execution = gate.agy_key(self.root, event)
        gate.arm(self.root, "agy", session, execution, "example", "user:req-1", "desktop")
        self.assertEqual(gate.hook(self.root, "agy", event).get("decision"), "continue")
        self.assertEqual(gate.hook(self.root, "agy", dict(event, executionNum=1)), {})

    def test_bound_checkpoint_continues_with_fresh_observations_beyond_legacy_limit(self):
        with patch.object(gate, "MAX_CONTINUATIONS", 2):
            self.assertEqual(gate.hook(self.root, "codex", self.event)["decision"], "block")
            self.update(remaining=[{"id": "source", "status": "RUNNING"}])
            self.assertEqual(gate.hook(self.root, "codex", self.event)["decision"], "block")
            self.update(remaining=[{"id": "source", "status": "VERIFYING"}])
            self.assertEqual(gate.hook(self.root, "codex", self.event)["decision"], "block")
            self.assertEqual(gate.hook(self.root, "codex", self.event), {})
            self.assertEqual(gate.inspect(self.root, "codex", self.event)["status"], "CONTINUE")

    def test_rearming_same_binding_does_not_reset_attempts(self):
        self.assertEqual(gate.hook(self.root, "codex", self.event)["decision"], "block")
        gate.arm(self.root, "codex", "session-1", "turn-1", "example", "user:req-1", "desktop")
        self.assertEqual(gate.hook(self.root, "codex", self.event), {})

    def test_same_counts_with_new_open_item_continue(self):
        self.assertEqual(gate.hook(self.root, "codex", self.event)["decision"], "block")
        self.update(remaining=[{"id": "rollout", "status": "PARTIAL"}])
        self.assertEqual(gate.hook(self.root, "codex", self.event)["decision"], "block")

    def test_reworded_checkpoint_prompts_one_pivot_then_stops(self):
        self.assertEqual(gate.hook(self.root, "codex", self.event)["decision"], "block")
        continuation = dict(self.event, stop_hook_active=True)
        self.update(nextAction="Apply the candidate again",
                    remaining=[{"id": "source", "status": "PARTIAL", "summary": "New wording"}])
        self.assertIn("different approach", gate.hook(self.root, "codex", continuation)["reason"])
        gate.arm(self.root, "codex", "session-1", "turn-1", "example", "user:req-1", "desktop")
        self.update(nextAction="One more candidate application")
        self.assertEqual(gate.hook(self.root, "codex", continuation), {})
        self.assertEqual(gate.inspect(self.root, "codex", self.event)["status"], "CONTINUE")
        self.update(remaining=[{"id": "source", "status": "VERIFYING"}])
        self.assertEqual(gate.hook(self.root, "codex", continuation)["decision"], "block")

    def test_stalled_hook_continues_only_for_a_distinct_current_probe(self):
        self.assertEqual(gate.hook(self.root, "codex", self.event)["decision"], "block")
        continuation = dict(self.event, stop_hook_active=True)
        self.assertIn("different approach", gate.hook(self.root, "codex", continuation)["reason"])
        self.assertEqual(gate.hook(self.root, "codex", continuation), {})
        source = self.root / "scripts/example.py"
        source.parent.mkdir()
        source.write_bytes(b"first_boundary = 1\nsecond_boundary = 2\nthird_boundary = 3\nfourth_boundary = 4\n")
        item = {"id": "source", "status": "PARTIAL"}
        probe = {"kind": "source-check", "path": "scripts/example.py",
                 "sha256": "0" * 64, "selector": "first_boundary"}
        self.update(remaining=[dict(item, nextProbe=probe)])
        self.assertEqual(gate.hook(self.root, "codex", continuation), {})
        probe["sha256"] = doctor.file_digest(source)
        self.update(remaining=[dict(item, nextProbe=probe)])
        self.assertEqual(gate.hook(self.root, "codex", dict(continuation, error="HTTP 429")), {})
        self.assertIn("first_boundary", gate.hook(self.root, "codex", continuation)["reason"])
        gate.arm(self.root, "codex", "session-1", "turn-1", "example", "user:req-1", "desktop")
        self.update(remaining=[dict(item, nextProbe=dict(probe, kind="independent-review",
                                                        hypothesis="renamed"))])
        self.assertEqual(gate.hook(self.root, "codex", continuation), {})
        self.update(remaining=[dict(item, nextProbe=dict(probe, selector="missing_boundary"))])
        self.assertEqual(gate.hook(self.root, "codex", continuation), {})
        self.update(remaining=[dict(item, nextProbe=dict(probe, selector="second_boundary"))])
        self.assertIn("second_boundary", gate.hook(self.root, "codex", continuation)["reason"])
        for selector in ("third_boundary", "fourth_boundary"):
            self.update(remaining=[dict(item, nextProbe=dict(probe, selector=selector))])
            self.assertIn(selector, gate.hook(self.root, "codex", continuation)["reason"])
        self.assertEqual(gate.hook(self.root, "codex", continuation), {})
        self.assertEqual(gate.inspect(self.root, "codex", self.event)["status"], "CONTINUE")

    def test_blocked_item_with_remaining_fallback_can_recover(self):
        source = self.root / "scripts/example.py"
        source.parent.mkdir()
        source.write_text("local_fallback = True\n", encoding="utf-8")
        blocked = {"id": "source", "status": "BLOCKED", "evidence": "provider unavailable",
                   "resumeWhen": "provider recovers", "fallbacksExhausted": False,
                   "nextProbe": {"kind": "source-check", "path": "scripts/example.py",
                                 "sha256": doctor.file_digest(source), "selector": "local_fallback"}}
        self.update(remaining=[blocked])
        self.assertEqual(gate.hook(self.root, "codex", self.event)["decision"], "block")
        active = dict(self.event, stop_hook_active=True)
        self.assertIn("different approach", gate.hook(self.root, "codex", active)["reason"])
        self.assertEqual(gate.hook(self.root, "codex", dict(active, error="HTTP 429")), {})
        self.assertIn("local_fallback", gate.hook(self.root, "codex", active)["reason"])
        self.assertEqual(gate.hook(self.root, "codex", active), {})
        self.update(remaining=[dict(blocked, fallbacksExhausted=True)])
        self.assertEqual(gate.inspect(self.root, "codex", active)["status"], "BLOCKED")
        self.assertEqual(gate.hook(self.root, "codex", active), {})

    def test_new_turn_fences_automatic_checks_from_older_turn(self):
        gate.arm(self.root, "codex", "session-1", "turn-2", "example", "user:req-1", "desktop")
        self.assertEqual(gate.inspect(self.root, "codex", self.event)["status"], "CONTINUE")
        mismatch = gate.hook(self.root, "codex", self.event)
        self.assertNotIn("decision", mismatch)
        hint = mismatch["recoveryHint"]
        self.assertEqual(hint["kind"], "ANCHOR_MISMATCH")
        self.assertIs(hint["authorizing"], False)
        self.assertEqual(hint["anchorExecution"], "turn-2")
        self.assertEqual(hint["eventExecution"], "turn-1")
        self.assertIn("execution", hint["mismatchedFields"])
        self.assertIn("grants no authority", hint["resumeCondition"])
        self.assertEqual(gate.hook(self.root, "codex", dict(self.event, turn_id="turn-2"))["decision"], "block")

    def test_same_task_keeps_progress_and_pivot_across_compacted_turns(self):
        self.assertEqual(gate.hook(self.root, "codex", self.event)["decision"], "block")
        active = dict(self.event, stop_hook_active=True)
        self.assertIn("different approach", gate.hook(self.root, "codex", active)["reason"])
        resume = dict(self.event, hook_event_name="SessionStart", source="compact")
        interventions = []
        for turn in ("turn-2", "turn-3"):
            self.assertIn("example/state.md", json.dumps(gate.resume_codex(self.root, resume)))
            gate.arm(self.root, "codex", "session-1", turn, "example", "user:req-1", "desktop")
            current = dict(self.event, turn_id=turn)
            interventions.extend(gate.hook(self.root, "codex", dict(current, stop_hook_active=flag))
                                 for flag in (False, True))
        self.assertEqual(sum(map(bool, interventions)), 0)
        self.update(remaining=[{"id": "source", "status": "VERIFYING"}])
        self.assertEqual(gate.hook(self.root, "codex", current)["decision"], "block")

    def test_unattested_source_edits_do_not_buy_automatic_continuations(self):
        source = self.root / "sample.py"
        source.write_text("observed = True\n", encoding="utf-8")
        gate.arm(self.root, "codex", "session-1", "turn-2", "example", "user:req-1", "desktop", ["sample.py"])
        event = dict(self.event, turn_id="turn-2")
        self.assertEqual(gate.hook(self.root, "codex", event)["decision"], "block")
        active = dict(event, stop_hook_active=True)
        results = []
        for index in range(5):
            source.write_text(f"observed = True\n# comment {index}\n", encoding="utf-8")
            results.append(gate.hook(self.root, "codex", active))
        self.assertEqual(sum(map(bool, results)), 1)
        self.assertIn("different approach", results[0]["reason"])
        self.assertEqual(gate.inspect(self.root, "codex", event)["status"], "CONTINUE")

    def test_rearm_imports_progress_from_the_legacy_active_turn(self):
        anchor = gate.binding_store(self.root, "codex", "session-1", "session-anchor")
        turn = gate.binding_store(self.root, "codex", "session-1", "turn-1")
        binding = gate.get_binding(turn)
        token = gate.progress_token(self.root, binding, gate.assess(self.root, binding))
        binding.update(seen=[token], pivoted=True)
        gate.save_binding(turn, binding)
        self.assertEqual(gate.get_binding(anchor)["seen"], [])
        gate.arm(self.root, "codex", "session-1", "turn-2", "example", "user:req-1", "desktop")
        active = dict(self.event, turn_id="turn-2", stop_hook_active=True)
        self.assertEqual(gate.hook(self.root, "codex", active), {})

    def test_legacy_source_bound_upgrade_preserves_a_spent_pivot(self):
        source = self.root / "sample.py"
        source.write_bytes(b"observed = True\n")
        gate.arm(self.root, "codex", "session-1", "turn-2", "example", "user:req-1",
                 "desktop", ["sample.py"])
        anchor = gate.binding_store(self.root, "codex", "session-1", "session-anchor")
        binding = gate.get_binding(anchor)
        result = gate.assess(self.root, binding)
        snapshot = {key: value for key, value in result.items() if key != "revision"}
        snapshot.update(work=[("source", "PARTIAL")], receipts=[],
                        sources={"sample.py": doctor.file_digest(source)})
        legacy = hashlib.sha256(json.dumps(snapshot, sort_keys=True).encode()).hexdigest()
        alternate = {**snapshot, "work": [("source", "RUNNING")], "remaining": {"RUNNING": 1}}
        prior = hashlib.sha256(json.dumps(alternate, sort_keys=True).encode()).hexdigest()
        binding.update(seen=[prior, legacy], pivoted=True)
        gate.save_binding(anchor, binding)

        gate.arm(self.root, "codex", "session-1", "turn-3", "example", "user:req-1", "desktop")
        event = dict(self.event, turn_id="turn-3", stop_hook_active=True)
        self.assertEqual(gate.hook(self.root, "codex", event), {})
        normalized = gate.progress_token(self.root, binding, result)
        self.assertEqual(gate.get_binding(anchor)["seen"], [prior, normalized])
        self.update(remaining=[{"id": "source", "status": "RUNNING"}])
        with patch.object(gate, "progress_snapshot", wraps=gate.progress_snapshot) as observed:
            self.assertEqual(gate.hook(self.root, "codex", event), {})
            self.assertEqual(observed.call_count, 1)
        self.assertEqual(gate.get_binding(anchor)["legacySeen"], [])
        source.write_bytes(b"observed = True\n# comment only\n")
        self.assertEqual(gate.hook(self.root, "codex", event), {})
        self.update(remaining=[{"id": "source", "status": "VERIFYING"}])
        self.assertEqual(gate.hook(self.root, "codex", event)["decision"], "block")

    def test_new_session_reads_only_an_exact_active_resume_request(self):
        digest = doctor.file_digest(self.state)
        request = f"AWX_RESUME example user:req-1 1 {digest}"
        event = dict(self.event, session_id="fresh-session", hook_event_name="UserPromptSubmit",
                     prompt=request + "\r\nRun the next check.")
        reply = gate.resume_codex_prompt(self.root, event)["hookSpecificOutput"]
        self.assertEqual(reply["hookEventName"], "UserPromptSubmit")
        self.assertIn("example/state.md", reply["additionalContext"])
        self.assertIn(digest, reply["additionalContext"])
        self.assertIsNone(gate.get_binding(gate.binding_store(self.root, "codex", "fresh-session", "session-anchor")))
        for prompt in ("ordinary prompt", "discussion\n" + request, request.replace(" 1 ", " 2 "),
                       request.replace("example", "../example"), request.replace(digest, "0" * 64)):
            self.assertEqual(gate.resume_codex_prompt(self.root, dict(event, prompt=prompt)), {})
        self.assertEqual(gate.resume_codex_prompt(self.root, dict(event, cwd=str(self.root.parent))), {})
        self.update(taskStatus="paused")
        paused = request.replace(" 1 ", " 2 ").replace(digest, doctor.file_digest(self.state))
        self.assertEqual(gate.resume_codex_prompt(self.root, dict(event, prompt=paused)), {})

    def test_explicit_stop_status_and_structured_result_preempt_armed_work(self):
        for fields in ({"status": "paused"}, {"status": "hold"},
                       {"last_assistant_message": "RESULT: BLOCKED - HTTP 429\n\nLOOP_CHECKS: 0/1"}):
            with self.subTest(fields=fields):
                self.assertEqual(gate.hook(self.root, "codex", {**self.event, **fields}), {})
        self.assertEqual(gate.hook(self.root, "codex", dict(
            self.event, last_assistant_message="The fixture checks HTTP 429 reporting."))["decision"], "block")

    def test_same_fulfilled_obligation_with_new_report_bytes_is_not_progress(self):
        delivery = self.doc["deliverables"][0]["deliveries"][0]
        delivery.update(status="VERIFIED", evidence={"sha256": self.digest})
        self.update()
        self.assertEqual(gate.hook(self.root, "codex", self.event)["decision"], "block")
        self.output.write_text('{"checks":"PASS","runId":"copies-2"}', encoding="utf-8")
        digest = doctor.file_digest(self.output)
        self.doc["deliverables"][0]["sha256"] = delivery["evidence"]["sha256"] = digest
        self.update()
        self.assertEqual(gate.hook(self.root, "codex", self.event), {})

    def test_compaction_cannot_resume_changed_goal_under_same_instruction(self):
        changed = dict(self.doc, goal="Replace the user outcome")
        self.state.write_text(doctor.CONTRACT_PREFIX + json.dumps(changed) + "\n", encoding="utf-8")
        resume = {"hook_event_name": "SessionStart", "source": "compact", "session_id": "session-1",
                  "cwd": str(self.root)}
        self.assertEqual(gate.inspect(self.root, "codex", self.event)["status"], "STALE")
        self.assertEqual(gate.resume_codex(self.root, resume), {})
        for turn in ("turn-1", "turn-2"):
            with self.subTest(turn=turn), self.assertRaisesRegex(ValueError, "resume-contract-changed"):
                gate.arm(self.root, "codex", "session-1", turn, "example", "user:req-1", "desktop")

    def test_stale_hook_emits_structured_non_authorizing_recovery_hint(self):
        self.update(instructionRef="user:req-2", supersedes="user:req-1")
        output = gate.hook(self.root, "codex", self.event)
        self.assertNotIn("decision", output)
        hint = output["recoveryHint"]
        self.assertEqual(hint["schema"], "completion-recovery-hint/v1")
        self.assertEqual(hint["kind"], "STALE")
        self.assertIs(hint["authorizing"], False)
        self.assertEqual(hint["statePath"], "data/agent-handoff/codex-autonomy/example/state.md")
        self.assertIn("instructionRef", hint["contractMismatches"])
        self.assertNotIn("copyableResumeHint", hint)
        self.assertIn("stateSha256", hint)
        self.assertIn("AWX_RESUME <taskId>", hint["resumeHintFormat"])
        self.assertIn("grants no authority", hint["resumeCondition"])

    def test_dropping_required_delivery_cannot_mark_work_complete(self):
        changed = dict(self.doc, taskStatus="completed", deliverables=[], remaining=[])
        self.state.write_text(doctor.CONTRACT_PREFIX + json.dumps(changed) + "\n", encoding="utf-8")
        self.assertEqual(gate.inspect(self.root, "codex", self.event)["status"], "STALE")

    def test_new_turn_keeps_source_attestation_when_source_option_is_omitted(self):
        (self.root / "source.py").write_text("observed = True", encoding="utf-8")
        gate.arm(self.root, "codex", "source-sess", "turn-1", "example", "user:req-1",
                 "desktop", ["source.py"])
        gate.arm(self.root, "codex", "source-sess", "turn-2", "example", "user:req-1", "desktop")
        self.finish()
        result = gate.inspect(self.root, "codex", dict(self.event, session_id="source-sess", turn_id="turn-2"))
        self.assertEqual(result["status"], "VERIFYING")
        self.assertEqual(result["errors"], ["source-postimage-unverified"])

    def test_armed_provider_stop_never_continues(self):
        for status in (401, 403, 429):
            for signal in ({"error": f"HTTP {status}"}, {"status": status},
                           {"error": {"status": status}},
                           {"last_assistant_message": f"[API 실패: sample/model] Failed (status: {status})"},
                           {"last_assistant_message": f"[API 실패: sample/model] Failed (status: {status})\r\nChecked."}):
                with self.subTest(signal=signal):
                    stopped = dict(self.event, **signal, stop_hook_active=True)
                    self.assertTrue(gate.codex_stop_requested(stopped))
                    self.assertEqual(gate.hook(self.root, "codex", stopped), {})
        self.assertEqual(gate.hook(self.root, "codex", self.event)["decision"], "block")

    def test_only_observed_receipt_advances_same_work_item(self):
        self.assertEqual(gate.hook(self.root, "codex", self.event)["decision"], "block")
        delivery = self.doc["deliverables"][0]["deliveries"][0]
        delivery.update(status="VERIFIED", evidence={"sha256": self.digest})
        self.output.unlink()
        self.update()
        self.assertEqual(gate.hook(self.root, "codex", self.event), {})
        self.output.write_text('{"checks":"PASS"}', encoding="utf-8")
        self.assertEqual(gate.hook(self.root, "codex", self.event)["decision"], "block")

    def test_candidate_hash_cannot_substitute_for_applied_source(self):
        relative = "token_budget.py"
        src = self.root / relative
        src.write_text("old = True", encoding="utf-8")
        postimage = b"old = False"
        gate.arm(self.root, "codex", "session-1", "turn-2", "example", "user:req-1", "desktop", [relative])
        event = dict(self.event, turn_id="turn-2")
        self.doc["deliverables"][0]["deliveries"][0]["evidence"]["sourcePostimages"] = {
            relative: hashlib.sha256(postimage).hexdigest()
        }
        evidence = self.doc["deliverables"][0]["deliveries"][0]["evidence"].copy()
        self.finish()
        evidence.update(self.doc["deliverables"][0]["deliveries"][0]["evidence"])
        evidence["taskRevision"] = self.doc["revision"] + 1
        self.doc["deliverables"][0]["deliveries"][0]["evidence"] = evidence
        self.update()
        self.assertEqual(gate.inspect(self.root, "codex", event)["errors"], ["source-postimage-unverified"])
        src.write_bytes(postimage)
        self.assertEqual(gate.inspect(self.root, "codex", event)["status"], "COMPLETED")

    def test_new_hook_process_resumes_same_checkpoint_without_repeating_a_stop(self):
        def run():
            argv = [sys.executable, "-B", gate.__file__, "--root", str(self.root), "hook", "codex"]
            child = subprocess.run(argv, input=json.dumps(self.event), encoding="utf-8",
                                   capture_output=True, timeout=10, check=True)
            return json.loads(child.stdout)

        self.assertEqual(run()["decision"], "block")
        self.assertEqual(run(), {})
        self.update(remaining=[{"id": "verification", "status": "VERIFYING"}])
        self.assertEqual(run()["decision"], "block")
        self.finish()
        self.assertEqual(run(), {})

    def test_desktop_resume_uses_exact_session_checkpoint_and_leaves_finished_alone(self):
        event = {"hook_event_name": "SessionStart", "source": "resume", "session_id": "session-1",
                 "cwd": str(self.root)}
        self.assertIn("example/state.md", json.dumps(gate.resume_codex(self.root, event)))
        self.assertIn("example/state.md", json.dumps(gate.resume_codex(self.root, dict(event, source="compact"))))
        self.assertEqual(gate.resume_codex(self.root, dict(event, session_id="other-session")), {})
        self.assertEqual(gate.resume_codex(self.root, dict(event, source="startup")), {})
        self.finish()
        self.assertEqual(gate.resume_codex(self.root, event), {})

    def test_cancelled_turn_stops_without_checkpoint_resume(self):
        self.update(taskStatus="cancelled")
        self.assertEqual(gate.inspect(self.root, "codex", self.event)["status"], "CANCELLED")
        self.assertEqual(gate.hook(self.root, "codex", self.event), {})
        event = {"hook_event_name": "SessionStart", "source": "resume", "session_id": "session-1",
                 "cwd": str(self.root)}
        self.assertEqual(gate.resume_codex(self.root, event), {})

    def test_exact_desktop_anchor_restarts_a_bound_fleet_but_not_on_pause(self):
        plan = self.state.parent / "test.plan.json"
        plan.write_text("{}", encoding="utf-8")
        manifest = self.state.parent / "test.fleet-progress.json"
        manifest.write_text(json.dumps({"schema": "devin-fleet-progress/v1",
            "executionOwner": "codex", "plan": str(plan)}), encoding="utf-8")
        gate.arm(self.root, "codex", "fleet-session", "session-anchor", "example", "user:req-1",
                 "desktop", fleet_manifest=manifest.relative_to(self.root).as_posix())
        event = {"hook_event_name": "SessionStart", "source": "resume", "session_id": "fleet-session",
                 "cwd": str(self.root)}
        with patch("devin_fleet_progress.start_handoff") as spawn:
            self.assertTrue(gate.resume_codex(self.root, event))
            self.assertEqual(gate.resume_codex(self.root, dict(event, session_id="other-session")), {})
            self.update(taskStatus="paused")
            self.assertEqual(gate.resume_codex(self.root, event), {})
        spawn.assert_called_once_with(self.root, manifest)

    def test_agy_quota_resumes_bound_fleet_but_user_cancellation_does_not(self):
        event = {"workspacePaths": [str(self.root)], "conversationId": "agy-fleet-session",
                 "lastUserInput": "Fixture task", "fullyIdle": True, "terminationReason": "error",
                 "error": "RESOURCE_EXHAUSTED"}
        _, digest = gate.agy_key(self.root, event)
        manifest = self.root / "data/agent-handoff/devin-fleet" / f"agy-{digest[:24]}.fleet-progress.json"
        with patch.object(gate, "resume_fleet", return_value=True) as launch:
            self.assertEqual(gate.hook(self.root, "agy", event), {})
            self.assertEqual(gate.hook(self.root, "agy", dict(event, terminationReason="user_cancelled")), {})
            self.assertEqual(gate.hook(self.root, "agy", dict(event, error="HTTP 403, quota")), {})
        launch.assert_called_once_with(self.root, manifest)

    def test_native_compaction_receipts_are_bound_to_the_exact_turn(self):
        event = dict(self.event, hook_event_name="PreCompact", trigger="auto", summary="private-payload-marker")
        store = gate.binding_store(self.root, "codex", event["session_id"], event["turn_id"])
        evidence = gate.Store(store.dir / "compaction").state_path
        gate.record_codex_compaction(self.root, dict(event, turn_id="another-turn"))
        self.assertFalse(evidence.exists())
        self.assertEqual(gate.record_codex_compaction(self.root, event), {})
        self.assertTrue(evidence.is_file())
        first = json.loads(evidence.read_text(encoding="utf-8"))["pending"]
        self.assertNotIn("private-payload-marker", evidence.read_text(encoding="utf-8"))
        self.assertEqual(first["phase"], "before")
        self.update(remaining=[{"id": "verification", "status": "VERIFYING"}])
        gate.record_codex_compaction(self.root, dict(event, hook_event_name="PostCompact"))
        last = json.loads(evidence.read_text(encoding="utf-8"))["lastCompleted"]["after"]
        self.assertEqual(last["revision"], first["revision"] + 1)
        self.assertNotEqual(last["sha256"], first["sha256"])
        gate.record_codex_compaction(self.root, event)
        interrupted = json.loads(evidence.read_text(encoding="utf-8"))
        self.assertEqual(interrupted["pending"]["generation"], 2)
        self.assertEqual(interrupted["lastCompleted"]["generation"], 1)
        gate.record_codex_compaction(self.root, dict(event, hook_event_name="PostCompact", trigger="manual"))
        self.assertEqual(json.loads(evidence.read_text(encoding="utf-8")), interrupted)

    def test_pending_and_rejected_receipts_cannot_complete_attachment_delivery(self):
        revision = self.doc["revision"] + 1
        receipt = self.root / "attachment-receipt.json"
        attachment = {"method": "attachment", "required": True, "destination": "chat:fixture",
                      "environment": "desktop", "status": "VERIFIED", "evidence": {
                          "sha256": self.digest, "version": "v1", "taskRevision": revision,
                          "environment": "desktop", "observedAt": self.doc["observedAt"],
                          "receipt": str(receipt)}}
        self.doc["deliverables"][0]["deliveries"].append(attachment)
        self.finish()
        binding = {"artifactId": "source", "method": "attachment", "destination": "chat:fixture",
                   "sha256": self.digest, "version": "v1", "taskRevision": revision,
                   "environment": "desktop", "sourceRef": "tool:fixture",
                   "observedAt": self.doc["observedAt"]}
        for outcome in ("pending", "rejected"):
            receipt.write_text(json.dumps({**binding, "status": outcome}), encoding="utf-8")
            result = gate.inspect(self.root, "codex", self.event)
            self.assertEqual(result["status"], "VERIFYING")
            self.assertIn("attachment-receipt-unbound", result["errors"])
        self.assertEqual(gate.hook(self.root, "codex", self.event)["decision"], "block")
        receipt.write_text(json.dumps({**binding, "status": "delivered"}), encoding="utf-8")
        self.assertEqual(gate.inspect(self.root, "codex", self.event)["status"], "COMPLETED")
        self.assertEqual(gate.hook(self.root, "codex", self.event), {})

    def test_subdir_cwd_accepted_and_outside_cwd_ignored(self):
        sub = self.root / "scripts"
        sub.mkdir(exist_ok=True)
        outside = self.root.parent / "outside-dir"
        self.assertIsNotNone(gate.execution_key(self.root, "codex", dict(self.event, cwd=str(sub))))
        self.assertIsNone(gate.execution_key(self.root, "codex", dict(self.event, cwd=str(outside))))
        res_ev = {"hook_event_name": "SessionStart", "source": "resume", "session_id": "session-1", "cwd": str(sub)}
        self.assertIn("example/state.md", json.dumps(gate.resume_codex(self.root, res_ev)))
        self.assertEqual(gate.resume_codex(self.root, dict(res_ev, cwd=str(outside))), {})

    def _running_fleet(self, manifest, job="j1"):
        manifest.parent.mkdir(parents=True, exist_ok=True)
        plan = manifest.with_name("test.plan.json")
        plan.write_text("{}", encoding="utf-8")
        manifest.write_text(json.dumps({
            "schema": "devin-fleet-progress/v1", "recoveryStatus": "active",
            "executionOwner": "codex", "plan": str(plan),
            "jobs": {job: {"stage": "ACTIVE", "state": "RUNNING", "run_id": f"run-{job}"}},
        }), encoding="utf-8")

    def test_unbound_stop_does_not_scan_or_block_on_foreign_fleet(self):
        foreign = self.root / "data/agent-handoff/devin-fleet/foreign.fleet-progress.json"
        self._running_fleet(foreign)
        event = dict(self.event, session_id="unbound")
        with patch("devin_fleet_supervisor_helper.find_active_workspace_fleets",
                   side_effect=AssertionError("workspace scan")):
            for current in (event, dict(event, turn_id=None)):
                output = gate.hook(self.root, "codex", current)
                self.assertNotIn("decision", output)
                hint = output["recoveryHint"]
                self.assertEqual(hint["kind"], "UNARMED")
                self.assertIs(hint["authorizing"], False)
                self.assertIn("AWX_RESUME <taskId>", hint["resumeHintFormat"])
                self.assertIn("grants no authority", hint["resumeCondition"])
            self.assertEqual(gate.hook(self.root, "codex", dict(event, session_id=None)), {})

    def test_bound_stop_observes_only_its_fleet_and_continues_on_progress(self):
        owned = self.state.parent / "owned.fleet-progress.json"
        foreign = self.root / "data/agent-handoff/devin-fleet/foreign.fleet-progress.json"
        self._running_fleet(owned)
        self._running_fleet(foreign)
        gate.arm(self.root, "codex", "fleet-session", "session-anchor", "example",
                 "user:req-1", "desktop", fleet_manifest=owned.relative_to(self.root).as_posix())
        event = dict(self.event, session_id="fleet-session", turn_id=None)
        with patch("devin_fleet_supervisor_helper.find_active_workspace_fleets",
                   side_effect=AssertionError("workspace scan")):
            result = gate.hook(self.root, "codex", event)
            self.assertEqual(result["decision"], "block")
            self.assertIn(owned.name, result["reason"])
            self.assertNotIn(foreign.name, result["reason"])
            self._running_fleet(foreign, "j2")
            self.assertEqual(gate.hook(self.root, "codex", event), {})
            self._running_fleet(owned, "j2")
            for stop in ("circuit breaker open", "HTTP/1.1 429", "HTTP/2 403", "HTTP 401"):
                self.assertEqual(gate.hook(self.root, "codex",
                                           dict(event, last_assistant_message=stop)), {})
            self.assertEqual(gate.hook(self.root, "codex",
                                       dict(event, last_assistant_message="429 documents processed"))["decision"],
                             "block")
            self.assertEqual(gate.hook(self.root, "codex", dict(event, turn_id="next-turn")), {})
            self.update(taskStatus="paused")
            self._running_fleet(owned, "j3")
            self.assertEqual(gate.hook(self.root, "codex", event), {})

    def test_fleet_continue_cap_emits_explicit_non_authorizing_receipt(self):
        owned = self.state.parent / "owned.fleet-progress.json"
        self._running_fleet(owned)
        gate.arm(self.root, "codex", "fleet-session", "session-anchor", "example",
                 "user:req-1", "desktop", fleet_manifest=owned.relative_to(self.root).as_posix())
        event = dict(self.event, session_id="fleet-session", turn_id=None)
        with patch.object(gate, "MAX_CONTINUATIONS", 1):
            first = gate.hook(self.root, "codex", event)
            self.assertEqual(first["decision"], "block")
            self._running_fleet(owned, "j2")
            output = gate.hook(self.root, "codex", event)
        self.assertNotIn("decision", output)
        receipt = output["receipt"]
        self.assertEqual(receipt["schema"], "completion-fleet-cap-receipt/v1")
        self.assertEqual(receipt["kind"], "FLEET_CONTINUE_CAP")
        self.assertIs(receipt["authorizing"], False)
        self.assertEqual(receipt["continuationCount"], 1)
        self.assertEqual(receipt["cap"], 1)
        self.assertEqual(receipt["fleetManifest"], owned.relative_to(self.root).as_posix())
        self.assertEqual(receipt["statePath"], "data/agent-handoff/codex-autonomy/example/state.md")
        self.assertEqual(receipt["runIds"], {"j2": "run-j2"})
        self.assertIn("fresh explicitly armed continuation", receipt["resumeCondition"])
        self.assertIn("do not continue this binding silently", receipt["resumeCondition"])
        self.assertEqual(receipt["resumeWhen"], receipt["resumeCondition"])
