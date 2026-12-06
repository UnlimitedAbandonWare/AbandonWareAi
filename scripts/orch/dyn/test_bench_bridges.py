#!/usr/bin/env python3
"""Offline + loopback wire tests for ablation_bench.py and bridges.py."""
from __future__ import annotations

import contextlib
from datetime import datetime, timedelta, timezone
import io
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts import subagent_tool_dispatcher  # noqa: E402
from scripts.devin_free_model_policy import managed_model_id  # noqa: E402
from scripts.orch.contracts import TelemetryObservation  # noqa: E402
from scripts.orch.dyn.ablation_bench import POLICIES, main as bench_main, run_ablation_benchmark  # noqa: E402
from scripts.orch.dyn.bridges import (  # noqa: E402
    attach_fleet_party_opt,
    emit_capability_prescriptions,
    enhance_fleet_validation,
    enrich_rebalance_health,
    recommend_subagent_loadout,
    record_fleet_outcomes_to_store,
)
from scripts.orch.dyn.capability import CapabilityStore  # noqa: E402
from scripts.orch.dyn.jev_mock import JevOrchMockServer  # noqa: E402
from scripts.selfimprove.prescribe import FORBIDDEN_TARGET_PREFIXES, compile_signal_candidates  # noqa: E402


def _make_dataset(n: int = 44) -> list[TelemetryObservation]:
    base = datetime(2026, 11, 20, 0, 0, tzinfo=timezone.utc)
    rows: list[TelemetryObservation] = []
    for i in range(n):
        ts = (base + timedelta(hours=i)).isoformat()
        is_wide = (i % 4 == 0)
        prior_sup = is_wide and (i % 8 == 0)
        is_loop = (i % 5 == 0)
        is_rl = (i % 7 == 0)
        if i % 3 == 0:
            aid, mod = "codex:gpt-6.2-sol", "gpt-6.2-sol"
            tclass, access = "java_core_edit", "edit"
            acc_ok = (not is_loop) and (not is_wide or prior_sup)
            tok, dur, cache = (2_400_000 if is_loop else 450_000), (950.0 if is_loop else 220.0), (22.0 if is_loop else 80.0)
        elif i % 3 == 1:
            aid, mod = "devin:swe-2-1-max", "swe-2-1-max"
            tclass, access = "multi_file_edit", "edit"
            acc_ok = (not is_loop) and (not is_wide or prior_sup)
            tok, dur, cache = (2_900_000 if is_loop else 700_000), (1100.0 if is_loop else 340.0), (25.0 if is_loop else 72.0)
        else:
            aid, mod = "agy:gemini-4-hydrogen-xhigh", "gemini-4-hydrogen-xhigh"
            tclass, access = "analysis_readonly", "read-only"
            acc_ok = True
            tok, dur, cache = 180_000, 110.0, 84.0
        rows.append(TelemetryObservation(
            source_kind="codex" if "codex" in aid else ("agy" if "agy" in aid else "devin_sub"),
            agent_id=aid, model=mod, task_class=tclass, access=access,
            n_allowed_paths=5 if is_wide else 2,
            state="RATE_LIMITED" if is_rl else ("DONE" if acc_ok else "FAILED"),
            accepted=None if is_rl else acc_ok,
            censor_kind="rate_limit" if is_rl else "none",
            exec_sec=None if is_rl else dur, queue_wait_sec=400.0 if is_loop else 20.0,
            steps=105 if is_loop else 14, total_tokens=None if is_rl else tok,
            cache_hit_pct=None if is_rl else cache, hot_loop=is_loop, error_loop=is_loop,
            duplicate_reads=6 if is_loop else 0, prior_support_used=prior_sup, observed_at_utc=ts,
        ))
    return rows


class AblationBenchTests(unittest.TestCase):
    def test_temporal_holdout_and_monte_carlo_prune_verdict(self) -> None:
        obs = _make_dataset(44)
        res = run_ablation_benchmark(obs, jev_mode="local_calibrated", holdout_frac=0.30, seed=42)
        self.assertTrue(res["ok"])
        self.assertEqual(res["split"]["train"], 31)
        self.assertEqual(res["split"]["holdout"], 13)
        self.assertEqual(set(res["policies"].keys()), set(POLICIES))

        req_metrics = {
            "success_rate", "p50_completion_sec", "p90_completion_sec",
            "mean_tokens", "rework_or_cooldown_rate", "brier_score",
            "ece", "agent_utilization", "expected_utility",
        }
        for pol, m in res["policies"].items():
            self.assertTrue(req_metrics.issubset(m.keys()), f"missing metrics in {pol}")
        full = res["policies"]["full_dynamic_jev"]
        base = res["policies"]["baseline_fixed"]
        self.assertGreater(full["success_rate"], base["success_rate"])
        self.assertLess(full["mean_tokens"], base["mean_tokens"])
        self.assertLess(full["brier_score"], base["brier_score"])
        self.assertGreater(full["expected_utility"], base["expected_utility"])
        self.assertEqual(res["technique_verdicts"]["monte_carlo"], "PRUNE")
        self.assertEqual(res["technique_verdicts"]["loadout_opt"], "KEEP")

    def test_loopback_wire_benchmark_and_cli(self) -> None:
        obs = _make_dataset(36)
        with JevOrchMockServer() as srv:
            res = run_ablation_benchmark(obs, jev_mode="loopback", mock_url=srv.url, holdout_frac=0.30, seed=7)
            self.assertTrue(res["ok"])
            self.assertEqual(res["jev_mode"], "loopback")
            self.assertTrue(res["mock_url_used"])
            self.assertGreater(len(srv.records), 0)
            for rec in srv.records:
                self.assertEqual(rec["path"], "/v1/evaluate")
                self.assertFalse(rec["zdrKeyPresent"])
                self.assertEqual(rec["status"], 200)

        with tempfile.TemporaryDirectory() as td:
            ds_path, out_path = Path(td) / "obs.jsonl", Path(td) / "bench_out.json"
            ds_path.write_text("\n".join(json.dumps(o.to_dict()) for o in obs) + "\n", encoding="utf-8")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = bench_main(["--dataset", str(ds_path), "--out", str(out_path), "--loopback"])
            self.assertEqual(code, 0)
            saved = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertTrue(saved["ok"])
            self.assertGreater(saved["loopback_requests"], 0)


class BridgesTests(unittest.TestCase):
    def test_role_routes_keep_exact_judge_and_skip_unneeded_expert(self) -> None:
        tasks = [
            {"worker": "quick", "access": "read-only"},
            {"worker": "narrow", "access": "edit", "allowed_paths": ["scripts/a.py"]},
            {"worker": "complex", "access": "edit", "difficulty": "high"},
        ]
        models = ["gemini-4-hydrogen-low", "gpt-6.2-sol", "gpt-6-sol", "model_placeholder_m528"]
        with tempfile.TemporaryDirectory() as td:
            catalog = Path(td) / "catalog.json"
            args = SimpleNamespace(role_catalog=str(catalog))
            now = datetime.now(timezone.utc)
            result = {}
            catalog.write_text(json.dumps({"observedAt": now.isoformat(), "models": models}), encoding="utf-8")
            attach_fleet_party_opt(result, tasks, args)
            routes = result["roleRouting"]["tasks"]
            self.assertEqual(routes[0]["steps"], [{"role": "triage", "model": "gemini-4-hydrogen-low"}])
            self.assertEqual([s["role"] for s in routes[1]["steps"]], ["implementation", "judge"])
            self.assertEqual(routes[2]["steps"][0], {"role": "architecture", "model": "gpt-6.2-sol"})
            self.assertEqual(routes[2]["steps"][-1], {"role": "judge", "model": "gpt-6-sol"})

            catalog.write_text(json.dumps({"observedAt": now.isoformat(), "models": models[1:2]}), encoding="utf-8")
            attach_fleet_party_opt(result, tasks, args)
            routes = result["roleRouting"]["tasks"]
            self.assertEqual(routes[0]["steps"], [{"role": "triage", "model": managed_model_id()}])
            self.assertIsNone(routes[2]["steps"][-1]["model"])

            old = now - timedelta(hours=1)
            catalog.write_text(json.dumps({"observedAt": old.isoformat(), "models": models}), encoding="utf-8")
            attach_fleet_party_opt(result, tasks, args)
            self.assertEqual(result["roleRouting"]["catalogStatus"], "stale")
            self.assertIsNone(result["roleRouting"]["tasks"][2]["steps"][0]["model"])

            catalog.write_text("[" * 2000 + "0" + "]" * 2000, encoding="utf-8")
            attach_fleet_party_opt(result, tasks, args)
            self.assertEqual(result["roleRouting"]["catalogStatus"], "invalid")
            self.assertIsNone(result["roleRouting"]["tasks"][2]["steps"][-1]["model"])

            legacy = {}
            attach_fleet_party_opt(legacy, tasks, SimpleNamespace())
            self.assertEqual(legacy, {})

    def test_enhance_fleet_validation_preserves_managed_model_policy(self) -> None:
        tasks = [
            {
                "worker": "w-wide", "title": "Refactor 5 files", "goal": "Update 5 Python files safely",
                "access": "edit", "priority": "P0", "model": "swe-2-1-max",
                "allowed_paths": ["scripts/a.py", "scripts/b.py", "scripts/c.py", "scripts/d.py", "scripts/e.py"],
                "acceptance": ["python -B -m unittest"],
            },
            *[
                {
                    "worker": f"w-slice-{i}", "title": f"Slice {i}", "goal": f"Update slice {i} safely",
                    "access": "edit", "priority": "P2", "model": "auto",
                    "allowed_paths": [f"docs/note_{i}.md"], "acceptance": ["python -B scripts/doc_tier_check.py"],
                }
                for i in range(5)
            ],
        ]
        snap = json.dumps(tasks, sort_keys=True)
        res = enhance_fleet_validation(
            tasks, jev_mode="local_calibrated",
            queue_state={"free_ram_gb": 16.0, "queue_depth": 6, "cooldown_hits_lookback": 3, "burst_rate_limit_prob": 0.35},
        )
        self.assertEqual(json.dumps(tasks, sort_keys=True), snap)
        self.assertEqual(res["recommended_mode"], "STAGGERED_BATCH")
        self.assertEqual(res["model_policy_preserved"], managed_model_id())
        for row in res["ev_rankings"]:
            self.assertEqual(row["preserved_model"], "swe-2-1-max" if row["worker"] == "w-wide" else managed_model_id())
            self.assertLessEqual(row["skill_count"], 3)
        wide_plan = next(p for p in res["party_plans"] if p["worker"] == "w-wide")
        self.assertEqual(wide_plan["decision_mode"], "MULTI_STAGE_PARTY")

    def test_enrich_rebalance_health_strict_overrides(self) -> None:
        hot_tel = {"steps": 99, "cache_hit_pct": 12.0, "hot_loop_detected": True, "idle_seconds": 500}
        cases = [
            ({"worker": "w1", "run_id": "r1"}, {"state": "FAILED", "httpStatus": 429}, {"action": "STOP_NO_RETRY"}, "STOP_NO_RETRY"),
            ({"worker": "w2", "run_id": "r2"}, {"state": "DELIVERY_UNKNOWN"}, {"action": "RECONCILE_DELIVERY"}, "RECONCILE_DELIVERY"),
            ({"worker": "w3", "run_id": "r3"}, {"state": "DONE", "accepted": False, "acceptanceStatus": "UNVERIFIED"}, {"action": "VERIFY_UNCONFIRMED_DONE"}, "VERIFY_UNCONFIRMED_DONE"),
        ]
        for worker, status, legacy, exp in cases:
            out = enrich_rebalance_health(worker, status, legacy, telemetry=hot_tel)
            self.assertEqual(out["action"], exp)
            self.assertEqual(out["swapHazard"]["action"], exp)
            self.assertTrue(out["swapHazard"]["invariantOverride"])

        live_out = enrich_rebalance_health({"worker": "w4", "run_id": "r4"}, {"state": "RUNNING", "idle_seconds": 360}, {"action": "WAIT_IN_FLIGHT"}, telemetry=hot_tel)
        self.assertIn("swapHazard", live_out)
        self.assertIn(live_out["swapHazard"]["action"], ("COMPACT_RESPAWN", "HOT_SWAP_SOL"))

    def test_recommend_subagent_loadout_preserves_3line_block(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            diag = Path(td) / "diag"
            diag.mkdir()
            base = subagent_tool_dispatcher.dispatch(
                ROOT, target_files=["scripts/orch/dyn/bridges.py"], diag_dir=str(diag),
            )
            self.assertEqual(len(base["block"]), 3)
            enriched = recommend_subagent_loadout(base, task_goal="Inspect bridge compatibility", access="read-only")
            self.assertEqual(len(enriched["block"]), 3)
            self.assertEqual(enriched["block"], base["block"])
            self.assertLessEqual(enriched["loadoutSummary"]["skill_count"], 3)
            self.assertLess(enriched["loadoutSummary"]["skill_count"], 5)
            self.assertEqual(enriched["loadoutSummary"]["droppedSkills"], [])

    def test_record_fleet_outcomes_and_3zone_prescriptions(self) -> None:
        manifest = {
            "fleetId": "f-test",
            "workers": [
                {"worker": "w1", "run_id": "r1", "access": "edit", "model": "swe-2-1-max", "allowed_paths": ["scripts/a.py"], "title": "secret sk-FAKE987654321"},
                {"worker": "w2", "run_id": "r2", "access": "edit", "model": "swe-2-1-max", "allowed_paths": ["scripts/b.py"]},
                {"worker": "w3", "run_id": "r3", "access": "read-only", "allowed_paths": []},
            ],
        }
        by_id = {
            "r1": {"state": "DONE", "terminal": True, "accepted": True, "acceptanceStatus": "PASS", "usage": {"total_tokens": 300_000}, "elapsedMs": 120_000, "endedAt": "2026-11-28T01:00:00Z"},
            "r2": {"state": "NEEDS_CONFIRM", "terminal": True, "accepted": False, "reason": "rate_limit_no_replay", "verdict": "RATE_LIMITED", "endedAt": "2026-11-28T02:00:00Z"},
            "r3": {"state": "RUNNING", "terminal": False, "accepted": None},
        }
        with tempfile.TemporaryDirectory() as td:
            sp = Path(td) / "cap_store.json"
            rec = record_fleet_outcomes_to_store(manifest, by_id, store_path=sp)
            self.assertEqual(rec["recorded"], 2)
            self.assertEqual(rec["skipped"], 1)
            self.assertTrue(sp.is_file())
            self.assertNotIn("sk-FAKE", sp.read_text(encoding="utf-8"))
            reloaded = CapabilityStore(store_path=sp)
            self.assertGreaterEqual(len(reloaded.all_profiles()), 1)

        obs = _make_dataset(12)
        props = emit_capability_prescriptions(obs)
        self.assertGreaterEqual(len(props), 2)
        for p in props:
            self.assertFalse(any(p["targetId"].startswith(pfx) for pfx in FORBIDDEN_TARGET_PREFIXES))
        compiled = compile_signal_candidates(props, measurement={"verdict": "IMPROVED", "guardBreaches": []})
        self.assertEqual(compiled["rejectedCount"], 0)
        self.assertEqual(compiled["compiledCount"], len(props))

    def test_pending_status_does_not_consume_terminal_telemetry(self) -> None:
        worker = {"worker": "w1", "run_id": "r1", "access": "read-only"}
        manifest = {"workers": [worker]}
        pending = {"r1": {"state": "PENDING", "terminal": False, "accepted": False}}
        observed = record_fleet_outcomes_to_store(manifest, pending)
        self.assertEqual(observed["recorded"], 0)
        self.assertNotIn("capabilityRecorded", worker)

        done = {"r1": {"state": "DONE", "terminal": True, "accepted": True,
                       "acceptanceStatus": "PASS", "modelSeen": "swe-2-1-max",
                       "usage": {"totalTokens": 12345, "steps": 6}}}
        observed = record_fleet_outcomes_to_store(manifest, done)
        self.assertEqual(observed["recorded"], 1)
        result = observed["observations"][0]
        self.assertEqual(result["total_tokens"], 12345)
        self.assertEqual(result["steps"], 6)
        self.assertEqual(record_fleet_outcomes_to_store(manifest, done)["recorded"], 0)

    def test_ablation_tied_timestamp_holdout_labels_do_not_leak(self) -> None:
        from copy import deepcopy
        from scripts.orch.dyn.ablation_bench import _evaluate_policy, _fit_train_models, _compute_train_stats, _temporal_split
        from scripts.orch.dyn.jev_wire import JevOrchClient

        obs_a = _make_dataset(40)
        # Tie last two holdout timestamps cleanly
        obs_a[-1].observed_at_utc = obs_a[-2].observed_at_utc
        obs_b = deepcopy(obs_a)
        obs_b[-2].accepted = not bool(obs_b[-2].accepted)
        train_a, hold_a = _temporal_split(obs_a, 0.30)
        train_b, hold_b = _temporal_split(obs_b, 0.30)
        client = JevOrchClient(mode="local_calibrated")
        store, cal, bandit = _fit_train_models(train_a, 45, client)
        ma = _evaluate_policy("full_dynamic_jev", hold_a, store, bandit, _compute_train_stats(train_a), cal, client, 45, False)
        mb = _evaluate_policy("full_dynamic_jev", hold_b, store, bandit, _compute_train_stats(train_b), cal, client, 45, False)
        self.assertEqual(ma["pacing_mode"], mb["pacing_mode"])
        self.assertEqual(ma["batch_size"], mb["batch_size"])


if __name__ == "__main__":
    unittest.main()
