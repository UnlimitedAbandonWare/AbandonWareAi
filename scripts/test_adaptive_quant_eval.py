#!/usr/bin/env python3
"""Unit and regression tests for Dual Fixed/Adaptive Quantitative Evaluation & Orchestration Fixes."""
from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
for _p in (str(REPO_ROOT), str(SCRIPT_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from cli_subagent_interface import ProviderHealthSnapshot, SubagentTaskSpec  # noqa: E402
import fleet_fallback_metrics as ffm  # noqa: E402
from scripts.orch.contracts import TelemetryObservation  # noqa: E402
from scripts.orch.dyn import adaptive_quant_eval as aqe  # noqa: E402
from scripts.orch.dyn import hybrid_router as hr  # noqa: E402
from scripts.orch.dyn import resilience_governor as rg  # noqa: E402
from scripts.orch.dyn.telemetry import _classify_censor  # noqa: E402
import ecosystem_synergy_quantifier as esq  # noqa: E402
import subagent_router as sr  # noqa: E402


class AdaptiveQuantEvalTests(unittest.TestCase):
    def test_observed_sol62_cohort_requires_exact_codex_model(self) -> None:
        samples = [
            ("codex", "codex:gpt-6.2-sol", "gpt-6.2-sol", True),
            ("codex_subagent", "codex:gpt-6.2-sol", "gpt-6.2-sol", False),
            ("codex", "codex:gpt-6.3-astra", "gpt-6.3-astra", False),
            ("codex", "codex:gpt-6.1-sol", "gpt-6.1-sol", True),
            ("codex", "codex:gpt-6.2-sol-preview", "gpt-6.2-sol-preview", True),
            ("codex", "sol-62-reviewer", "unknown", False),
            ("agy", "agy:sol-review", "gpt-6.2-sol", True),
            ("codex", "codex:gpt-6.2-sol", "gpt-6.2-sol", None),
        ]
        observations = [
            TelemetryObservation(source, agent, model, "analysis_readonly", state="DONE", accepted=accepted)
            for source, agent, model, accepted in samples
        ]
        cohort = aqe._build_observed_cohort_evidence(observations)
        self.assertEqual(cohort["totalVerifiedLabeled"], 7)
        self.assertEqual(cohort["unverifiedDoneQuarantined"], 1)
        self.assertEqual(cohort["byLane"]["sol62"]["sampleCount"], 2)
        self.assertEqual(cohort["byLane"]["sol62"]["verifiedAcceptedCount"], 1)
        self.assertEqual(cohort["byLane"]["sol62"]["verifiedAcceptRatePct"], 50.0)

    def test_zero_capacity_and_provider_holds_are_not_quality_failures(self):
        weights = aqe.derive_conditional_weights("multi_agent_ops", {"admittedDevinSlots": 0, "verifiedSamples": 12})
        self.assertIn("provider_cooldown_or_low_headroom", weights["reasons"])
        for reason in ("HTTP 401", "HTTP 403", "HTTP 429", "provider_timeout", "transport timeout"):
            kind, accepted, _ = _classify_censor("FAILED", reason, "FAILED", "FAIL", False)
            self.assertNotEqual(kind, "none", reason)
            self.assertIsNone(accepted, reason)
        for reason in ("test case 14290", "test case 401 failed", "assertion 429"):
            self.assertEqual(_classify_censor("FAILED", reason, "FAIL", "", False)[:2], ("none", False))

    def test_singleton_is_not_reused_and_all_censored_holdout_is_counted(self):
        from dataclasses import replace
        one = TelemetryObservation(source_kind="devin_sub", agent_id="devin", model="fixture",
                                   task_class="py", access="edit", n_allowed_paths=1, state="DONE",
                                   accepted=True, censor_kind="none", exec_sec=10.0, observed_at_utc="2026-12-11T00:00:00Z")
        rep = aqe.run_full_adaptive_evaluation(REPO_ROOT, observations=[one])
        self.assertEqual(rep["cohortSummary"]["holdoutCount"], 0)
        self.assertIsNone(rep["comboComparisonTable"][-1]["verifiedAcceptRatePct"])
        self.assertNotEqual(rep["comboComparisonTable"][-1]["verdict"], "HOLDOUT_REPLAY_POSITIVE_PROVISIONAL")
        held = replace(one, state="BLOCKED", accepted=None, censor_kind="rate_limit", observed_at_utc="2026-12-12T00:00:00Z")
        rep = aqe.run_full_adaptive_evaluation(REPO_ROOT, observations=[one, held])
        self.assertEqual(rep["orchestrationFlow"]["censoredHoldCount"], 1)
        raw = rep["comboScorecards"]["A"]["rawObservations"]
        self.assertEqual(raw["observed4xxHoldCount"], 1)
        self.assertIsNone(raw.get("verifiedAcceptRate"))

    def test_01_unmeasured_axes_stay_null_never_zero_and_block_mismatched_comparison(self) -> None:
        raw = {"assignedCount": 10, "verifiedAcceptedCount": 8, "durP50Sec": 120.0, "reworkRate": 0.10}
        axes = aqe.normalize_five_axes(raw)
        self.assertEqual(axes["completion_quality"], 80.0)
        self.assertIsNotNone(axes["performance_efficiency"])
        self.assertIsNone(axes["collaboration_harmony"])
        self.assertIsNone(axes["progress_improvement"])
        self.assertIsNone(axes["stability_resilience"])

        card_partial = aqe.evaluate_dual_scorecard(raw, situation="latency_optimization")
        self.assertEqual(len(card_partial["fixedEvaluation"]["unmeasuredAxes"]), 3)
        self.assertLess(card_partial["fixedEvaluation"]["measuredWeightCoverage"], aqe.COMPARABLE_COVERAGE_FLOOR)

        full_raw = {
            **raw,
            "handoffSuccessRate": 0.95,
            "conflictOrDupRate": 0.0,
            "traceOrCatalogReuseRate": 0.5,
            "verifiedLiftVsBaselinePct": 5.0,
            "noRetry4xxComplianceRate": 1.0,
            "hazardFreeRate": 0.95,
            "regressionPassRate": 0.90,
        }
        card_full = aqe.evaluate_dual_scorecard(full_raw, situation="latency_optimization", baseline_card=card_partial)
        self.assertFalse(card_full["comparison"]["comparable"])
        self.assertEqual(card_full["comparison"]["verdict"], "INCOMPARABLE_COVERAGE_MISMATCH")

    def test_02_score_inflation_trap_rejected_when_fixed_or_completion_degrades(self) -> None:
        base_raw = {
            "assignedCount": 12, "verifiedAcceptedCount": 10, "durP50Sec": 300.0, "reworkRate": 0.15,
            "handoffSuccessRate": 0.90, "conflictOrDupRate": 0.05, "traceOrCatalogReuseRate": 0.20,
            "verifiedLiftVsBaselinePct": 0.0, "noRetry4xxComplianceRate": 1.0, "hazardFreeRate": 0.90, "regressionPassRate": 0.85,
        }
        # Candidate has WORSE verified completion (8/12 vs 10/12) and lower fixed score,
        # while spiking progress_improvement under algorithm_experiment weights.
        cand_raw = {
            **base_raw,
            "verifiedAcceptedCount": 8,
            "durP50Sec": 420.0,
            "reworkRate": 0.25,
            "verifiedLiftVsBaselinePct": 22.0,
        }
        base_card = aqe.evaluate_dual_scorecard(base_raw, situation="default_balanced", condition={"verifiedSamples": 10})
        cand_card = aqe.evaluate_dual_scorecard(
            cand_raw, situation="algorithm_experiment", condition={"verifiedSamples": 8, "longTermReuseTarget": True},
            baseline_card=base_card,
        )
        comp = cand_card["comparison"]
        self.assertLess(comp["fixedDelta"], 0.0)
        if comp["adaptiveDelta"] > 0.0:
            self.assertTrue(comp["inflationDetected"])
            self.assertEqual(comp["verdict"], "REJECTED_SCORE_INFLATION")
            self.assertEqual(comp["knowledgeCategory"], "REJECTED_CANDIDATE")

    def test_03_exploratory_experiment_records_provisional_long_term_value_without_false_win(self) -> None:
        base_raw = {
            "assignedCount": 10, "verifiedAcceptedCount": 9, "durP50Sec": 200.0, "reworkRate": 0.10,
            "handoffSuccessRate": 0.95, "conflictOrDupRate": 0.02, "traceOrCatalogReuseRate": 0.30,
            "verifiedLiftVsBaselinePct": 0.0, "noRetry4xxComplianceRate": 1.0, "hazardFreeRate": 0.95, "regressionPassRate": 0.90,
        }
        exp_raw = {
            **base_raw,
            "durP50Sec": 340.0,
            "reworkRate": 0.18,
            "provisionalReusableFindings": 2,
        }
        base_card = aqe.evaluate_dual_scorecard(base_raw, situation="multi_agent_ops")
        exp_card = aqe.evaluate_dual_scorecard(exp_raw, situation="multi_agent_ops", baseline_card=base_card)
        self.assertEqual(exp_card["comparison"]["verdict"], "SHORT_TERM_LOWER_LONG_TERM_CANDIDATE")
        self.assertEqual(exp_card["comparison"]["knowledgeCategory"], "PROVISIONAL_CANDIDATE")

    def test_04_anti_oscillation_step_bound_low_sample_damping_and_regression_rollback(self) -> None:
        w_low = aqe.derive_conditional_weights(
            "fault_recovery",
            {"verifiedSamples": 2, "difficulty": "high", "providerRateLimited": True},
        )
        self.assertEqual(w_low["sampleConfidenceTier"], "EXPERIMENTAL_LOW_SAMPLE")
        self.assertAlmostEqual(sum(w_low["weights"].values()), 1.0, places=4)
        for axis in aqe.AXES:
            self.assertLessEqual(abs(w_low["weights"][axis] - aqe.FIXED_V1_WEIGHTS[axis]), aqe.MAX_WEIGHT_STEP + 1e-6)

        w_revert = aqe.derive_conditional_weights(
            "fault_recovery",
            {"verifiedSamples": 12, "consecutiveRegressions": 2},
        )
        self.assertTrue(w_revert["fallbackToFixed"])
        self.assertEqual(w_revert["formulaVersion"], aqe.FIXED_FORMULA_VERSION)
        self.assertEqual(w_revert["weights"], aqe.FIXED_V1_WEIGHTS)

    def test_05_unverified_done_never_becomes_accepted_true_in_telemetry(self) -> None:
        censor, accepted, state = _classify_censor("DONE", "", "DONE", "", None)
        self.assertEqual(censor, "none")
        self.assertIsNone(accepted)
        self.assertEqual(state, "DONE")

        censor_v, accepted_v, _ = _classify_censor("DONE", "", "DONE", "PASS", True)
        self.assertEqual(censor_v, "none")
        self.assertTrue(accepted_v)

    def test_06_fleet_fallback_metrics_fixes_pass_blocker_unverified_sol_and_empty_denominators(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            fdir = root / "fleet"
            fdir.mkdir()
            manifest = {
                "jobs": {
                    "j1": {"stage": "PASS", "blockerReason": "rate_limit_no_replay", "executor": "sol62_fallback"},
                    "j2": {
                        "stage": "PASS",
                        "executor": "sol62_fallback",
                        "sol2Verification": {"ok": True, "verdict": "PASS"},
                        "replaceCount": 1,
                    },
                    "j3": {"stage": "ACCESS_HOLD", "blockerReason": "rate_limited"},
                }
            }
            (fdir / "sample.fleet-progress.json").write_text(json.dumps(manifest), encoding="utf-8")
            f_sum = ffm.analyze_fleet_manifests(fdir)
            self.assertNotIn("PASS:rate_limit_no_replay", f_sum["blockers"])
            self.assertEqual(f_sum["recoveredHoldCount"], 1)
            self.assertEqual(f_sum["solAttempts"], 2)
            self.assertEqual(f_sum["solVerifiedPass"], 1)

            empty_kpis = ffm.compute_kpis({"total": 0, "states": {}}, {"jobs": 0})
            self.assertIsNone(empty_kpis["duplicateExecRatePct"])
            self.assertIsNone(empty_kpis["reworkRatePct"])

    def test_07_hybrid_router_campaign_profile_and_subagent_router_grok_sunset(self) -> None:
        prof = hr.build_campaign_hybrid_profile(sol_total=5, devin_max=20, reserve_verifier_slots=1)
        crit_fb = [{"worker": f"w{i}", "priority": 0} for i in range(5)]
        plan = hr.compute_hybrid_pool_plan(
            devin_circuit={"circuitState": "HALF_OPEN", "admitCap": 2},
            host_resources={"freeRamGB": 24.0, "cpuPercent": 45.0},
            fallback_candidates=crit_fb,
            profile=prof,
        )
        self.assertEqual(plan["solWorkerLimit"], 4)
        self.assertEqual(plan["reservedVerifierSlots"], 1)
        self.assertEqual(plan["solTotalTarget"], 5)

        snaps = {
            "devin": ProviderHealthSnapshot(
                provider="devin", available=True, healthy=True, supports_edit=True,
                cost_tier="free", occupied=19, limit=20, models=["swe-2-1-max"],
            ),
            "grok": ProviderHealthSnapshot(
                provider="grok", available=True, healthy=False, supports_edit=True,
                cost_tier="subscription", occupied=0, limit=0, reason="grok_cli_auto_disabled_20261213", models=["grok-4.7"],
            ),
            "sol": ProviderHealthSnapshot(
                provider="sol", available=True, healthy=True, supports_edit=True,
                cost_tier="auth", occupied=0, limit=4, models=["gpt-6.2-sol"],
            ),
        }
        simple_spec = SubagentTaskSpec(goal="Fix typo", access="edit", allowed_paths=["scripts/a.py"], difficulty="low")
        routed = sr.route_task(simple_spec, snapshots=snaps)
        self.assertEqual(routed["provider"], "devin")
        self.assertFalse(routed["cooldownSwitch"])

        wide_spec = SubagentTaskSpec(
            goal="Update four modules", access="edit",
            allowed_paths=["scripts/a.py", "scripts/b.py", "scripts/c.py", "scripts/d.py"],
        )
        wide_routed = sr.route_task(wide_spec, snapshots=snaps)
        self.assertEqual(wide_routed["provider"], "sol")

    def test_08_end_to_end_holdout_combo_report_is_leak_free_and_redacted(self) -> None:
        obs = [
            TelemetryObservation(
                source_kind="devin_sub", agent_id="devin:swe-2-1-max", model="swe-2-1-max",
                task_class="python_script_edit", access="edit", n_allowed_paths=(4 if i % 3 == 0 else 2),
                state="DONE", accepted=(i % 4 != 0), censor_kind="none", exec_sec=180.0 + 15.0 * i,
                steps=16, total_tokens=450_000, cache_hit_pct=82.0, prior_support_used=(i % 2 == 0),
                observed_at_utc=f"2026-12-{1 + (i // 3):02d}T0{i % 9}:00:00+00:00",
            )
            for i in range(18)
        ]
        with tempfile.TemporaryDirectory() as td:
            out_file = Path(td) / "eval.json"
            rep = aqe.run_full_adaptive_evaluation(REPO_ROOT, observations=obs, out_path=out_file)
            self.assertTrue(out_file.is_file())
            self.assertTrue(rep["available"])
            self.assertEqual(set(rep["comboScorecards"].keys()), {"A", "B", "C", "D"})
            self.assertGreaterEqual(rep["comboScorecards"]["D"]["fixedEvaluation"]["score"], rep["comboScorecards"]["A"]["fixedEvaluation"]["score"])
            self.assertEqual(rep["comboComparisonTable"][3]["verdict"], "HOLDOUT_REPLAY_POSITIVE_PROVISIONAL")
            self.assertIsNone(rep["comboScorecards"]["A"]["rawObservations"]["noRetry4xxComplianceRate"])

    def test_09_sol05_adversarial_counterexamples_all_closed(self) -> None:
        # 1. Missing verifiedAcceptedCount -> None (never 0.0), explicit 0 -> 0.0, accepted=11 (>10) -> None (never 110.0)
        self.assertIsNone(aqe.normalize_five_axes({"assignedCount": 10})["completion_quality"])
        self.assertEqual(aqe.normalize_five_axes({"assignedCount": 10, "verifiedAcceptedCount": 0})["completion_quality"], 0.0)
        self.assertIsNone(aqe.normalize_five_axes({"assignedCount": 10, "verifiedAcceptedCount": 11})["completion_quality"])

        # Prior 0.2800 with max_step=0.08 never exceeds 0.3600 after 4-decimal rounding
        prior = {"completion_quality": 0.2800, "performance_efficiency": 0.2000, "collaboration_harmony": 0.1600, "progress_improvement": 0.1600, "stability_resilience": 0.2000}
        proj = aqe._project_bounded_simplex({"completion_quality": 0.90, "performance_efficiency": 0.05, "collaboration_harmony": 0.05, "progress_improvement": 0.05, "stability_resilience": 0.05}, prior, max_step=0.08)
        self.assertAlmostEqual(sum(proj.values()), 1.0, places=4)
        self.assertLessEqual(proj["completion_quality"], 0.3600)
        for a in aqe.AXES:
            self.assertLessEqual(abs(proj[a] - prior[a]), 0.08 + 1e-9)

        # 2 & 3. Dropping 2400s latency sub-component within performance_efficiency is INCOMPARABLE
        b_raw = {
            "assignedCount": 10, "verifiedAcceptedCount": 8, "durP50Sec": 2400.0, "reworkRate": 0.20, "meanSteps": 20.0,
            "handoffSuccessRate": 0.90, "conflictOrDupRate": 0.05, "traceOrCatalogReuseRate": 0.20,
            "verifiedLiftVsBaselinePct": 0.0, "regressionPassRate": 0.85, "hazardFreeRate": 0.90,
        }
        c_drop = {k: v for k, v in b_raw.items() if k != "durP50Sec"}
        b_card = aqe.evaluate_dual_scorecard(b_raw)
        c_card = aqe.evaluate_dual_scorecard(c_drop, baseline_card=b_card)
        self.assertFalse(c_card["comparison"]["comparable"])
        self.assertEqual(c_card["comparison"]["verdict"], "INCOMPARABLE_COVERAGE_MISMATCH")

        # EXITED_UNVERIFIED with ro_st='passed' is False, and bare DONE with ro_st='passed' stays None
        self.assertEqual(_classify_censor("DONE", "", "EXITED_UNVERIFIED", "", None, "", "passed")[1], False)
        self.assertIsNone(_classify_censor("DONE", "", "DONE", "", None, "", "passed")[1])

        # 4. Fleet verification rejects accepted=True when explicit FAIL is present; reworkRatePct keeps combined HEAD contract
        with tempfile.TemporaryDirectory() as td:
            fdir = Path(td)
            (fdir / "m.fleet-progress.json").write_text(json.dumps({
                "jobs": {
                    "bad": {
                        "stage": "PASS", "executor": "sol62_fallback", "accepted": True,
                        "acceptanceStatus": "FAIL", "independentVerification": False,
                        "sol2Verification": {"ok": False, "verdict": "FAIL"},
                    }
                }
            }), encoding="utf-8")
            self.assertEqual(ffm.analyze_fleet_manifests(fdir)["solVerifiedPass"], 0)
        kpis = ffm.compute_kpis({"total": 1, "reworkCount": 0, "states": {"DONE": 1}}, {"jobs": 100, "reworkCount": 100})
        self.assertEqual(kpis["reworkRatePct"], 99.01)

        # Simple read-only task when Devin & Grok unavailable keeps Junie over SOL
        snaps_ro = {
            "devin": ProviderHealthSnapshot(provider="devin", available=True, healthy=False, supports_edit=True, cost_tier="free", occupied=20, limit=20, models=["swe-2-1-max"]),
            "grok": ProviderHealthSnapshot(provider="grok", available=True, healthy=False, supports_edit=True, cost_tier="subscription", occupied=0, limit=0, models=["grok-4.7"]),
            "junie": ProviderHealthSnapshot(provider="junie", available=True, healthy=True, supports_edit=False, cost_tier="free", occupied=0, limit=4, models=["junie"]),
            "sol": ProviderHealthSnapshot(provider="sol", available=True, healthy=True, supports_edit=True, cost_tier="auth", occupied=0, limit=4, models=["gpt-6.2-sol"]),
        }
        ro_spec = SubagentTaskSpec(goal="Inspect logs", access="read-only", allowed_paths=["scripts/a.py"], difficulty="low")
        self.assertEqual(sr.route_task(ro_spec, snapshots=snaps_ro)["provider"], "junie")

        # 5. Resilience governor keeps OPEN on 401/403/429 when unrelated in-flight worker records success
        with tempfile.TemporaryDirectory() as td:
            for code in (401, 403, 429):
                cb = rg.DevinCircuitBreaker(Path(td) / f"cb_{code}")
                t0 = 1_700_000_000.0
                diag = rg.classify_failure({"state": "FAILED", "httpStatus": code, "reason": f"HTTP {code}"}, now_epoch=t0)
                cb.record_failure(diag, worker="w_fail", now_epoch=t0)
                cb.record_success(worker="w_already_running", now_epoch=t0 + 2.0)
                ev = cb.evaluate(now_epoch=t0 + 3.0, live_capacity={"effectiveModelCap": 20})
                self.assertEqual(ev["circuitState"], "OPEN")
                self.assertEqual(ev["admitCap"], 0)

        # 6. Chronological trend ordering (descending input sorts oldest->newest) & ?q= trace URL
        desc_obs = [
            TelemetryObservation(source_kind="devin_sub", agent_id="devin:swe-2-1-max", model="swe-2-1-max", task_class="py", access="edit", n_allowed_paths=1, state="DONE", accepted=True, censor_kind="none", exec_sec=100.0, observed_at_utc="2026-12-13T09:00:00+00:00"),
            TelemetryObservation(source_kind="devin_sub", agent_id="devin:swe-2-1-max", model="swe-2-1-max", task_class="py", access="edit", n_allowed_paths=1, state="DONE", accepted=False, censor_kind="none", exec_sec=500.0, observed_at_utc="2026-12-05T09:00:00+00:00"),
            TelemetryObservation(source_kind="devin_sub", agent_id="devin:swe-2-1-max", model="swe-2-1-max", task_class="py", access="edit", n_allowed_paths=1, state="DONE", accepted=False, censor_kind="none", exec_sec=900.0, observed_at_utc="2026-12-01T09:00:00+00:00"),
        ]
        trends = aqe._build_trend_series(desc_obs)
        self.assertEqual(trends[0]["durP50Sec"], 900.0)
        self.assertEqual(trends[2]["durP50Sec"], 100.0)
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            run = root / "data/agent-handoff/agy-codex/fixture-20261213"
            run.mkdir(parents=True)
            (run / "receipt.json").write_text("{}", encoding="utf-8")
            report = aqe.run_full_adaptive_evaluation(root, observations=desc_obs, admitted_devin_slots=0)
            self.assertEqual(report["receiptLinks"][0]["traceFilterUrl"], "/admin/trace-snapshots?q=fixture-20261213")
            self.assertEqual(report["orchestrationFlow"]["admittedDevinSlots"], 0)


if __name__ == "__main__":
    unittest.main()
