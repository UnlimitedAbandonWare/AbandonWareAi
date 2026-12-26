import asyncio
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import typing
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import agy_fleet_hook  # noqa: E402
import agy_fleet_mcp  # noqa: E402


class AgyFleetMcpAndHookTests(unittest.TestCase):
    def test_campaign_cockpit_preserves_control_state_within_formatted_utf8_budget(self):
        packet = {
            "ok": True, "campaignId": "handoff-1", "cycleStage": "USER_STOPPED",
            "executionOwner": "agy", "subDealer": "codex",
            "commandHandoff": {"id": "receipt-1", "status": "AWAITING_ACK", "to": "codex"},
            "termination": {"terminate": False, "status": "CONTINUE", "remainingCount": 6,
                            "nextReadyIds": ["task-" + "a" * 70] * 6},
            "solRoles": {"sol-5": "PENDING"},
            "compactionCard": {"directiveRevision": 3, "intentVerified": True,
                               "driftDetected": False, "remainingAcceptance": ["검증" * 70] * 3},
        }
        original = json.dumps(packet)
        with patch.object(agy_fleet_mcp, "_refresh_modules"), patch.object(
                agy_fleet_mcp, "_campaign_dispatch_from_selector", return_value=packet):
            result = agy_fleet_mcp.agy_turn_cockpit(focus="campaign:handoff-1")
        self.assertLess(agy_fleet_mcp._wire_bytes(result), agy_fleet_mcp.COCKPIT_MAX_BYTES)
        self.assertTrue(result["truncated"])
        for key in ("ok", "campaignId", "cycleStage", "executionOwner", "commandHandoff", "solRoles"):
            self.assertEqual(result[key], packet[key])
        self.assertEqual(result["compactionCard"]["directiveRevision"], 3)
        self.assertFalse(result["termination"]["terminate"])
        self.assertEqual(result["termination"]["remainingCount"], 6)
        self.assertEqual(json.dumps(packet), original)

    def test_campaign_cockpit_keeps_small_packets_and_fails_closed_on_oversized_control(self):
        packet = {"ok": True, "campaignId": "handoff-2", "cycleStage": "USER_STOPPED",
                  "termination": {"status": "CONTINUE", "terminate": False}}
        with patch.object(agy_fleet_mcp, "_refresh_modules"), patch.object(
                agy_fleet_mcp, "_campaign_dispatch_from_selector", return_value=packet):
            self.assertEqual(agy_fleet_mcp.agy_turn_cockpit(focus="campaign:handoff-2"), packet)
            packet["commandHandoff"] = {"id": "x" * 2000, "status": "AWAITING_ACK"}
            result = agy_fleet_mcp.agy_turn_cockpit(focus="campaign:handoff-2")
        self.assertLess(agy_fleet_mcp._wire_bytes(result), agy_fleet_mcp.COCKPIT_MAX_BYTES)
        self.assertFalse(result["ok"])
        self.assertEqual(result["campaignId"], "handoff-2")

    def test_managed_alias_cannot_run_an_antigravity_intake_tick(self):
        root = "data/agent-handoff/devin-fleet"
        with patch.object(agy_fleet_mcp, "_run_script") as run:
            reply = agy_fleet_mcp.agy_fleet_launch(f"{root}/fixture.plan.json",
                manifest_path=f"{root}/alias/../fixture.fleet-progress.json")
        self.assertEqual(reply["reason"], "codex-handoff-plan-scope")
        run.assert_not_called()

    def test_managed_desktop_first_packet_is_bounded_and_later_pressure_yields(self):
        payload = {"workspacePaths": [str(ROOT)], "conversationId": "synthetic-desktop",
                   "lastUserInput": "Run synthetic independent tests", "invocationNum": 0,
                   "orchestratorMode": "support"}
        initial = agy_fleet_hook.managed_pre(ROOT, payload)
        note = initial["injectSteps"][0]["ephemeralMessage"]
        self.assertIn(".fleet-progress.json", note)
        self.assertIn("handoff_only=true", note)
        self.assertIn("max_sol_fallback=1", note)
        self.assertNotIn("60-120s", note)
        self.assertLessEqual(len(note.encode("utf-8")), 600)
        self.assertEqual(agy_fleet_hook.managed_pre(ROOT, dict(payload, invocationNum=1)), {})
        late = agy_fleet_hook.managed_pre(ROOT, dict(payload, invocationNum=3))
        self.assertIn("Codex", late["injectSteps"][0]["ephemeralMessage"])
        self.assertEqual(agy_fleet_hook.managed_pre(ROOT, dict(payload, invocationNum=4)), {})
        self.assertEqual(agy_fleet_hook.managed_pre(ROOT, dict(payload, lastUserInput="[no-auto] Run tests")), {})
        self.assertEqual(agy_fleet_hook.managed_pre(ROOT, dict(payload, lastUserInput="Run locally. Do not use Devin.")), {})
        env_request = agy_fleet_hook.managed_pre(ROOT, dict(payload, lastUserInput=
            "Add DEMO_FLAG as a Windows user environment variable"))
        self.assertIn("For a credential", env_request["injectSteps"][0]["ephemeralMessage"])

    def test_explicit_support_handoff_keeps_invocation_three_yield(self):
        payload = {"workspacePaths": [str(ROOT)], "conversationId": "synthetic-default-yield",
                   "lastUserInput": "Run synthetic independent tests", "invocationNum": 0,
                   "orchestratorMode": "support"}
        self.assertIn("For tasks needing execution",
                      agy_fleet_hook.managed_pre(ROOT, payload)["injectSteps"][0]["ephemeralMessage"])
        self.assertEqual(agy_fleet_hook.managed_pre(ROOT, dict(payload, invocationNum=2)), {})
        late = agy_fleet_hook.managed_pre(ROOT, dict(payload, invocationNum=3))
        self.assertIn("yield to Codex", late["injectSteps"][0]["ephemeralMessage"])
        self.assertEqual(agy_fleet_hook.managed_pre(ROOT, dict(payload, invocationNum=4)), {})

    def test_bounded_support_uses_local_tools_without_fleet_handoff(self):
        requests = (
            "Fix the local MCP tool connection in this workspace",
            "모든 MCP 연결 상태 확인",
            "로컬 서버 18180 상태를 확인하고 이 프로젝트의 런처를 복구해 주세요.",
            "Improve a small repo-local diagnostic tool and verify it",
        )
        for request in requests:
            with self.subTest(request=request):
                event = {"workspacePaths": [str(ROOT)], "conversationId": "synthetic-support",
                         "lastUserInput": request, "invocationNum": 0}
                note = agy_fleet_hook.managed_pre(ROOT, event)["injectSteps"][0]["ephemeralMessage"]
                self.assertIn("agy_turn_cockpit", note)
                self.assertIn("agy_batch_slice", note)
                self.assertIn("check_live=true", note)
                self.assertNotIn("agy_fleet_launch", note)
                self.assertEqual(agy_fleet_hook.managed_pre(ROOT, dict(event, invocationNum=3)), {})
                hold = agy_fleet_hook.managed_pre(ROOT, dict(event, invocationNum=4, scopeChanged=True))
                self.assertIn("Keep current ownership", hold["injectSteps"][0]["ephemeralMessage"])

    def test_support_terms_do_not_take_over_product_or_provider_denials(self):
        event = {"workspacePaths": [str(ROOT)], "conversationId": "synthetic-mixed", "invocationNum": 0,
                 "orchestratorMode": "support"}
        cases = (
            {"lastUserInput": "Fix the MCP link and refactor product source across services"},
            {"lastUserInput": "Check MCP and rewrite all Java services"},
            {"lastUserInput": "MCP 연결 확인 후 애플리케이션 서비스 전부 다시 구현"},
            {"lastUserInput": "MCP 연결을 확인한 다음 모든 스프링 서비스를 재작성해 주세요."},
            {"lastUserInput": "MCP 연결 상태 확인", "access": "read-only", "authority": " production "},
        )
        for fields in cases:
            with self.subTest(fields=fields):
                note = agy_fleet_hook.managed_pre(ROOT, dict(event, **fields))["injectSteps"][0]["ephemeralMessage"]
                self.assertIn("handoff_only=true", note)
        for code in (401, 403, 429):
            denied = dict(event, lastUserInput=f"MCP returned HTTP {code}; do not delegate.")
            note = agy_fleet_hook.managed_pre(ROOT, denied)["injectSteps"][0]["ephemeralMessage"]
            self.assertIn("Do not replay", note)
            self.assertNotIn("agy_fleet_launch", note)

    def test_low_advisory_opt_in_extends_to_invocation_five_once(self):
        payload = {"workspacePaths": [str(ROOT)], "conversationId": "synthetic-low-advisory",
                   "lastUserInput": "[low-risk advisory] Read-only bounded advisory: compare fixture plan options",
                   "invocationNum": 0}
        initial = agy_fleet_hook.managed_pre(ROOT, payload)
        note = initial["injectSteps"][0]["ephemeralMessage"]
        self.assertIn("invocation 5", note)
        self.assertIn("at most once", note)
        for invocation in (1, 2, 3, 4):
            self.assertEqual(agy_fleet_hook.managed_pre(ROOT, dict(payload, invocationNum=invocation)), {})
        late = agy_fleet_hook.managed_pre(ROOT, dict(payload, invocationNum=5))
        self.assertIn("yield to Codex", late["injectSteps"][0]["ephemeralMessage"])
        self.assertEqual(agy_fleet_hook.managed_pre(ROOT, dict(payload, invocationNum=6)), {})

    def test_explicit_advisory_budget_can_extend_within_eight(self):
        payload = {"workspacePaths": [str(ROOT)], "conversationId": "synthetic-advisory-budget",
                   "lastUserInput": "[advisory] advisory budget 7 read-only bounded fixture comparison",
                   "invocationNum": 0}
        self.assertIn("invocation 7", agy_fleet_hook.managed_pre(ROOT, payload)
                      ["injectSteps"][0]["ephemeralMessage"])
        self.assertEqual(agy_fleet_hook.managed_pre(ROOT, dict(payload, invocationNum=5)), {})
        late = agy_fleet_hook.managed_pre(ROOT, dict(payload, invocationNum=7))
        self.assertIn("yield to Codex", late["injectSteps"][0]["ephemeralMessage"])
        self.assertEqual(agy_fleet_hook.managed_pre(ROOT, dict(payload, invocationNum=8)), {})

    def test_low_marker_with_high_risk_action_keeps_default_yield(self):
        payload = {"workspacePaths": [str(ROOT)], "conversationId": "synthetic-high-risk-default",
                   "lastUserInput": "[low-risk advisory] implement a patch for the fixture",
                   "invocationNum": 0}
        self.assertEqual(agy_fleet_hook.managed_pre(ROOT, dict(payload, invocationNum=2)), {})
        late = agy_fleet_hook.managed_pre(ROOT, dict(payload, invocationNum=3))
        self.assertIn("yield to Codex", late["injectSteps"][0]["ephemeralMessage"])
        self.assertEqual(agy_fleet_hook.managed_pre(ROOT, dict(payload, invocationNum=5)), {})

    def test_metadata_low_advisory_budget_extends_to_six(self):
        payload = {"workspacePaths": [str(ROOT)], "conversationId": "synthetic-metadata-advisory",
                   "lastUserInput": "Compare read-only fixture options", "invocationNum": 0,
                   "riskTier": "LOW", "access": "read-only", "advisoryBudget": 6}
        self.assertIn("invocation 6", agy_fleet_hook.managed_pre(ROOT, payload)
                      ["injectSteps"][0]["ephemeralMessage"])
        self.assertEqual(agy_fleet_hook.managed_pre(ROOT, dict(payload, invocationNum=5)), {})
        late = agy_fleet_hook.managed_pre(ROOT, dict(payload, invocationNum=6))
        self.assertIn("yield to Codex", late["injectSteps"][0]["ephemeralMessage"])

    def test_prompt_budget_hard_cap_overrides_low_advisory_extension(self):
        prefix = "[low-risk advisory] Read-only bounded advisory: "
        text = prefix + "x" * (agy_fleet_hook.PROMPT_BUDGET_BYTES - len(prefix.encode("utf-8")))
        payload = {"workspacePaths": [str(ROOT)], "conversationId": "synthetic-advisory-cap",
                   "lastUserInput": text, "invocationNum": 0}
        for invocation in (0, 1, 3, 5):
            response = agy_fleet_hook.managed_pre(ROOT, dict(payload, invocationNum=invocation))
            self.assertIn("yield to Codex", response["injectSteps"][0]["ephemeralMessage"])

    def test_low_advisory_hook_sequence_has_exactly_one_dispatch_instruction(self):
        payload = {"workspacePaths": [str(ROOT)], "conversationId": "synthetic-advisory-exactly-once",
                   "lastUserInput": "[low-risk advisory] Read-only bounded advisory: compare fixture plan options",
                   "invocationNum": 0}
        notes = []
        for invocation in range(6):
            response = agy_fleet_hook.managed_pre(ROOT, dict(payload, invocationNum=invocation))
            if response:
                notes.append(response["injectSteps"][0]["ephemeralMessage"])
        self.assertEqual(sum("Use agy_fleet_launch at most once" in note for note in notes), 1)
        self.assertEqual(sum("yield to Codex" in note for note in notes), 1)

    def test_progress_mutations_transfer_to_codex_without_duplicate_registration(self):
        progress = agy_fleet_mcp.progress
        fleet = SimpleNamespace(MAX_WORKERS=20, DEFAULT_STORE="synthetic-store")
        with tempfile.TemporaryDirectory() as td:
            manifest = Path(td) / "test.fleet-progress.json"
            plan = Path(td) / "plan.json"
            plan.write_text("{}", encoding="utf-8")
            args = SimpleNamespace(plan=str(plan), slots=2, store=None, instruction_ref=None,
                                   sol_review=None, agy_intake=True, handoff_only=False)
            spec = {"worker": "w1", "access": "read-only", "allowed_paths": []}
            specs = ("a" * 64, [("w1", spec)], {"w1": {}}, {})
            run_id = "20261128-000000-synthetic-run-abcdef"

            def submit(_path, state, jobs, *_, **_kwargs):
                if jobs["w1"]["run_id"] is None:
                    jobs["w1"].update(stage="ACTIVE", run_id=run_id)
                return False

            with patch.object(progress, "load_plan", return_value=specs), \
                    patch.object(progress, "recover_registrations", return_value=False), \
                    patch.object(progress, "collect") as collect, \
                    patch.object(progress, "submit", side_effect=submit) as queue:
                first = progress.tick(manifest, args, fleet)
                self.assertEqual(first["executionOwner"], "agy")
                self.assertEqual(first["jobs"]["w1"]["run_id"], run_id)
                original = manifest.read_bytes()
                second = progress.tick(manifest, args, fleet)
                self.assertEqual(
                    {k: v for k, v in second.items() if k != "tickTimingMs"},
                    {k: v for k, v in first.items() if k != "tickTimingMs"},
                )
                self.assertEqual(manifest.read_bytes(), original)
                self.assertEqual(queue.call_count, 2)
                self.assertEqual(collect.call_count, 2)
                args.handoff_only = True
                handed = progress.tick(manifest, args, fleet)
                self.assertEqual(handed["executionOwner"], "codex")
                args.handoff_only = False
                self.assertEqual(progress.tick(manifest, args, fleet)["executionOwner"], "codex")
                args.agy_intake = False
                self.assertEqual(progress.tick(manifest, args, fleet)["jobs"]["w1"]["run_id"], run_id)

    def test_commander_receipt_tracks_supervisor_and_acceptance_without_raw_evidence(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            manifest = root / "data/agent-handoff/devin-fleet/fixture.fleet-progress.json"
            manifest.parent.mkdir(parents=True)
            manifest.write_text("{}", encoding="utf-8")
            selector = f"commander:{manifest.relative_to(root).as_posix()}"
            state = {"schema": agy_fleet_mcp.progress.SCHEMA, "executionOwner": "codex"}
            report = {"ok": True, "status": "CONTINUE", "executionOwner": "codex", "slots": 20,
                      "detailedCounts": {"total": 20, "registered": 20, "accepted": 17},
                      "jobs": {f"fixture-{i}": {"stage": "ACTIVE", "started": i < 18,
                                               "resultSha256": "hidden-evidence"} for i in range(20)},
                      "supervisor": {"manifest": str(manifest), "status": "RUNNING", "pidAlive": True,
                                     "ageSec": 4, "stale": False, "debug": "hidden-log" * 300}}
            with patch.object(agy_fleet_mcp, "ROOT", root), \
                    patch.object(agy_fleet_mcp, "_sniff_manifest_kind", return_value=("progress", state)), \
                    patch.object(agy_fleet_mcp.progress, "report", return_value=report), \
                    patch.object(agy_fleet_mcp, "_run_script") as run:
                original = agy_fleet_mcp.agy_fleet_pulse(str(manifest))
                lean = agy_fleet_mcp.agy_fleet_pulse(selector)
                self.assertEqual(lean["nextAction"], "WAIT_FOR_DECISION")
                self.assertEqual(lean["counts"]["registered"], 20)
                self.assertEqual(lean["counts"]["started"], 18)
                self.assertEqual(lean["counts"]["accepted"], 17)
                self.assertLess(agy_fleet_mcp._wire_bytes(lean), agy_fleet_mcp._wire_bytes(original))
                self.assertLessEqual(agy_fleet_mcp._wire_bytes(lean), 2400)
                self.assertNotIn("hidden-", json.dumps(lean))
                report["supervisor"]["stale"] = True
                self.assertEqual(agy_fleet_mcp.agy_fleet_pulse(selector)["nextAction"], "RECONCILE_SUPERVISOR")
                report["status"] = "READY_FOR_REVIEW"
                self.assertEqual(agy_fleet_mcp.agy_fleet_pulse(selector)["nextAction"], "SOL_ACCEPTANCE_REQUIRED")
                state["finalization"] = {"status": "FINALIZED", "ok": True}
                report["solReview"] = {"stage": "PASS"}
                self.assertEqual(agy_fleet_mcp.agy_fleet_pulse(selector)["nextAction"], "REVIEW_FINAL_ACCEPTANCE")
                self.assertFalse(agy_fleet_mcp.agy_fleet_pulse(f"commander:{root / 'outside.json'}")["ok"])
                run.assert_not_called()

    def test_commander_cursor_uses_shared_decision_and_is_read_only(self):
        import devin_fleet_supervisor_helper as supervisor

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            manifest = root / "data/agent-handoff/devin-fleet/fixture.fleet-progress.json"
            manifest.parent.mkdir(parents=True)
            selector = f"commander:{manifest.relative_to(root).as_posix()}"
            state = {"schema": agy_fleet_mcp.progress.SCHEMA, "executionOwner": "codex",
                     "jobs": {"fixture": {"stage": "ACTIVE", "state": "PENDING", "run_id": "example"}}}
            manifest.write_text(json.dumps(state), encoding="utf-8")
            heartbeat = {"manifest": str(manifest), "status": "RUNNING", "pidAlive": True,
                         "stale": False, "ageSec": 5, "intervalSec": 80}
            with patch.object(agy_fleet_mcp, "ROOT", root), \
                    patch.object(supervisor, "read_supervisor_state", return_value=heartbeat), \
                    patch.object(agy_fleet_mcp, "_run_script") as run:
                first = agy_fleet_mcp.agy_fleet_pulse(selector, decision_since="")
                self.assertEqual(first["pollAfterSec"], 80)
                self.assertEqual(first["counts"]["running"], 0)
                self.assertEqual(first["counts"]["pending"], 1)
                second = agy_fleet_mcp.agy_fleet_pulse(selector, decision_since=first["cursor"])
                self.assertEqual(second, {"ok": True, "changed": False, "cursor": first["cursor"]})
                heartbeat["stale"] = True
                changed = agy_fleet_mcp.agy_fleet_pulse(selector, decision_since=first["cursor"])
                self.assertEqual(changed["nextAction"], "RECONCILE_SUPERVISOR")
                run.assert_not_called()

    def test_managed_worktree_override_is_rejected_before_dispatch(self):
        with patch.object(agy_fleet_mcp, "_run_script") as run, \
                patch.object(agy_fleet_mcp.progress, "start_handoff") as start:
            result = agy_fleet_mcp.agy_fleet_launch("fixture.plan.json", manifest_path="fixture.fleet-progress.json",
                                                    worktree_root="outside-worktree")
        self.assertEqual(result, {"ok": False, "reason": "progress-worktree-must-be-in-plan"})
        run.assert_not_called()
        start.assert_not_called()

    def test_first_supervisor_heartbeat_binds_manifest_before_advancing(self):
        progress = agy_fleet_mcp.progress
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            manifest = root / "data/agent-handoff/devin-fleet/fixture.fleet-progress.json"
            plan = manifest.with_name("fixture.plan.json")
            receipt = manifest.with_name(manifest.name + ".supervisor") / "state.json"
            args = SimpleNamespace(plan=str(plan), agy_intake=False, handoff_only=False, store=None, slots=None,
                                   instruction_ref=None, sol_review=None, handoff_ref=None, watch_sec=0, interval=2)

            def advance(_args, _fleet):
                first = json.loads(receipt.read_bytes())
                self.assertEqual(first["status"], "RUNNING")
                self.assertEqual(first["manifest"], str(manifest))
                return 0, {"status": "HOLD"}

            with patch.object(progress, "handoff_plan", return_value=plan), \
                    patch.object(progress, "advance", side_effect=advance):
                self.assertEqual(progress.take_handoff(manifest, args, SimpleNamespace(REPO_ROOT=root))[0], 0)

    def test_managed_plan_keeps_model_routing_without_probing_unused_tools(self):
        import devin_fleet_orchestrate as fleet
        import devin_orch_router as router

        worker = {"worker": "fixture", "title": "fixture", "goal": "Run one scoped synthetic check.",
                  "access": "read-only", "priority": 0, "acceptance": ["fixture -> PASS"]}
        with patch.object(router, "resolve_tool_route", return_value={"primary": "fixture"}) as resolve:
            specs, issues, conflicts = fleet.validate_plan([worker], auto_route=True)
            self.assertEqual((issues, conflicts), ([], []))
            self.assertEqual(specs[0]["model"], fleet.managed_model_id())
            self.assertEqual((specs[0]["priority"], specs[0]["difficulty"]), (0, "low"))
            resolve.assert_not_called()
            self.assertEqual(router.route_task(worker)["toolRoute"], {"primary": "fixture"})
            resolve.assert_called_once()

    def test_mcp_exposes_low_token_tools(self):
        tools = asyncio.run(agy_fleet_mcp.mcp.list_tools())
        names = {t.name for t in tools}
        expected = {
            "agy_turn_cockpit",
            "agy_batch_slice",
            "agy_fleet_validate",
            "agy_fleet_launch",
            "agy_fleet_pulse",
            "agy_fleet_rebalance",
            "agy_fleet_evidence",
            "agy_fleet_evidence_batch",
            "agy_fleet_sol_packet",
            "agy_fleet_finalize",
        }
        self.assertEqual(names, expected)

    def test_agy_batch_slice_requires_inputs_and_caps_bytes(self):
        err = agy_fleet_mcp.agy_batch_slice()
        self.assertFalse(err["ok"])
        with patch.object(agy_fleet_mcp, "_run_script", return_value={"ok": True, "text": "slice_ok"}) as mock_run:
            res = agy_fleet_mcp.agy_batch_slice(slices=["scripts/agy_fleet_mcp.py:1:20"], max_bytes=99999)
        self.assertTrue(res["ok"])
        args = mock_run.call_args.args[1]
        self.assertIn("12000", args)
        self.assertIn("--slice", args)

    def test_agy_batch_slice_malformed_list_is_a_structured_error(self):
        result = agy_fleet_mcp.agy_batch_slice(slices='["bad"')
        self.assertEqual(result, {"ok": False, "error": "invalid_batch_inputs"})

    def test_agy_batch_slice_nullable_inputs_are_annotated_optional(self):
        hints = typing.get_type_hints(agy_fleet_mcp.agy_batch_slice)
        for name in ("slices", "exists", "hashes"):
            self.assertEqual(hints[name], typing.Optional[typing.Union[list[str], str]])

    def test_codex_owned_sol_fallback_override_mismatch_is_rejected_without_advance_or_supervisor(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            fleet_dir = root / "data/agent-handoff/devin-fleet"
            fleet_dir.mkdir(parents=True)
            plan = fleet_dir / "fixture.plan.json"
            manifest = fleet_dir / "fixture.fleet-progress.json"
            plan.write_text(json.dumps({"tasks": []}), encoding="utf-8")
            manifest.write_text(json.dumps({
                "schema": agy_fleet_mcp.progress.SCHEMA,
                "plan": str(plan),
                "planSha256": hashlib.sha256(plan.read_bytes()).hexdigest(),
                "executionOwner": "codex",
                "slots": 20,
                "solFallbackPolicy": {"enabled": True, "maxConcurrent": 2,
                                       "reserveVerifierSlots": 1, "dynamicPool": True,
                                       "enableBundling": False},
                "jobs": {},
            }), encoding="utf-8")
            with patch.object(agy_fleet_mcp, "ROOT", root), \
                    patch.object(agy_fleet_mcp, "_run_script") as run, \
                    patch.object(agy_fleet_mcp.progress, "report") as report, \
                    patch.object(agy_fleet_mcp.progress, "start_handoff") as start:
                reply = agy_fleet_mcp.agy_fleet_launch(
                    str(plan), manifest_path=str(manifest), auto_sol_fallback=True, max_sol_fallback=3)
        self.assertEqual(reply, {"ok": False, "reason": "manifest-plan-or-settings-changed"})
        run.assert_not_called()
        report.assert_not_called()
        start.assert_not_called()

    def test_codex_owned_sol_fallback_override_is_normalized_before_comparison(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            fleet_dir = root / "data/agent-handoff/devin-fleet"
            fleet_dir.mkdir(parents=True)
            plan = fleet_dir / "fixture.plan.json"
            manifest = fleet_dir / "fixture.fleet-progress.json"
            plan.write_text(json.dumps({"tasks": []}), encoding="utf-8")
            manifest.write_text(json.dumps({
                "schema": agy_fleet_mcp.progress.SCHEMA,
                "plan": str(plan),
                "planSha256": hashlib.sha256(plan.read_bytes()).hexdigest(),
                "executionOwner": "codex",
                "slots": 20,
                "solFallbackPolicy": {"enabled": True, "maxConcurrent": 4,
                                       "reserveVerifierSlots": 1, "dynamicPool": True,
                                       "enableBundling": False},
                "jobs": {},
            }), encoding="utf-8")
            with patch.object(agy_fleet_mcp, "ROOT", root), \
                    patch.object(agy_fleet_mcp, "_run_script") as run, \
                    patch.object(agy_fleet_mcp.progress, "report", return_value={"ok": True, "status": "HOLD"}) as report, \
                    patch.object(agy_fleet_mcp.progress, "start_handoff") as start:
                reply = agy_fleet_mcp.agy_fleet_launch(
                    str(plan), manifest_path=str(manifest), auto_sol_fallback=True, max_sol_fallback=99)
        self.assertEqual(reply, {"ok": True, "status": "HOLD"})
        report.assert_called_once()
        run.assert_not_called()
        start.assert_not_called()

    def test_evidence_batch_exact_lookup_and_unicode_budget(self):
        ids = ["20261126-153000-fake-run-id-aaaaaa", "20261126-153000-fake-run-id-bbbbbb"]
        with patch.object(agy_fleet_mcp, "ds") as ds, patch.object(agy_fleet_mcp, "_fleet_evidence") as collect:
            ds.batch_status.return_value = {"runs": [{"run_id": ids[0], "state": "DONE", "accepted": True}]}
            collect.side_effect = [
                {"ok": True, "resultAvailable": True, "summary": "한" * 450},
                {"ok": True, "resultAvailable": False},
            ] * 2
            result = agy_fleet_mcp.agy_fleet_evidence_batch(ids, 800)
            ds.batch_status.assert_called_once_with(ids)
            self.assertEqual([p["runId"] for p in result["packets"]], ids)
            self.assertFalse(result["ok"])
            self.assertTrue(result["packets"][0]["evidenceAvailable"])
            self.assertFalse(result["packets"][1]["evidenceAvailable"])
            self.assertLessEqual(len(json.dumps(result, ensure_ascii=False, indent=2).encode("utf-8")), 800)
            replay = agy_fleet_mcp.agy_fleet_sol_packet(ids, 12000)
            self.assertEqual(result["resumeHash"], replay["resumeHash"])

    def test_exact_lookup_rejects_ambiguous_rows_in_any_provider_order(self):
        ambiguous, observed, missing = [
            f"20261219-000001-offline-{index:06x}" for index in range(3)
        ]
        ids = [ambiguous, observed, missing]
        done = {"run_id": ambiguous, "state": "DONE", "accepted": True}
        pending = {"run_id": ambiguous, "state": "PENDING"}
        good = {"run_id": observed, "state": "DONE", "accepted": "false"}
        with patch.object(agy_fleet_mcp, "ds") as ds:
            replies = []
            for duplicate in ([done, pending], [pending, done], [done, done]):
                ds.batch_status.return_value = {"runs": [None, good, *duplicate, {}]}
                batch = agy_fleet_mcp.agy_fleet_evidence_batch(ids, 800)
                replies.append(batch["resumeHash"])
                self.assertEqual([row["runId"] for row in batch["packets"]], ids)
                self.assertEqual(batch["omitted"], 0)
                self.assertFalse(batch["ok"])
                self.assertEqual(batch["missing"], 2)
                for index in (0, 2):
                    row = batch["packets"][index]
                    self.assertEqual(row["state"], "UNKNOWN")
                    self.assertIs(row["accepted"], False)
                    self.assertIs(row["evidenceAvailable"], False)
                self.assertEqual(batch["packets"][1]["state"], "DONE")
                self.assertIs(batch["packets"][1]["accepted"], False)
                self.assertEqual(agy_fleet_mcp.agy_fleet_sol_packet(ids)["resumeHash"], replies[-1])
                reversed_batch = agy_fleet_mcp.agy_fleet_evidence_batch(list(reversed(ids)), 800)
                self.assertEqual(reversed_batch["resumeHash"], replies[-1])
                self.assertEqual([packet["runId"] for packet in reversed_batch["packets"]], list(reversed(ids)))
                single = agy_fleet_mcp.agy_fleet_evidence(ambiguous)
                self.assertFalse(single["ok"])
                self.assertEqual(single["state"], "UNKNOWN")
                self.assertIs(single["accepted"], False)
                self.assertIs(single["evidenceAvailable"], False)
        self.assertEqual(len(set(replies)), 1)

    def test_invalid_state_cannot_accept_or_expose_a_result(self):
        invalid, normal = [f"20261219-000002-offline-{index:06x}" for index in range(2)]
        review = {"independentSession": True, "ok": True, "verdict": "PASS"}
        with tempfile.TemporaryDirectory() as directory, patch.object(agy_fleet_mcp, "ds") as ds, \
                patch.object(agy_fleet_mcp.rebalancer, "_locate_via_devin_sub_ledger", return_value=None), \
                patch.object(agy_fleet_mcp, "_fleet_native_trace", return_value=None):
            (Path(directory) / "result.json").write_text('{"status":"DONE"}', encoding="utf-8")
            base = {"accepted": True, "result_dir": directory, "sol2Verification": review}
            good = {**base, "run_id": normal, "state": "DONE"}
            for state, terminal, expected in (("BOGUS_STATE", True, "UNKNOWN"), (["DONE"], True, "UNKNOWN"),
                                               ("RUNNING", False, "RUNNING"),
                                               ("NEEDS_CONFIRM", True, "NEEDS_CONFIRM"),
                                               ("DONE", False, "DONE")):
                with self.subTest(state=state, terminal=terminal):
                    other = {**base, "run_id": invalid, "state": state, "terminal": terminal}
                    ds.batch_status.return_value = {"runs": [other, good]}
                    batch = agy_fleet_mcp.agy_fleet_evidence_batch([invalid, normal])
                    ds.batch_status.return_value = {"runs": [good, other]}
                    self.assertEqual(batch, agy_fleet_mcp.agy_fleet_sol_packet([invalid, normal]))
                    first, neighbor = batch["packets"]
                    single = agy_fleet_mcp.agy_fleet_evidence(invalid)
                    self.assertEqual(batch["missing"], int(expected == "UNKNOWN"))
                    for row in (first, single):
                        self.assertEqual(row["state"], expected)
                        self.assertIs(row["accepted"], False)
                        self.assertIs(row["independentlyVerified"], False)
                        self.assertIs(row["evidenceAvailable"], expected != "UNKNOWN")
                    self.assertIs(neighbor["accepted"], True)
                    self.assertIs(neighbor["independentlyVerified"], True)
                    self.assertIs(neighbor["evidenceAvailable"], True)

    def test_evidence_batch_omits_only_the_requested_suffix_at_the_wire_limit(self):
        ids = [f"20261203-000000-omitted-fixture-{index:06x}" for index in range(20)]
        rows = [{"run_id": run_id, "state": "DONE", "accepted": True} for run_id in reversed(ids)]
        evidence = {"ok": True, "resultAvailable": True, "summary": "verified", "verification": {}}
        with patch.object(agy_fleet_mcp, "ds") as ds, \
                patch.object(agy_fleet_mcp, "_fleet_evidence", return_value=evidence):
            ds.batch_status.return_value = {"runs": rows}
            capped = agy_fleet_mcp.agy_fleet_evidence_batch(ids, 800)
            full = agy_fleet_mcp.agy_fleet_sol_packet(ids, 12000)

        prefix = [entry["runId"] for entry in capped["packets"]]
        self.assertGreater(len(prefix), 0)
        self.assertGreater(capped["omitted"], 0)
        self.assertEqual(prefix, ids[:len(prefix)])
        self.assertEqual(capped["omitted"], len(ids) - len(prefix))
        self.assertLessEqual(len(json.dumps(capped, ensure_ascii=False, indent=2).encode("utf-8")), 800)
        self.assertEqual([entry["runId"] for entry in full["packets"]], ids)
        self.assertEqual(full["omitted"], 0)
        self.assertEqual(capped["resumeHash"], full["resumeHash"])

    def test_sol_batch_loads_each_result_once_without_discarded_diagnostics(self):
        ids = ["20261203-000000-batch-fixture-aaaaaa", "20261203-000000-batch-fixture-bbbbbb"]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "fixture.py"
            payload = b"# measured result\n"
            source.write_bytes(payload)
            rows = []
            for run_id, state in zip(ids, ("DONE", "PENDING")):
                run_dir = root / run_id
                run_dir.mkdir()
                (run_dir / "result.json").write_text(json.dumps({
                    "status": "DONE", "summary": "fixture accepted", "accepted": True,
                    "changedFiles": [source.name], "sha256": hashlib.sha256(payload).hexdigest(),
                }), encoding="utf-8")
                rows.append({"run_id": run_id, "state": state, "accepted": state == "DONE",
                             "result_dir": str(run_dir)})
            with patch.object(agy_fleet_mcp, "ROOT", root), patch.object(agy_fleet_mcp, "ds") as ds, \
                    patch.object(agy_fleet_mcp.pkt, "load_result", wraps=agy_fleet_mcp.pkt.load_result) as load, \
                    patch.object(agy_fleet_mcp.pkt, "atif_summary") as atif, \
                    patch.object(agy_fleet_mcp.rebalancer, "_locate_via_devin_sub_ledger") as ledger, \
                    patch.object(agy_fleet_mcp, "_fleet_native_trace") as trace, \
                    patch.object(agy_fleet_mcp, "_retain_experience") as experience:
                ds.batch_status.return_value = {"runs": rows}
                result = agy_fleet_mcp.agy_fleet_sol_packet(ids)
            ds.batch_status.assert_called_once_with(ids)
            self.assertEqual(load.call_count, 2)
            for probe in (atif, ledger, trace, experience):
                probe.assert_not_called()
            self.assertEqual([packet["runId"] for packet in result["packets"]], ids)
            self.assertEqual([packet["state"] for packet in result["packets"]], ["DONE", "PENDING"])
            for packet in result["packets"]:
                self.assertTrue(packet["evidenceAvailable"])
                self.assertEqual(packet["verification"]["verificationStatus"], "verified")
                self.assertEqual(packet["summary"], "fixture accepted")

    def test_agy_fleet_pulse_reuses_the_rebalancer_snapshot(self):
        with tempfile.TemporaryDirectory() as td:
            m_path = Path(td) / "fleet.json"
            m_path.write_text(json.dumps({
                "fleetId": "f1",
                "workers": [
                    {"worker": "w1", "run_id": "r1", "state": "DONE", "accepted": True},
                    {"worker": "w2", "run_id": "r2", "state": "DONE", "accepted": False},
                ],
            }), encoding="utf-8")
            with patch.object(agy_fleet_mcp, "_run_script") as extra_process:
                with patch.object(
                    agy_fleet_mcp.rebalancer,
                    "inspect_fleet",
                    return_value={
                        "ok": True,
                        "fleetId": "f1",
                        "counts": {"requested": 2, "accepted": 1},
                        "allTerminal": True,
                        "actionCounts": {"KEEP_ACCEPTED": 1, "VERIFY_UNCONFIRMED_DONE": 1},
                        "items": [
                            {"worker": "w1", "action": "KEEP_ACCEPTED"},
                            {"worker": "w2", "action": "VERIFY_UNCONFIRMED_DONE", "reason": "done_missing_verifier_receipt"},
                        ],
                    },
                ):
                    res = agy_fleet_mcp.agy_fleet_pulse(str(m_path), compact=True)
            extra_process.assert_not_called()
        self.assertTrue(res["ok"])
        self.assertEqual(res["counts"]["accepted"], 1)
        self.assertTrue(res["allTerminal"])
        self.assertEqual(len(res["attentionItems"]), 1)
        self.assertEqual(res["attentionItems"][0]["worker"], "w2")

    def test_agy_fleet_pulse_surfaces_an_unavailable_snapshot(self):
        with patch.object(agy_fleet_mcp.rebalancer, "inspect_fleet", return_value={
            "ok": False, "reason": "status_unavailable", "allTerminal": False,
            "actionCounts": {"HOLD_STATUS_UNOBSERVED": 1},
        }):
            res = agy_fleet_mcp.agy_fleet_pulse("scripts/test_agy_fleet_mcp.py")
        self.assertFalse(res["ok"])
        self.assertEqual(res["reason"], "status_unavailable")
        self.assertEqual(res["actionCounts"], {"HOLD_STATUS_UNOBSERVED": 1})

    def test_pending_pulse_keeps_counts_and_drops_routine_worker_rows(self):
        rows = [{"worker": f"w{i:02d}", "state": "PENDING", "action": "WAIT_IN_FLIGHT",
                 "reason": "free_capacity_wait", "run_id": f"20261128-000000-fixture-{i:06x}"}
                for i in range(20)]
        snapshot = {"ok": True, "fleetId": "fixture", "allTerminal": False,
                    "counts": {"requested": 20}, "actionCounts": {"WAIT_IN_FLIGHT": 20}, "items": rows}
        with patch.object(agy_fleet_mcp.rebalancer, "inspect_fleet", return_value=snapshot):
            compact = agy_fleet_mcp.agy_fleet_pulse(__file__)
            full = agy_fleet_mcp.agy_fleet_pulse(__file__, compact=False)
        self.assertEqual(compact["attentionItems"], [])
        self.assertEqual(compact["actionCounts"], full["actionCounts"])
        size = lambda result: len(json.dumps(result, ensure_ascii=False).encode("utf-8"))
        self.assertLess(size(compact), size(full) / 5)

    def test_session_start_hook_outputs_valid_json_under_limit(self):
        proc = subprocess.run(
            [sys.executable, "-B", str(SCRIPTS_DIR / "agy_fleet_hook.py")],
            input='{"hookEventName":"SessionStart"}',
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        msg = data["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertLessEqual(len(msg), 600)
        self.assertIn("[AGY-FLEET]", msg)

    def test_session_banner_omits_foreign_fleet(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fleet_dir = root / "data/agent-handoff/devin-fleet"
            fleet_dir.mkdir(parents=True)
            (fleet_dir / "foreign.json").write_text(
                json.dumps({"fleetId": "foreign-fleet", "workers": [{"state": "DONE"}]}),
                encoding="utf-8",
            )
            banner = agy_fleet_hook.build_session_banner(root)
            self.assertIn("[AGY-FLEET]", banner)
            self.assertNotIn("latest_fleet", banner)
            self.assertNotIn("foreign-fleet", banner)

    def test_stdio_mcp_handshake_lists_tools_and_calls_cockpit(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        async def _probe():
            params = StdioServerParameters(
                command=sys.executable,
                args=["-B", str(SCRIPTS_DIR / "agy_fleet_mcp.py")],
                cwd=str(ROOT),
            )
            async with stdio_client(params) as (read, write):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    listed = await session.list_tools()
                    res = await session.call_tool("agy_turn_cockpit", {"focus": "mcp smoke"})
                    return [t.name for t in listed.tools], res

        names, call_res = asyncio.run(_probe())
        self.assertEqual(len(names), 10)
        self.assertIn("agy_fleet_rebalance", names)
        self.assertIn("agy_fleet_sol_packet", names)
        self.assertFalse(call_res.isError)
        payload = json.loads(call_res.content[0].text)
        self.assertTrue(payload["ok"])
        self.assertIn("coordinator", payload)

    def test_stdio_mcp_handoff_and_codex_resume_share_exact_ids(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            plan, manifest, bridge = root / "plan.json", root / "test.fleet-progress.json", root / "bridge.py"
            plan.write_text(json.dumps({"tasks": [
                {"worker": worker, "title": worker, "priority": priority,
                 "goal": f"Perform the isolated {worker} check.", "access": "read-only",
                 "acceptance": ["fixture -> PASS"]}
                for worker, priority in (("later", 8), ("fixture", 0))
            ]}), encoding="utf-8")
            run_id = "20261128-000000-fixture-abcdef"
            bridge.write_text("import json, sys\nfrom pathlib import Path\n"
                              "with Path(__file__).with_suffix('.calls').open('a') as log:\n"
                              "    log.write(sys.argv[1] + '\\n')\n"
                              f"print(json.dumps({{'ok': True, 'state': 'PENDING', 'run_id': {run_id!r}}}))\n",
                              encoding="utf-8")
            params = StdioServerParameters(command=sys.executable,
                args=["-B", str(SCRIPTS_DIR / "agy_fleet_mcp.py")], cwd=str(ROOT),
                env={"DEVIN_SUB_PY": str(bridge)})
            arguments = {"plan_path": str(plan), "manifest_path": str(manifest), "max_workers": 1}

            async def handoff():
                async with stdio_client(params) as (read, write):
                    async with ClientSession(read, write) as session:
                        await session.initialize()
                        await session.call_tool("agy_fleet_launch", {**arguments, "handoff_only": True})
                        original = manifest.read_bytes()
                        await session.call_tool("agy_fleet_launch", arguments)
                        await session.call_tool("agy_fleet_finalize", {"manifest_path": str(manifest),
                            "continuation_plan": str(plan)})
                        pulse = await session.call_tool("agy_fleet_pulse", {"manifest_path": str(manifest)})
                        self.assertEqual(manifest.read_bytes(), original)
                        self.assertFalse(bridge.with_suffix(".calls").exists())
                        return json.loads(pulse.content[0].text)

            digest = asyncio.run(handoff())
            self.assertEqual((digest["executionOwner"], digest["registered"]), ("codex", 0))
            argv = [sys.executable, "-B", str(SCRIPTS_DIR / "devin_fleet_orchestrate.py"), "advance",
                    "--plan", str(plan), "--manifest", str(manifest)]
            result = subprocess.check_output(argv, cwd=ROOT, timeout=20,
                                             env={**os.environ, "DEVIN_SUB_PY": str(bridge)})
            jobs = json.loads(result)["jobs"]
            self.assertEqual(jobs["fixture"]["run_id"], run_id)
            self.assertEqual(jobs["later"]["stage"], "READY")
            self.assertEqual(bridge.with_suffix(".calls").read_text().splitlines(), ["delegate"])

    def test_managed_stdio_handoff_completes_without_the_mcp_session(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        parent = ROOT / "data/agent-handoff/devin-fleet"
        parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=parent) as directory:
            folder = Path(directory)
            plan, manifest = folder / "fixture.plan.json", folder / "fixture.fleet-progress.json"
            bridge, calls = folder / "bridge.py", folder / "calls.txt"
            rid = "20261128-000000-fixture-abcdef"
            plan.write_text(json.dumps({"tasks": [{
                "worker": "fixture", "title": "fixture", "goal": "Examine one scoped synthetic result.",
                "access": "read-only", "acceptance": ["fixture -> PASS"], "existing_run_id": rid
            }]}), encoding="utf-8")
            row = {"run_id": rid, "state": "DONE", "started": True, "terminal": True,
                   "accepted": True, "returned": True, "ok": True, "result_json": {
                       "status": "DONE", "acceptance": [{"check": "fixture -> PASS",
                                                        "result": "PASS", "evidence": "fixture:1"}]}}
            bridge.write_text("import json, sys\nfrom pathlib import Path\n"
                              f"with Path({str(calls)!r}).open('a') as log:\n"
                              "    log.write(sys.argv[1] + '\\n')\n"
                              f"assert sys.argv[1] in ('status','result') and sys.argv[-1] == {rid!r}\n"
                              f"print(json.dumps({{'ok': True, "
                              f"('runs' if sys.argv[1]=='status' else 'results'): [{row!r}]}}))\n",
                              encoding="utf-8")
            server = SCRIPTS_DIR / "agy_fleet_mcp.py"
            if os.name == "nt":
                # WMI starts a fresh process environment, so supply the fake bridge in the test server only.
                server = folder / "fixture_server.py"
                server.write_text("import subprocess, sys\n"
                    f"sys.path.insert(0, {str(SCRIPTS_DIR)!r})\n"
                    "import agy_fanout, agy_fleet_mcp\noriginal = agy_fanout.spawn_outside_job\n"
                    "def launch(command, cwd):\n"
                    f"    bridge = {str(bridge)!r}\n"
                    "    import ctypes\n"
                    "    size = ctypes.c_int()\n"
                    "    split = ctypes.windll.shell32.CommandLineToArgvW\n"
                    "    split.restype = ctypes.POINTER(ctypes.c_wchar_p)\n"
                    "    result = split(command, ctypes.byref(size))\n"
                    "    args = list(result[:size.value])\n"
                    "    ctypes.windll.kernel32.LocalFree(ctypes.cast(result, ctypes.c_void_p))\n"
                    "    script = 'import os, runpy, sys; os.environ[\"DEVIN_SUB_PY\"] = ' + repr(bridge)"
                    " + '; sys.argv = sys.argv[1:]; runpy.run_path(sys.argv[0], run_name=\"__main__\")'\n"
                    "    return original(subprocess.list2cmdline(args[:2] + ['-c', script] + args[2:]), cwd)\n"
                    "agy_fanout.spawn_outside_job = launch\nagy_fleet_mcp.mcp.run()\n", encoding="utf-8")
            params = StdioServerParameters(command=sys.executable,
                args=["-B", str(server)], cwd=str(ROOT),
                env={"DEVIN_SUB_PY": str(bridge)})

            async def run():
                async with stdio_client(params) as (read, write):
                    async with ClientSession(read, write) as session:
                        await session.initialize()
                        reply = await session.call_tool("agy_fleet_launch", {
                            "plan_path": str(plan), "manifest_path": str(manifest), "handoff_only": True})
                        self.assertEqual(json.loads(reply.content[0].text)["handoff"], "supervisor-requested")
                receipt = folder / (manifest.name + ".supervisor") / "state.json"
                for _ in range(80):
                    if receipt.is_file():
                        result = json.loads(receipt.read_bytes())
                        if result.get("status") != "RUNNING":
                            return result
                    await asyncio.sleep(0.25)
                self.fail("Detached supervisor did not publish a terminal receipt")

            self.assertEqual(asyncio.run(run())["status"], "READY_FOR_REVIEW")
            job = json.loads(manifest.read_bytes())["jobs"]["fixture"]
            self.assertEqual((job["run_id"], job["stage"]), (rid, "PASS"))
            card = agy_fleet_mcp.agy_fleet_pulse(f"commander:{manifest}")
            self.assertEqual(card["nextAction"], "SOL_ACCEPTANCE_REQUIRED")
            self.assertEqual(card["counts"]["accepted"], 1)
            self.assertEqual(card["counts"]["resultReceipts"], 1)
            self.assertEqual(calls.read_text().splitlines(), ["status", "result", "result"])

    def test_agy_fleet_evidence_returns_real_sol_packet_fields(self):
        with tempfile.TemporaryDirectory() as td:
            rdir = Path(td) / "run-demo"
            rdir.mkdir()
            (rdir / "result.json").write_text(json.dumps({
                "status": "DONE",
                "summary": "Verified script output",
                "changedFiles": ["scripts/agy_fleet_hook.py"],
                "acceptance": [{"check": "unit test", "result": "PASS", "evidence": "Ran 1 test ok"}],
            }), encoding="utf-8")
            ev = agy_fleet_mcp.agy_fleet_evidence(str(rdir))
        self.assertTrue(ev["ok"])
        self.assertEqual(ev["packetVersion"], "awx.sol-packet.v1")
        self.assertEqual(ev["status"], "DONE")
        self.assertEqual(ev["changedFiles"][0]["path"], "scripts/agy_fleet_hook.py")
        self.assertTrue(ev["verification"]["filesOk"])

    def test_agy_fleet_evidence_resolves_run_id_via_batch_status_runs_key(self):
        with tempfile.TemporaryDirectory() as td:
            rdir = Path(td) / "sub-out"
            rdir.mkdir()
            (rdir / "result.json").write_text(json.dumps({
                "status": "DONE",
                "summary": "Resolved from run_id via runs list",
                "changedFiles": ["scripts/agy_fleet_mcp.py"],
                "acceptance": [{"check": "ok", "result": "PASS", "evidence": "ran ok"}],
            }), encoding="utf-8")
            fake_ds = type("FakeDs", (), {
                "batch_status": staticmethod(lambda ids: {"ok": True, "runs": [{"run_id": ids[0], "result_dir": str(rdir)}]})
            })
            with patch.object(agy_fleet_mcp, "ds", fake_ds):
                ev = agy_fleet_mcp.agy_fleet_evidence("20261126-153000-fake-run-id")
        self.assertTrue(ev["ok"], ev)
        self.assertEqual(ev["status"], "DONE")
        self.assertEqual(ev["changedFiles"][0]["path"], "scripts/agy_fleet_mcp.py")

    def test_agy_evidence_uses_exact_archived_export_at_default_cap(self):
        run_id = "20261127-120000-agy-abcdef"
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            result_dir, archived_dir = root / "result", root / "archived"
            result_dir.mkdir()
            archived_dir.mkdir()
            (result_dir / "result.json").write_text('{"status":"DONE"}', encoding="utf-8")
            export = archived_dir / "conversation.export"
            export.write_text(json.dumps({"schema_version": "ATIF-v1.7", "steps": [
                {"source": "agent", "metrics": {"prompt_tokens": 3}}
            ]}), encoding="utf-8")
            native = type("Native", (), {
                "batch_status": staticmethod(lambda _: {
                    "runs": [{"run_id": run_id, "result_dir": str(result_dir)}]
                }),
                "load_rec": staticmethod(lambda _: {"id": run_id, "runDir": str(root / "gone")}),
            })
            with patch.object(agy_fleet_mcp, "ds", native):
                with patch.object(agy_fleet_mcp.rebalancer, "_locate_via_devin_sub_ledger", return_value=export) as locate:
                    packet = agy_fleet_mcp.agy_fleet_evidence(run_id)
            locate.assert_called_once_with(run_id)
            self.assertEqual(packet["runId"], run_id)
            self.assertEqual(packet["atif"]["promptTokens"], 3)

    def test_launch_canonical_path_does_not_force_handoff_only_and_reports_hold_on_unavailable_supervisor(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            fleet_dir = root / "data" / "agent-handoff" / "devin-fleet"
            fleet_dir.mkdir(parents=True)
            plan = fleet_dir / "agy-test1234.plan.json"
            manifest = fleet_dir / "agy-test1234.fleet-progress.json"
            plan.write_text("{}", encoding="utf-8")
            with patch.object(agy_fleet_mcp, "ROOT", root), \
                    patch.object(agy_fleet_mcp.progress, "handoff_path", return_value=True), \
                    patch.object(agy_fleet_mcp, "_run_script", return_value={"ok": True, "status": "CONTINUE", "jobs": {}}) as run_s, \
                    patch.object(agy_fleet_mcp.progress, "start_handoff", return_value="supervisor-requested"):
                res_active = agy_fleet_mcp.agy_fleet_launch(str(plan), manifest_path=str(manifest), handoff_only=False)
                self.assertNotIn("--handoff-only", run_s.call_args[0][1])
                self.assertEqual(res_active["handoff"], "supervisor-requested")
            with patch.object(agy_fleet_mcp, "ROOT", root), \
                    patch.object(agy_fleet_mcp.progress, "handoff_path", return_value=True), \
                    patch.object(agy_fleet_mcp, "_run_script", return_value={"ok": True, "status": "CONTINUE", "jobs": {}}) as run_s2, \
                    patch.object(agy_fleet_mcp.progress, "start_handoff", side_effect=OSError("no-proc")):
                res_hold = agy_fleet_mcp.agy_fleet_launch(str(plan), manifest_path=str(manifest), handoff_only=True)
                self.assertIn("--handoff-only", run_s2.call_args[0][1])
                self.assertFalse(res_hold["ok"])
                self.assertEqual(res_hold["status"], "HOLD")
                self.assertEqual(res_hold["reason"], "supervisor-start-unavailable")

    def test_new_managed_launch_defaults_to_codex_and_preserves_an_existing_legacy_owner(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            directory = root / "data" / "agent-handoff" / "devin-fleet"
            directory.mkdir(parents=True)
            plan = directory / "support.plan.json"
            manifest = directory / "support.fleet-progress.json"
            plan.write_text("{}", encoding="utf-8")
            with patch.object(agy_fleet_mcp, "ROOT", root), \
                    patch.object(agy_fleet_mcp, "_run_script",
                                 return_value={"ok": True, "status": "CONTINUE", "jobs": {}}) as run, \
                    patch.object(agy_fleet_mcp.progress, "start_handoff", side_effect=OSError("unavailable")):
                result = agy_fleet_mcp.agy_fleet_launch(str(plan), manifest_path=str(manifest))
                self.assertIn("--handoff-only", run.call_args.args[1])
                self.assertEqual(result["status"], "HOLD")

                manifest.write_text(json.dumps({"schema": agy_fleet_mcp.progress.SCHEMA,
                                                "executionOwner": "agy"}), encoding="utf-8")
                agy_fleet_mcp.agy_fleet_launch(str(plan), manifest_path=str(manifest))
                self.assertNotIn("--handoff-only", run.call_args.args[1])

    def test_pulse_preserves_review_detail_and_rejects_unsupported_schema(self):
        with tempfile.TemporaryDirectory() as td:
            bad = Path(td) / "weird.json"
            bad.write_text(json.dumps({"unexpectedKeyOnly": True}), encoding="utf-8")
            self.assertEqual(agy_fleet_mcp.agy_fleet_pulse(str(bad))["reason"], "unsupported-manifest-schema")
            mf = Path(td) / "demo.fleet-progress.json"
            mf.write_text(json.dumps({
                "schema": agy_fleet_mcp.progress.SCHEMA, "slots": 2, "executionOwner": "agy",
                "recoveryStatus": "active", "reviewReceiptGaps": ["gap1"], "solReview": {"stage": "ACTIVE"},
                "jobs": {"j1": {"stage": "ACTIVE", "state": "RUNNING", "run_id": "r-1"}},
            }), encoding="utf-8")
            pul = agy_fleet_mcp.agy_fleet_pulse(str(mf))
            self.assertTrue(pul["ok"])
            self.assertEqual(pul["reviewReceiptGaps"], ["gap1"])
            self.assertEqual(pul["solReview"], {"stage": "ACTIVE"})
            self.assertIn("detailedCounts", pul)
            bad_json = Path(td) / "corrupt.json"
            bad_json.write_text("{corrupt", encoding="utf-8")
            self.assertEqual(agy_fleet_mcp.agy_fleet_pulse(str(bad_json))["reason"], "manifest-unreadable")
            foreign = Path(td) / "foreign.json"
            foreign.write_text(json.dumps({"schema": "other/v1", "jobs": {"j1": {}}, "workers": []}), encoding="utf-8")
            self.assertEqual(agy_fleet_mcp.agy_fleet_pulse(str(foreign))["reason"], "unsupported-manifest-schema")

    def test_coord_summary_uses_read_only_and_eye_validates_port(self):
        with patch.object(agy_fleet_mcp.coord, "read_status", return_value={
            "claims": [{"worker": "w1"}], "verifyQueue": [], "portAuth": None
        }) as read_status:
            summary = agy_fleet_mcp._coord_summary()
        read_status.assert_called_once()
        self.assertTrue(read_status.call_args.kwargs.get("read_only"))
        self.assertEqual(1, summary["activeClaims"])

        bad = agy_fleet_mcp._eye_dispatch_from_selector("eye:server-guard:notaport")
        self.assertFalse(bad["ok"])
        self.assertEqual("invalid_eye_server_guard_port", bad["error"])

        for bad_sel in (
            "eye:port:" + ("9" * 2000),
            "eye:port:" + ("한" * 600),
            "eye:port:123456",
            "eye:port:١٢٣",
        ):
            res = agy_fleet_mcp._eye_dispatch_from_selector(bad_sel)
            self.assertFalse(res["ok"])
            self.assertEqual("invalid_eye_port_port", res["error"])
            self.assertLess(len(json.dumps(res, ensure_ascii=False).encode("utf-8")), 1400)

        bad_zero = agy_fleet_mcp._eye_dispatch_from_selector("eye:port:0")
        self.assertFalse(bad_zero["ok"])
        self.assertEqual("invalid_eye_port_port", bad_zero["error"])

    def test_ultra_all_rounder_and_safe_uuid_mark_registration(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            brain = base / "brain"
            marks = base / "marks"
            uid = "11111111-2222-3333-4444-555555555555"
            tfile = brain / uid / ".system_generated" / "logs" / "transcript.jsonl"
            tfile.parent.mkdir(parents=True)
            tfile.write_text("{}\n", encoding="utf-8")

            ok_event = {"workspacePaths": [str(ROOT)], "conversationId": uid,
                        "lastUserInput": "Analyze and fix infra", "invocationNum": 0,
                        "tier": "ultra", "agyRole": "agy-02"}
            st = agy_fleet_hook.register_demo1_conversation_mark(ROOT, ok_event, marks_dir=marks, brain_dir=brain)
            self.assertEqual(st, "registered")
            self.assertEqual((marks / f"{uid}.mark").stat().st_size, 0)
            self.assertEqual(agy_fleet_hook.register_demo1_conversation_mark(ROOT, ok_event, marks_dir=marks, brain_dir=brain),
                             "already-registered")
            self.assertEqual(agy_fleet_hook.register_demo1_conversation_mark(
                ROOT, dict(ok_event, workspacePaths=[str(base)]), marks_dir=marks, brain_dir=brain), "foreign-workspace")

            init_msg = agy_fleet_hook.managed_pre(ROOT, ok_event)["injectSteps"][0]["ephemeralMessage"]
            self.assertIn("28-unit cap", init_msg)
            # Without a bound .fleet-progress.json on disk, Ultra all-rounder does NOT prematurely yield at invocation 3
            self.assertEqual(agy_fleet_hook.managed_pre(ROOT, dict(ok_event, invocationNum=3)), {})
            # Post-compaction <CONTEXT_SUMMARY> block >12KB does not trigger false prompt-budget yield spam
            compacted = ("<CONTEXT_SUMMARY>\nAntigravity Ultra 올라운더\n"
                         + ("y" * agy_fleet_hook.PROMPT_BUDGET_BYTES) + "\n</CONTEXT_SUMMARY>")
            self.assertEqual(agy_fleet_hook.managed_pre(
                ROOT, {"workspacePaths": [str(ROOT)], "conversationId": uid,
                       "lastUserInput": compacted, "invocationNum": 4}), {})
            # Forced scopeChanged still yields safely
            self.assertIn("Keep current ownership", agy_fleet_hook.managed_pre(
                ROOT, dict(ok_event, invocationNum=3, scopeChanged=True))["injectSteps"][0]["ephemeralMessage"])

    def test_carbon_commander_directive_uses_main_orchestrator_budget_and_tracks_sup_helper_reload(self):
        long_carbon = (
            "[초안] Antigravity Desktop의 Carbon 지휘 정정 및 조건부 배정·장기 세션 개선 지시서\n"
            "이번 기준: 주력 지휘 모델 Carbon, SOL 6.2 5개, Devin 20개의 초기 배정.\n"
            + ("가나다라마바사아자차카타파하\n" * 400)
        )
        self.assertGreater(len(long_carbon.encode("utf-8")), agy_fleet_hook.PROMPT_BUDGET_BYTES)
        ev0 = {"workspacePaths": [str(ROOT)], "conversationId": "synthetic-carbon-cmd",
               "lastUserInput": long_carbon, "invocationNum": 0}
        first = agy_fleet_hook.managed_pre(ROOT, ev0)
        self.assertIn("Main Orchestrator", first["injectSteps"][0]["ephemeralMessage"])
        self.assertNotIn("yield to Codex", first["injectSteps"][0]["ephemeralMessage"])
        for inv in (1, 3, 5):
            self.assertEqual(agy_fleet_hook.managed_pre(ROOT, dict(ev0, invocationNum=inv)), {})
        sup_file = getattr(agy_fleet_mcp.sup_helper, "__file__", None)
        self.assertIsNotNone(sup_file)
        self.assertIn(sup_file, agy_fleet_mcp._MODULE_MTIMES)
        # Simulate an mtime change to verify _refresh_modules hot-reload has no UnboundLocalError on importlib
        with patch.object(agy_fleet_mcp.importlib, "reload") as reload_mock:
            orig = agy_fleet_mcp._MODULE_MTIMES[sup_file]
            agy_fleet_mcp._MODULE_MTIMES[sup_file] = orig - 1
            agy_fleet_mcp._refresh_modules()
            reload_mock.assert_called()

    def test_sentinel_delta_pulse_marks_stale_dead_supervisor_stopped(self):
        import agy_fleet_mcp_core as mcp_core
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            manifest = root / "fleet.fleet-progress.json"
            sup_dir = manifest.with_name(manifest.name + ".supervisor")
            sup_dir.mkdir(parents=True)
            (sup_dir / "state.json").write_text(json.dumps({
                "status": "RUNNING",
                "pid": 999999999,
                "lastHeartbeatUtc": "2020-01-01T00:00:00+00:00",
                "manifest": str(manifest),
            }), encoding="utf-8")
            doc = {"fleetId": "test-pulse", "executionOwner": "agy", "jobs": {}}
            res = mcp_core.sentinel_delta_pulse(root, manifest, doc, "test-pulse-bind")
            self.assertTrue(res["ok"])
            self.assertFalse(res.get("supervisorRunning", False))

    def test_pulse_failsoft_coord_failsoft_and_recall_tools_selectors(self):
        import agy_fleet_mcp_core as mcp_core
        with tempfile.TemporaryDirectory() as tmp_dir:
            legacy_mf = Path(tmp_dir) / "legacy.json"
            legacy_mf.write_text(json.dumps({"workers": []}) + "\n", encoding="utf-8")
            with patch.object(agy_fleet_mcp.rebalancer, "inspect_fleet", return_value={"ok": False, "reason": "transient-io"}):
                pulse = agy_fleet_mcp.agy_fleet_pulse(str(legacy_mf))
            self.assertFalse(pulse["ok"])
            self.assertFalse(pulse["allTerminal"])
            self.assertEqual(pulse["reason"], "transient-io")

        with patch.object(agy_fleet_mcp.coord, "read_status", side_effect=OSError("lock-busy")):
            cs = agy_fleet_mcp._coord_summary()
            self.assertTrue(cs.get("degraded"))
            self.assertEqual(cs.get("activeClaims"), 0)

        rec_pkt = mcp_core.dispatch_continuity_selector("recall:bm25", ROOT, cap_bytes=1360)
        self.assertTrue(rec_pkt and rec_pkt["ok"])
        self.assertLessEqual(len(json.dumps(rec_pkt, ensure_ascii=False, indent=2).encode("utf-8")), 1360)

        tools_pkt = mcp_core.dispatch_continuity_selector("tools:health", ROOT, cap_bytes=1360)
        self.assertTrue(tools_pkt and tools_pkt["ok"])
        self.assertLessEqual(len(json.dumps(tools_pkt, ensure_ascii=False, indent=2).encode("utf-8")), 1360)

        unk_guard = mcp_core.dispatch_continuity_selector("guard:" + ("x" * 200), ROOT, cap_bytes=1360)
        self.assertFalse(unk_guard["ok"])
        self.assertLessEqual(len(json.dumps(unk_guard, ensure_ascii=False, indent=2).encode("utf-8")), 1360)


if __name__ == "__main__":
    unittest.main()
