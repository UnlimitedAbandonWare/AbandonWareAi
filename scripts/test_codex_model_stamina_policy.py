#!/usr/bin/env python3
"""Unit tests for scripts/codex_model_stamina_policy.py."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

import codex_model_stamina_policy as pol  # noqa: E402


def _make_fake_codex_home(td: Path, *, config_model: str = "gpt-6.3-astra") -> Path:
    ch = td / ".codex"
    (ch / "sessions" / "2026" / "12" / "13").mkdir(parents=True, exist_ok=True)
    (ch / "config.toml").write_text(
        f'model = "{config_model}"\nmodel_reasoning_effort = "high"\nmodel_auto_compact_token_limit = 180000\n',
        encoding="utf-8",
    )
    (ch / "models_cache.json").write_text(
        json.dumps({
            "models": [
                {
                    "slug": "gpt-6.3-astra",
                    "context_window": 272000,
                    "effective_context_window_percent": 95,
                    "max_output_tokens": 128000,
                    "supported_reasoning_levels": [{"effort": e} for e in ("low", "medium", "high", "ultra")],
                },
                {
                    "slug": "gpt-6.2-sol",
                    "context_window": 500000,
                    "effective_context_window_percent": 95,
                    "max_output_tokens": 128000,
                    "supported_reasoning_levels": [{"effort": e} for e in ("low", "medium", "high", "ultra")],
                },
            ]
        }),
        encoding="utf-8",
    )
    return ch


def _write_rollout(path: Path, model: str, effort: str, used_pct: float, input_tokens: int, limit_id: str = "codex") -> None:
    lines = [
        json.dumps({"type": "session_meta", "payload": {"id": "sess-1", "model_provider": "openai"}}),
        json.dumps({"type": "turn_context", "payload": {"model": model, "effort": effort}}),
        json.dumps({
            "type": "event_msg",
            "payload": {
                "type": "token_count",
                "rate_limits": {"limit_id": limit_id, "plan_type": "pro", "primary": {"used_percent": used_pct, "window_minutes": 10080}},
                "info": {"total_token_usage": {"input_tokens": input_tokens, "cached_input_tokens": int(input_tokens * 0.9), "output_tokens": 12000}},
            },
        }),
        json.dumps({"type": "response_item", "payload": {"type": "function_call", "name": "exec_command"}}),
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


class ModelIdentificationTests(unittest.TestCase):
    def test_duplicate_session_matches_do_not_elect_by_mtime(self):
        with tempfile.TemporaryDirectory() as td:
            ch = _make_fake_codex_home(Path(td))
            for i, model in enumerate(("gpt-6.3-astra", "gpt-6.2-sol")):
                path = ch / f"sessions/2026/12/13/rollout-{i}-shared-id.jsonl"
                _write_rollout(path, model, "high", 29.0, 120000)
            self.assertIsNone(pol._find_rollout_by_session_id(ch, "shared-id"))

    def test_never_guesses_from_config_or_mtime_when_runtime_absent(self):
        with tempfile.TemporaryDirectory() as td:
            ch = _make_fake_codex_home(Path(td), config_model="gpt-6.3-astra")
            _write_rollout(ch / "sessions/2026/12/13/rollout-2026-12-13-other.jsonl", "gpt-6.3-astra", "ultra", 40.0, 50000)
            det = pol.identify_active_codex_model(codex_home=ch)
            self.assertFalse(det["identified"])
            self.assertIsNone(det["activeModel"])
            self.assertFalse(det["assumedFromConfig"])
            self.assertEqual(det["configHint"]["configModelHint"], "gpt-6.3-astra")
            prof = pol.resolve_stamina_profile(det, codex_home=ch)
            self.assertEqual(prof["strategyId"], "UNIDENTIFIED_CONSERVATIVE")
            self.assertFalse(prof["delegationPolicy"]["fanOutAllowed"])

    def test_identifies_from_hook_stdin_and_bound_rollout_transcript(self):
        with tempfile.TemporaryDirectory() as td:
            ch = _make_fake_codex_home(Path(td), config_model="gpt-6.3-astra")
            rpath = ch / "sessions/2026/12/13/rollout-2026-12-13-sid-sol-1.jsonl"
            _write_rollout(rpath, "gpt-6.2-sol", "high", 29.0, 120000)
            det = pol.identify_active_codex_model(
                hook_event={"session_id": "sid-sol-1", "transcript_path": str(rpath)},
                codex_home=ch,
            )
            self.assertTrue(det["identified"])
            self.assertEqual(det["activeModel"], "gpt-6.2-sol")
            self.assertEqual(det["detectionSource"], "rollout-turn-context")
            self.assertEqual(det["rateLimitUsedPct"], 29.0)


class DifferentialStaminaTests(unittest.TestCase):
    def test_advisory_is_distinct_from_host_policy_and_fits_small_windows(self):
        for model in ("gpt-6.3-astra", "gpt-6.2-sol"):
            detection = {"identified": True, "activeModel": model}
            with patch.object(pol, "read_model_catalog_entry", return_value={
                    "contextWindow": 128000, "maxOutputTokens": 32000, "effectiveContextPercent": 95}):
                prof = pol.resolve_stamina_profile(detection)
            self.assertLessEqual(prof["contextPolicy"]["autoCompactTokenLimit"], 96000)
            line = pol.render_stamina_hook_line(detection, prof)
            self.assertIn("target=", line)
            self.assertLessEqual(len(line.encode()), 110)
        self.assertEqual(5, pol.resolve_stamina_profile(
            {"identified": True, "activeModel": "gpt-6.3-astra"})["delegationPolicy"]["maxSolPool"])

    def test_astra_three_stamina_tiers_and_rotation(self):
        with tempfile.TemporaryDirectory() as td:
            ch = _make_fake_codex_home(Path(td))
            rpath = ch / "sessions/2026/12/13/rollout-2026-12-13-astra-1.jsonl"
            _write_rollout(rpath, "gpt-6.3-astra", "high", 27.0, 150000)
            det = pol.identify_active_codex_model(hook_event={"transcript_path": str(rpath)}, codex_home=ch)

            p_norm = pol.resolve_stamina_profile(det, quota_used_pct_override=27.0, codex_home=ch)
            self.assertEqual(p_norm["strategyId"], "ASTRA_COMMAND_DELEGATION")
            self.assertEqual(p_norm["staminaTier"], "NORMAL")
            self.assertEqual(p_norm["contextPolicy"]["autoCompactTokenLimit"], 160000)
            self.assertFalse(p_norm["astraConservationIsolated"])
            self.assertFalse(p_norm["contextPolicy"]["threadRotateRecommended"])

            p_cons = pol.resolve_stamina_profile(det, quota_used_pct_override=68.0, codex_home=ch)
            self.assertEqual(p_cons["staminaTier"], "CONSERVE")
            self.assertEqual(p_cons["contextPolicy"]["autoCompactTokenLimit"], 144000)
            self.assertEqual(p_cons["delegationPolicy"]["preferIndependentProvider"], "devin_free")

            p_crit = pol.resolve_stamina_profile(det, quota_used_pct_override=85.0, codex_home=ch)
            self.assertEqual(p_crit["staminaTier"], "CRITICAL_STAMINA")
            self.assertFalse(p_crit["recommendedEffort"]["ultraAllowed"])
            self.assertTrue(p_crit["contextPolicy"]["threadRotateRecommended"])

    def test_sol62_full_load_isolated_from_astra_conservation(self):
        with tempfile.TemporaryDirectory() as td:
            ch = _make_fake_codex_home(Path(td))
            det = pol.identify_active_codex_model(explicit_model="gpt-6.2-sol", model_source="runtime-verified", codex_home=ch)
            prof = pol.resolve_stamina_profile(det, quota_used_pct_override=88.0, codex_home=ch)
            self.assertEqual(prof["strategyId"], "SOL62_FULL_LOAD")
            self.assertTrue(prof["astraConservationIsolated"])
            self.assertEqual(prof["contextPolicy"]["autoCompactTokenLimit"], 372000)
            self.assertEqual(prof["recommendedEffort"]["default"], "high")
            self.assertTrue(prof["recommendedEffort"]["ultraAllowed"])
            self.assertFalse(prof["delegationPolicy"]["suppressSubagents"])
            self.assertEqual(prof["delegationPolicy"]["maxSolPool"], 20)
            self.assertEqual(prof["delegationPolicy"]["maxDevinPool"], 5)


class ProviderIndependenceAndReanalysisTests(unittest.TestCase):
    def test_shared_weekly_limit_needs_two_observed_weekly_windows(self):
        with tempfile.TemporaryDirectory() as td:
            ch = _make_fake_codex_home(Path(td))
            def report():
                return pol.verify_provider_quota_and_delegation_roi(
                    codex_home=ch, days=7, max_files=10)["providerPools"]["openaiCodex"]
            _write_rollout(ch / "sessions/2026/12/13/rollout-a.jsonl", "gpt-6.3-astra", "high", 5, 500)
            self.assertIsNone(report()["astraAndSolShareWeeklyQuota"])
            short = ch / "sessions/2026/12/13/rollout-b.jsonl"
            _write_rollout(short, "gpt-6.2-sol", "high", 7, 700)
            short.write_text(short.read_text(encoding="utf-8").replace("10080", "300"), encoding="utf-8")
            self.assertIsNone(report()["astraAndSolShareWeeklyQuota"])

    def test_provider_independence_and_delegation_not_proof_of_savings(self):
        with tempfile.TemporaryDirectory() as td:
            ch = _make_fake_codex_home(Path(td))
            _write_rollout(ch / "sessions/2026/12/13/rollout-2026-12-13-a.jsonl", "gpt-6.3-astra", "ultra", 30.0, 200000, limit_id="codex")
            _write_rollout(ch / "sessions/2026/12/13/rollout-2026-12-13-b.jsonl", "gpt-6.2-sol", "high", 31.0, 50000, limit_id="codex")
            rep = pol.verify_provider_quota_and_delegation_roi(codex_home=ch, days=7, max_files=10)
            self.assertFalse(rep["delegationAloneIsSavingsProof"])
            self.assertTrue(rep["providerPools"]["openaiCodex"]["astraAndSolShareWeeklyQuota"])
            self.assertTrue(rep["providerPools"]["devinFree"]["independent"])
            self.assertEqual(rep["netSavingsEvaluation"]["liveCounterfactualSavings"], "NOT_OBSERVED")
            self.assertEqual(rep["observedArms"]["gpt-6.3-astra:ultra"]["commands"], 1)

    def test_skip_parent_reanalysis_requires_matching_disk_postimage(self):
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            (repo / "scripts").mkdir()
            f = repo / "scripts" / "sample.py"
            f.write_bytes(b"print('ok')\n")
            sha = hashlib.sha256(f.read_bytes()).hexdigest()

            ok_pkt = {
                "conclusion": "Fixed boundary guard cleanly.",
                "evidence": ["scripts/sample.py:1"],
                "verified": True,
                "postimageSha256": {"scripts/sample.py": sha},
            }
            self.assertFalse(pol.should_skip_parent_reanalysis(repo, ok_pkt)["skipParentReanalysis"])
            ok_pkt.update(taskId="task1", runId="r1", instructionRef="req1", workerId="sol3")
            receipt = {**ok_pkt, "reviewerId": "sol5", "acceptanceStatus": "PASS", "accepted": True}
            def check(packet=ok_pkt, review=receipt):
                return pol.should_skip_parent_reanalysis(repo, packet, verified_receipt=review)
            self.assertTrue(check()["skipParentReanalysis"])
            with patch.object(Path, "read_bytes", side_effect=PermissionError("locked")):
                self.assertFalse(check()["skipParentReanalysis"])
            for change in ({"taskId": "other"}, {"runId": "r2"}, {"instructionRef": "req2"},
                           {"reviewerId": "sol3"}, {"accepted": False}, {"postimageSha256": {}}):
                self.assertFalse(check(review={**receipt, **change})["skipParentReanalysis"])
            self.assertFalse(check(packet={**ok_pkt, "evidence": True})["skipParentReanalysis"])

            f.write_bytes(b"print('drifted')\n")
            drift = check()
            self.assertFalse(drift["skipParentReanalysis"])
            self.assertIn("postimage_mismatch", drift["reason"])


    def test_protected_postimage_names_rejected_before_file_probe(self):
        with patch.object(pol, "_is_safe_regular_file", return_value=True) as probe:
            for name in ("secret", ".credentials", "credentials.json", "tokens", "token.json",
                         "scripts/a.py:stream", "secret./file", "docs/.env.local"):
                self.assertIsNone(pol._safe_repo_rel(ROOT, name), name)
            probe.assert_not_called()

    @unittest.skipUnless(sys.platform == "win32", "NTFS junction")
    def test_postimage_cannot_follow_a_junction_even_within_repo(self):
        import _winapi
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            real, link = root / "real", root / "alias"
            real.mkdir()
            (real / "a.py").write_bytes(b"pass")
            _winapi.CreateJunction(str(real), str(link))
            self.assertIsNone(pol._safe_repo_rel(root, "alias/a.py"))
            self.assertEqual(real / "a.py", pol._safe_repo_rel(root, "real/a.py"))


class DynamicFleet20x5Tests(unittest.TestCase):
    def test_lease_paths_preserve_hidden_segments_and_case_but_compare_case_insensitively(self):
        name = ".agents/skills/Case/SKILL.md"
        tasks = [{"id": "skill", "access": "edit", "allowed_paths": ["./" + name]},
                 {"id": "tree", "access": "edit", "allowed_paths": [".AGENTS/skills"]}]
        plan = pol.plan_dynamic_fleet(tasks, active_model="gpt-6.3-astra", check_trace_reuse=False)
        self.assertEqual(2, len(plan["waves"]))
        self.assertEqual([name], plan["waves"][0]["assignments"][0]["allowed_paths"])
        for path in ("../docs/a.md", "/docs/a.md", "C:/docs/a.md", "docs/../a", "tokens/a", "shared.env"):
            with self.assertRaises(ValueError, msg=path):
                pol.plan_dynamic_fleet([{"id": "bad", "allowed_paths": [path]}],
                                       active_model="gpt-6.3-astra", check_trace_reuse=False)

    def test_unrecognized_names_cannot_select_a_codex_pool_by_substring(self):
        for model in ("unknown-sol-proxy", "other-astra", "hydrogen", "carbon", "neon"):
            plan = pol.plan_dynamic_fleet([{"id": "check"}], active_model=model, check_trace_reuse=False)
            self.assertEqual([], plan["waves"])

    def test_resume_uses_exact_run_and_keeps_context_in_trace_lookup(self):
        tasks = [{"id": "one", "goal": "inspect", "context": "scope", "runId": "run1"},
                 {"id": "two", "after": ["one"]}]
        with patch("scripts.orch.trace_reuse_index.lookup_reusable_trace",
                   side_effect=[{"classification": "DIRECT_REUSE", "runId": "run1"}, {}]) as lookup:
            plan = pol.plan_dynamic_fleet(tasks, active_model="gpt-6.2-sol")
        self.assertEqual("run1", plan["skippedReuse"][0]["priorRunId"])
        self.assertEqual("scope", lookup.call_args_list[0].args[0]["context"])
        self.assertEqual("two", plan["waves"][0]["assignments"][0]["id"])

    def test_preserve_pending_unaccepted_and_mismatched_ids_without_redispatch(self):
        tasks = [{"id": "pending", "run_id": "p", "status": "RUNNING"},
                 {"id": "audit", "priorRunId": "a", "status": "DONE", "accepted": False},
                 {"id": "later", "depends_on": ["audit"]}]
        with patch("scripts.orch.trace_reuse_index.lookup_reusable_trace",
                   side_effect=lambda spec, root: ({"classification": "DIRECT_REUSE", "runId": "other"}
                                                   if spec.get("goal") else {})):
            tasks[0]["goal"] = tasks[1]["goal"] = "check prior result"
            for enabled in (True, False):
                plan = pol.plan_dynamic_fleet(tasks, active_model="gpt-6.3-astra", check_trace_reuse=enabled)
                self.assertEqual([], plan["waves"])
                self.assertEqual({"pending": "p", "audit": "a"}, plan["retainedRunIds"])
                self.assertEqual({"pending", "audit", "later"}, set(plan["overflowTaskIds"]))

    def test_resumed_editor_keeps_its_scope_across_waves(self):
        tasks = [{"id": "same", "allowed_paths": ["scripts/shared.py"]},
                 {"id": "old", "runId": "r1", "access": "edit",
                  "allowed_paths": ["Scripts/shared.py", "scripts/sub"]},
                 {"id": "later", "after": "free", "allowed_paths": ["scripts/sub/file.py"]},
                 {"id": "child", "after": "same"},
                 {"id": "read", "access": "read-only", "allowed_paths": ["scripts/shared.py"]},
                 {"id": "free", "allowed_paths": ["scripts/sub2/file.py"]}]
        for prior in ({"status": "RUNNING"}, {"status": "DONE", "accepted": False}, {}):
            resumed = [tasks[0], {**tasks[1], **prior}, *tasks[2:]]
            plan = pol.plan_dynamic_fleet(resumed, active_model="gpt-6.2-sol", check_trace_reuse=False)
            self.assertEqual({"old": "r1"}, plan["retainedRunIds"])
            self.assertEqual({"old", "same", "later", "child"}, set(plan["overflowTaskIds"]))
            self.assertEqual({"free", "read"}, {a["id"] for w in plan["waves"] for a in w["assignments"]})
        completed = {**tasks[1], "status": "DONE", "accepted": True, "acceptanceStatus": "PASS"}
        plan = pol.plan_dynamic_fleet([completed, tasks[0]], active_model="gpt-6.2-sol", check_trace_reuse=False)
        self.assertEqual("same", plan["waves"][0]["assignments"][0]["id"])

    def test_dependencies_never_bypassed_and_ids_unique(self):
        tasks = [{"id": "a", "after": ["b"]}, {"id": "b", "after": ["a"]},
                 {"id": "c", "after": ["unknown"]}, {"id": "independent"}]
        plan = pol.plan_dynamic_fleet(tasks, active_model="gpt-6.2-sol", check_trace_reuse=False)
        self.assertEqual(["a", "b", "c"], plan["overflowTaskIds"])
        with self.assertRaises(ValueError):
            pol.plan_dynamic_fleet(tasks + tasks, check_trace_reuse=False)

    def test_current_negative_status_wins_over_old_pass_on_same_run(self):
        with patch("scripts.orch.trace_reuse_index.lookup_reusable_trace",
                   return_value={"classification": "DIRECT_REUSE", "runId": "old"}):
            for status in ({"state": "RUNNING"}, {"status": "NEEDS_CONFIRM"}, {"stage": "FAIL"},
                           {"accepted": False}, {"acceptanceStatus": "NOT_RUN"}, {"queueStatus": "PENDING"}):
                tasks = [{"id": "old-task", "runId": "old", **status},
                         {"id": "child", "after": "old-task", "access": "edit", "allowed_paths": ["x.py"]}]
                plan = pol.plan_dynamic_fleet(tasks, active_model="gpt-6.3-astra")
                self.assertEqual(["old-task", "child"], plan["overflowTaskIds"], status)
                self.assertEqual([], plan["skippedReuse"])

    def test_reused_task_must_have_verified_prerequisites_in_current_graph(self):
        with patch("scripts.orch.trace_reuse_index.lookup_reusable_trace",
                   side_effect=lambda spec, root: {"classification": "DIRECT_REUSE", "runId": spec["runId"]}):
            for dependency in ("self", "missing", "child", None):
                tasks = [{"id": "child", "runId": "r2", "after": "self"},
                         {"id": "self", "runId": "r1", "after": dependency}]
                plan = pol.plan_dynamic_fleet(tasks, active_model="gpt-6.2-sol")
                self.assertEqual(0 if dependency else 2, plan["totals"]["skippedReuse"])
                self.assertEqual({"child": "r2", "self": "r1"} if dependency else {}, plan["retainedRunIds"])
                self.assertFalse(plan["waves"])

    def test_role_budget_is_separate_from_dependency_depth_and_live_capacity(self):
        tasks = [{"id": str(i), "after": [str(i-1)] if i else []} for i in range(25)]
        for model, sol, devin in (("gpt-6.3-astra", 5, 20), ("gpt-6.2-sol", 20, 5)):
            plan = pol.plan_dynamic_fleet(tasks, active_model=model, check_trace_reuse=False)
            self.assertEqual((sol, devin), (plan["budgets"]["solTotalCap"], plan["budgets"]["devinCap"]))
            self.assertEqual(25, len(plan["waves"]))
        for opts in ({}, {"active_model": "gpt-6.2-sol", "sol_budget": 0, "devin_in_cooldown": True}):
            self.assertFalse(pol.plan_dynamic_fleet(tasks, check_trace_reuse=False, **opts)["waves"])

    def test_allocates_20_sol_and_5_devin_across_disjoint_waves_with_roi_filter(self):
        tasks = []
        # 5 independent Devin-suitable tasks
        for i in range(1, 6):
            tasks.append({
                "id": f"devin-t{i}",
                "goal": f"Update scripts/devin_m{i}.py and run unit test",
                "access": "edit",
                "allowed_paths": [f"scripts/devin_m{i}.py"],
                "difficulty": "medium",
                "task_class": "python_script_edit",
                "priority": 1,
            })
        # 18 SOL architectural/core edit tasks + 2 independent verifiers + 1 overlapping edit + 1 low-ROI task
        for i in range(1, 19):
            tasks.append({
                "id": f"sol-arch-{i:02d}",
                "goal": f"Design architecture and refactor core module {i}",
                "access": "edit",
                "allowed_paths": [f"scripts/sol_core_{i:02d}.py"],
                "difficulty": "high",
                "task_class": "orch_core_edit",
                "priority": 0 if i <= 3 else 1,
            })
        tasks.append({"id": "sol-ver-1", "goal": "Independent verification of core modules", "access": "read-only", "allowed_paths": [], "difficulty": "high", "priority": 1})
        tasks.append({"id": "sol-ver-2", "goal": "Adversarial counterexample audit", "access": "read-only", "allowed_paths": [], "difficulty": "high", "priority": 1})
        tasks.append({"id": "overlap-sol-1", "goal": "Architecture follow-up on scripts/sol_core_01.py", "access": "edit", "allowed_paths": ["scripts/sol_core_01.py"], "difficulty": "high", "task_class": "orch_core_edit", "priority": 2})
        tasks.append({"id": "trivial-noop", "goal": "Read one line", "access": "read-only", "allowed_paths": ["README.md"], "difficulty": "low", "priority": 3, "estimated_gain": 0.05})

        plan = pol.plan_dynamic_fleet(
            tasks,
            active_model="gpt-6.2-sol",
            sol_budget=20,
            devin_budget=5,
            reserve_verifiers=2,
            free_ram_gb=24.0,
            cpu_percent=20.0,
            check_trace_reuse=False,
        )
        self.assertEqual(plan["totals"]["devinWorkers"], 5)
        self.assertEqual(plan["totals"]["solVerifiers"], 2)
        self.assertGreaterEqual(plan["totals"]["solWorkers"], 16)
        self.assertLessEqual(plan["totals"]["solWorkers"] + plan["totals"]["solVerifiers"], 20)
        self.assertEqual(plan["totals"]["skippedLowRoi"], 1)
        # Ensure overlapping edit on scripts/sol_core_01.py was pushed to a later wave (never same wave)
        wave1_ids = {a["id"] for a in plan["waves"][0]["assignments"]}
        self.assertIn("sol-arch-01", wave1_ids)
        self.assertNotIn("overlap-sol-1", wave1_ids)


if __name__ == "__main__":
    unittest.main()
