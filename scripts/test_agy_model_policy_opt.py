#!/usr/bin/env python3
"""Tests for Carbon vs Hydrogen runtime detection, non-inheritance on switch, explicit fallback, and routing."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPTS_DIR.parent
for _p in (str(REPO_ROOT), str(SCRIPTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import agy_challenger_engine as eng  # noqa: E402
import agy_continuous_engine as ace  # noqa: E402
import agy_desktop_session_patterns as pat  # noqa: E402
import agy_fleet_hook as hook  # noqa: E402
import agy_fleet_mcp_core as mcp_core  # noqa: E402
import agy_native_policy as npol  # noqa: E402
import awx_auto_trigger_engine as ate  # noqa: E402


class ModelPolicyOptTests(unittest.TestCase):
    def test_current_hook_overrides_previous_selection_without_mutating_it(self):
        policy = npol.evaluate_native_policy(
            selected_model=npol.HYDROGEN, observed_model=npol.HYDROGEN, hook_model_name=npol.CARBON)
        current = policy["modelExecutionPolicy"]
        self.assertEqual(current["executionProfile"], npol.EXEC_PROFILE_CARBON)
        self.assertEqual(current["policySource"], "runtime_hook_modelName")
        self.assertEqual(current["plannerModel"], npol.HYDROGEN)
        self.assertEqual(policy["recommendedCommander"], "agy")
        self.assertTrue(current["neverMutateUserModel"])
        pair = npol.evaluate_native_policy(selected_model=npol.CARBON, hook_model_name=npol.HYDROGEN)
        self.assertTrue(pair["modelExecutionPolicy"]["isOrchestratorPair"])
        self.assertEqual(pair["modelExecutionPolicy"]["executionProfile"], npol.EXEC_PROFILE_HYDROGEN)

    def test_hook_selection_precedes_conflicting_hook_model_for_neon_and_carbon(self):
        policy_neon = npol.evaluate_native_policy(selected_model=npol.CARBON, hook_model_name="gemini-4-neon")
        self.assertFalse(policy_neon["neonExcluded"])
        self.assertEqual(policy_neon["recommendedCommander"], "agy")
        self.assertEqual(policy_neon["requestedModel"], npol.CARBON)
        self.assertEqual(policy_neon["modelExecutionPolicy"]["executionProfile"], npol.EXEC_PROFILE_CARBON)
        self.assertEqual(policy_neon["modelExecutionPolicy"]["activeModel"], npol.CARBON)
        policy_c_hook = npol.evaluate_native_policy(selected_model=npol.NEON, hook_model_name=npol.CARBON)
        self.assertEqual(policy_c_hook["requestedModel"], npol.NEON)
        self.assertEqual(policy_c_hook["modelExecutionPolicy"]["executionProfile"], npol.EXEC_PROFILE_NEON)
        self.assertEqual(policy_c_hook["modelExecutionPolicy"]["activeModel"], npol.NEON)

    def test_01_unidentified_model_refuses_to_guess_unless_explicitly_configured(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cfg_dir = root / "configs"
            cfg_dir.mkdir(parents=True)
            (cfg_dir / "agy-model-policy.json").write_text(
                json.dumps({"schema": "awx.agy-model-policy.v1", "fallbackPolicy": "auto"}),
                encoding="utf-8",
            )
            with patch.dict(os.environ, {"AWX_AGY_MODEL_POLICY": ""}, clear=False):
                auto_pol = npol.resolve_model_execution_policy(repo_root=root)
                self.assertEqual(auto_pol["executionProfile"], npol.EXEC_PROFILE_UNIDENTIFIED)
                self.assertFalse(auto_pol["modelIdentified"])
                self.assertTrue(auto_pol["requiresExplicitConfig"])
                self.assertTrue(auto_pol["neverGuessed"])
                self.assertTrue(auto_pol["neverMutateUserModel"])

                with patch.object(eng, "_latest_transcript", return_value=None):
                    plan_req = eng.build_dynamic_plan(root, goal="Analyze module", files=["a.py"], model="auto")
                self.assertFalse(plan_req["ok"])
                self.assertEqual(plan_req["tier"], "POLICY_SELECTION_REQUIRED")
                self.assertTrue(plan_req["requiresExplicitConfig"])

                # Explicit config selects Hydrogen without guessing
                (cfg_dir / "agy-model-policy.json").write_text(
                    json.dumps({"schema": "awx.agy-model-policy.v1", "fallbackPolicy": "hydrogen"}),
                    encoding="utf-8",
                )
                hyd_cfg = npol.resolve_model_execution_policy(repo_root=root)
                self.assertEqual(hyd_cfg["executionProfile"], npol.EXEC_PROFILE_HYDROGEN)
                self.assertFalse(hyd_cfg["modelIdentified"])
                self.assertTrue(hyd_cfg["explicitFallbackUsed"])
                self.assertFalse(hyd_cfg["directWorkAllowed"])

                # Explicit env overrides config to Carbon
                with patch.dict(os.environ, {"AWX_AGY_MODEL_POLICY": "carbon"}, clear=False):
                    carb_env = npol.resolve_model_execution_policy(repo_root=root)
                    self.assertEqual(carb_env["executionProfile"], npol.EXEC_PROFILE_CARBON)
                    self.assertTrue(carb_env["directWorkAllowed"])
                    self.assertEqual(carb_env["policySource"], "explicit_config:env:AWX_AGY_MODEL_POLICY")

    def test_02_runtime_detection_from_transcript_full_and_hook_model_name(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            uid = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
            brain = root / ".brain"
            logs = brain / uid / ".system_generated" / "logs"
            logs.mkdir(parents=True)
            t_full = logs / "transcript_full.jsonl"
            t_full.write_text(
                json.dumps({"source": "MODEL", "type": "PLANNER_RESPONSE", "model": "gemini-4-hydrogen-xhigh"}) + "\n",
                encoding="utf-8",
            )
            with patch.object(hook, "_canonical_brain_root", return_value=brain.resolve()):
                sel, obs = hook._resolve_session_model_signals(
                    root,
                    {
                        "workspacePaths": [str(root)],
                        "conversationId": uid,
                        "transcriptPath": str(t_full),
                    },
                    "",
                )
                self.assertEqual(obs, npol.HYDROGEN)
                self.assertEqual(sel, npol.HYDROGEN)

                # Hydrogen session must NEVER receive Carbon Ultra all-rounder banner
                res = hook.managed_pre(
                    root,
                    {
                        "workspacePaths": [str(root)],
                        "conversationId": uid,
                        "transcriptPath": str(t_full),
                        "lastUserInput": "Antigravity Desktop SOL 6.2 5개와 Devin 20개를 배치하고 지휘하라.",
                        "invocationNum": 0,
                    },
                )
                msg = res["injectSteps"][0]["ephemeralMessage"]
                self.assertIn("Hydrogen selected", msg)
                self.assertNotIn("Carbon Active-Dev", msg)
                self.assertNotIn("Ultra all-rounder", msg)

            # Hook modelName detection when transcript is absent and modelName="auto" is ignored
            self.assertIsNone(hook._extract_hook_model_name({"modelName": "auto"}))
            self.assertEqual(hook._extract_hook_model_name({"modelName": "gemini-4-hydrogen-high"}), npol.HYDROGEN)
            res_hook_h = hook.managed_pre(
                root,
                {
                    "workspacePaths": [str(root)],
                    "conversationId": "syn-hook-modelname-h",
                    "modelName": "gemini-4-hydrogen-high",
                    "lastUserInput": "SOL 6.2 5개와 Devin 20개를 배치하여 전체 분석을 진행하라.",
                    "invocationNum": 0,
                },
            )
            msg_h = res_hook_h["injectSteps"][0]["ephemeralMessage"]
            self.assertIn("Hydrogen Master Orchestrator", msg_h)
            self.assertNotIn("Carbon Active-Dev", msg_h)

    def test_03_mid_session_model_switch_does_not_inherit_prior_policy(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            uid = "12345678-1234-1234-1234-1234567890ab"
            brain = root / ".brain"
            logs = brain / uid / ".system_generated" / "logs"
            logs.mkdir(parents=True)
            t_file = logs / "transcript.jsonl"
            t_file.write_text(
                json.dumps({"source": "MODEL", "type": "PLANNER_RESPONSE", "model": "gemini-4-carbon-high"}) + "\n",
                encoding="utf-8",
            )
            with patch.object(hook, "_canonical_brain_root", return_value=brain.resolve()):
                # Turn 0: Carbon active-dev
                out0 = hook.managed_pre(
                    root,
                    {
                        "workspacePaths": [str(root)],
                        "conversationId": uid,
                        "transcriptPath": str(t_file),
                        "modelName": "gemini-4-carbon-high",
                        "lastUserInput": "Antigravity Desktop Carbon 주력 지휘로 SOL 6.2 5개와 Devin 20개를 배치하라.",
                        "invocationNum": 0,
                    },
                )
                self.assertIn("Carbon Active-Dev", out0["injectSteps"][0]["ephemeralMessage"])

                # Turn 1: Same model -> zero redundant switch banner
                out1 = hook.managed_pre(
                    root,
                    {
                        "workspacePaths": [str(root)],
                        "conversationId": uid,
                        "transcriptPath": str(t_file),
                        "modelName": "gemini-4-carbon-high",
                        "lastUserInput": "Continue",
                        "invocationNum": 1,
                    },
                )
                self.assertEqual(out1, {})

                # Turn 2: User switches mid-session to Hydrogen -> immediately supersedes Carbon policy ONCE
                out2 = hook.managed_pre(
                    root,
                    {
                        "workspacePaths": [str(root)],
                        "conversationId": uid,
                        "transcriptPath": str(t_file),
                        "modelName": "gemini-4-hydrogen-high",
                        "lastUserInput": "Now switch to Hydrogen and continue.",
                        "invocationNum": 2,
                    },
                )
                sw_msg = out2["injectSteps"][0]["ephemeralMessage"]
                self.assertIn("[MODEL-POLICY-SWITCH]", sw_msg)
                self.assertIn("CARBON_ACTIVE_DEV->HYDROGEN_ORCHESTRATOR", sw_msg)

                # Turn 3: Same Hydrogen model -> does NOT repeat switch banner
                out3 = hook.managed_pre(
                    root,
                    {
                        "workspacePaths": [str(root)],
                        "conversationId": uid,
                        "transcriptPath": str(t_file),
                        "modelName": "gemini-4-hydrogen-high",
                        "lastUserInput": "Keep going",
                        "invocationNum": 3,
                    },
                )
                self.assertEqual(out3, {})

                # Turn 4: Switch back to Carbon -> immediately restores Carbon policy ONCE
                out4 = hook.managed_pre(
                    root,
                    {
                        "workspacePaths": [str(root)],
                        "conversationId": uid,
                        "transcriptPath": str(t_file),
                        "modelName": "gemini-4-carbon-high",
                        "lastUserInput": "Back to Carbon",
                        "invocationNum": 4,
                    },
                )
                sw_back = out4["injectSteps"][0]["ephemeralMessage"]
                self.assertIn("[MODEL-POLICY-SWITCH]", sw_back)
                self.assertIn("HYDROGEN_ORCHESTRATOR->CARBON_ACTIVE_DEV", sw_back)

    def test_04_orchestrator_pair_and_differential_routing_across_engines(self):
        # Orchestrator tandem: Carbon planner + Hydrogen turn -> Hydrogen execution discipline
        pair_pol = npol.resolve_model_execution_policy(
            selected_model="Gemini 4 Carbon (High)",
            hook_model_name="gemini-4-hydrogen-high",
        )
        self.assertTrue(pair_pol["isOrchestratorPair"])
        self.assertEqual(pair_pol["executionProfile"], npol.EXEC_PROFILE_HYDROGEN)
        self.assertEqual(pair_pol["plannerModel"], npol.CARBON)
        self.assertEqual(pair_pol["activeModel"], npol.HYDROGEN)

        # Challenger engine: identical narrow task routes Carbon=direct vs Hydrogen=delegated
        c_plan = eng.build_dynamic_plan(REPO_ROOT, goal="Fix narrow check", files=["scripts/agy_native_policy.py"], model="carbon")
        h_plan = eng.build_dynamic_plan(REPO_ROOT, goal="Fix narrow check", files=["scripts/agy_native_policy.py"], model="hydrogen")
        self.assertEqual(c_plan["tier"], "T1_CARBON_DIRECT")
        self.assertTrue(c_plan["allocation"]["directWorkAllowed"])
        self.assertEqual(h_plan["tier"], "H1_HYDROGEN_DELEGATED_MICRO")
        self.assertFalse(h_plan["allocation"]["directWorkAllowed"])
        self.assertTrue(h_plan["allocation"]["summaryOnlyContext"])
        self.assertGreaterEqual(h_plan["allocation"]["devinMaxSlots"], 1)

        # Continuous engine: Hydrogen delegates hard analysis/conflict to sol-1 and bounded impl to devin
        h_native = npol.evaluate_native_policy(selected_model=npol.HYDROGEN)
        c_native = npol.evaluate_native_policy(selected_model=npol.CARBON)
        hard_task = {"worker": "t-arch", "access": "edit", "difficulty": "high", "goal": "Resolve architecture conflict across engines", "allowed_paths": ["scripts/a.py", "scripts/b.py"]}
        r_h = ace.route_agent_specialty(hard_task, devin_effective_slots=10, native_policy=h_native, sol_available_slots=2)
        r_c = ace.route_agent_specialty(hard_task, devin_effective_slots=10, native_policy=c_native, sol_available_slots=2)
        self.assertEqual(r_h["dealer"], "sol-1")
        self.assertIn("hydrogen_orchestrator_delegate_hard_analysis", r_h["reason"])
        self.assertEqual(r_c["dealer"], "devin")

        # Auto-trigger lane selection differentiates Carbon vs Hydrogen
        trig_h = ate.evaluate_trigger("Check scripts/agy_native_policy.py bug", root=REPO_ROOT, client="agy", model_profile=npol.EXEC_PROFILE_HYDROGEN)
        trig_c = ate.evaluate_trigger("Check scripts/agy_native_policy.py bug", root=REPO_ROOT, client="agy", model_profile=npol.EXEC_PROFILE_CARBON)
        self.assertEqual(trig_h["agentAllocation"]["owner"], "hydrogen-orchestrator -> devin")
        self.assertEqual(trig_c["agentAllocation"]["owner"], "carbon-active-dev")

        # MCP core selectors support challenger:policy and challenger:plan for Hydrogen and Neon (including canonical aliases)
        mcp_pol_h = mcp_core.dispatch_continuity_selector("challenger:policy:hydrogen", REPO_ROOT)
        self.assertEqual(mcp_pol_h["modelPolicy"]["executionProfile"], npol.EXEC_PROFILE_HYDROGEN)
        mcp_plan_h = mcp_core.dispatch_continuity_selector("challenger:plan:hydrogen:Refactor hook", REPO_ROOT)
        self.assertEqual(mcp_plan_h["executionProfile"], npol.EXEC_PROFILE_HYDROGEN)
        mcp_pol_n = mcp_core.dispatch_continuity_selector("challenger:policy:gemini-4-neon", REPO_ROOT)
        self.assertEqual(mcp_pol_n["modelPolicy"]["executionProfile"], npol.EXEC_PROFILE_NEON)
        mcp_plan_n = mcp_core.dispatch_continuity_selector("challenger:plan:gemini-4-neon:Refactor hook", REPO_ROOT)
        self.assertEqual(mcp_plan_n["executionProfile"], npol.EXEC_PROFILE_NEON)

    def test_05_session_banner_and_patterns_breakdown_preserve_honesty(self):
        banner_h = hook.build_session_banner(REPO_ROOT, event={"modelName": "gemini-4-hydrogen-high"})
        banner_c = hook.build_session_banner(REPO_ROOT, event={"modelName": "gemini-4-carbon-high"})
        self.assertIn("Hydrogen orchestrator", banner_h)
        self.assertIn("summary packets only", banner_h)
        self.assertIn("Carbon active-dev", banner_c)

        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            marks = tmp / "marks"
            marks.mkdir()
            brain = tmp / pat.BRAIN_PATH
            uid_h = "00000000-0000-0000-0000-000000000011"
            (marks / f"{uid_h}.mark").touch()
            tf = brain / uid_h / pat.TRANSCRIPT_PATH
            tf.parent.mkdir(parents=True)
            tf.write_text(
                "\n".join([
                    json.dumps({"type": "EPHEMERAL_MESSAGE", "content": "Antigravity Main Orchestrator / Ultra all-rounder active"}),
                    json.dumps({"type": "PLANNER_RESPONSE", "model": "gemini-4-hydrogen-xhigh", "input_tokens": 100, "output_tokens": 20, "tool_calls": [{"name": "read_file", "args": {"Path": "a"}}]}),
                ]) + "\n",
                encoding="utf-8",
            )
            with patch.object(pat.Path, "home", classmethod(lambda cls: tmp)):
                agg = pat.aggregate(marks, 7, 24, 524288)
            bd = agg["modelExecutionBreakdown"]["hydrogen_only"]
            self.assertEqual(bd["sessions"], 1)
            self.assertEqual(bd["policyMisalignmentSessions"], 1)
            self.assertEqual(bd["providerSubscriptionQuotaDeduction"], "NOT_OBSERVED")


if __name__ == "__main__":
    unittest.main()
