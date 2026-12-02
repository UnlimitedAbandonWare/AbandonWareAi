#!/usr/bin/env python3
"""End-to-end integration tests for production hooks across orchestrator, rebalancer, dispatcher, and selfimprove."""
from __future__ import annotations

import ast
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
SCRIPTS = ROOT / "scripts"
for p in (ROOT, SCRIPTS):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import devin_fleet_orchestrate as dfo  # noqa: E402
import devin_fleet_rebalancer as reb  # noqa: E402
import subagent_tool_dispatcher as dispatcher  # noqa: E402
from scripts.orch.dyn.capability import CapabilityStore  # noqa: E402
from scripts.orch.dyn.jev_mock import JevOrchMockServer  # noqa: E402
from selfimprove import run as si_run  # noqa: E402


class IntegrationHookTests(unittest.TestCase):
    def test_orchestrate_validate_and_finalize_hooks_under_ast_cap(self):
        src = (SCRIPTS / "devin_fleet_orchestrate.py").read_text(encoding="utf-8")
        self.assertLessEqual(len(src.splitlines()), 450)
        for node in ast.walk(ast.parse(src)):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                self.assertLessEqual(node.end_lineno - node.lineno, 60, node.name)

        with tempfile.TemporaryDirectory() as td, JevOrchMockServer() as srv:
            td_p = Path(td)
            plan_p = td_p / "plan.json"
            cap_p = td_p / "cap_store.json"
            manifest_p = td_p / "manifest.json"
            plan_p.write_text(json.dumps({
                "tasks": [
                    {"worker": "w01", "title": "Fix ChatService bug", "goal": "Fix streaming timeout regression in ChatService path", "access": "edit", "allowed_paths": ["scripts/orch/dyn/sample_edit.py"], "acceptance": ["focused test passes"]},
                    {"worker": "w02", "title": "Verify UI render", "goal": "Verify chat UI visual render passes gate cleanly", "access": "read-only", "allowed_paths": ["main/resources/static/"], "acceptance": ["visual verification passes"]},
                ],
            }), encoding="utf-8")
            code, out = dfo.cmd_validate(dfo.build_parser().parse_args([
                "validate", "--plan", str(plan_p), "--auto-route", "--party-optimize",
                "--jev-mode", "loopback", "--jev-endpoint", srv.url,
            ]))
            self.assertEqual(code, 0)
            self.assertTrue(out["ok"])
            self.assertIn("partyOptimization", out)
            self.assertEqual(out["partyOptimization"]["model_policy_preserved"], "swe-2-1-max")
            self.assertGreater(len(srv.records), 0)
            for t in out["tasks"]:
                self.assertEqual(t["model"], "swe-2-1-max")

            manifest_p.write_text(json.dumps({
                "fleetId": "f-int", "store": str(td_p / "store"),
                "workers": [
                    {"worker": "w01", "run_id": "r1", "title": "Fix ChatService bug", "access": "edit", "allowed_paths": ["main/java/a.java"], "model": "swe-2-1-max", "terminal": True, "released": True},
                    {"worker": "w02", "run_id": "r2", "title": "Verify UI", "access": "read-only", "allowed_paths": ["main/resources/static/"], "model": "swe-2-1-max", "terminal": True, "released": True},
                ],
            }), encoding="utf-8")
            by_id = {
                "r1": {"run_id": "r1", "state": "DONE", "terminal": True, "accepted": True, "acceptanceStatus": "PASS", "modelSeen": "swe-2-1-max", "elapsedMs": 180000, "usage": {"total_tokens": 240000}},
                "r2": {"run_id": "r2", "state": "FAILED", "terminal": True, "accepted": False, "acceptanceStatus": "FAIL", "reason": "http_429_rate_limited", "modelSeen": "swe-2-1-max"},
            }
            with patch.object(dfo, "_status_batch", return_value=({"ok": True}, by_id)):
                fcode, fout = dfo.cmd_finalize(dfo.build_parser().parse_args([
                    "finalize", "--manifest", str(manifest_p), "--capability-store", str(cap_p),
                ]))
                self.assertEqual(fcode, 0)
                self.assertEqual(fout["capabilityUpdate"]["recorded"], 2)
                # Re-running finalize with the same manifest/receipts must be idempotent (0 duplicates)
                fcode2, fout2 = dfo.cmd_finalize(dfo.build_parser().parse_args([
                    "finalize", "--manifest", str(manifest_p), "--capability-store", str(cap_p),
                ]))
                self.assertEqual(fcode2, 0)
                self.assertEqual(fout2["capabilityUpdate"]["recorded"], 0)
            loaded = CapabilityStore(store_path=cap_p)
            self.assertGreaterEqual(len(loaded.all_profiles()), 1)

            # Invalid loopback endpoint on launch must fail BEFORE claiming/delegating/manifest writing
            bad_manifest = td_p / "should_not_exist.json"
            with patch.object(dfo, "_claim_and_delegate") as cd_mock:
                lcode, lout = dfo.cmd_launch(dfo.build_parser().parse_args([
                    "launch", "--plan", str(plan_p), "--sequential", "--dry-run",
                    "--manifest", str(bad_manifest), "--jev-mode", "loopback", "--jev-endpoint", "http://example.com/v1/evaluate",
                ]))
            cd_mock.assert_not_called()
            self.assertFalse(bad_manifest.exists())
            self.assertEqual(lcode, 1)

    def test_rebalancer_attaches_swap_hazard_preserving_protected_actions(self):
        for rsn in ("http_401:auth_invalid", "http_403:plan_gate", "http_429_rate_limit"):
            rl = reb.evaluate_worker_health(
                {"worker": "w-rl", "run_id": "run-rl", "access": "edit"},
                status_row={"run_id": "run-rl", "state": "FAILED", "accepted": False, "reason": rsn},
                pid_alive_fn=lambda _: False,
            )
            self.assertEqual(rl["action"], "STOP_NO_RETRY")
            self.assertFalse(rl["retrySafe"])
            self.assertIn("swapHazard", rl)
            self.assertEqual(rl["swapHazard"]["action"], "STOP_NO_RETRY")

        non_fin = reb.evaluate_worker_health(
            {"worker": "w-inf", "run_id": "run-inf"},
            status_row={"run_id": "run-inf", "state": "RUNNING", "accepted": False},
            telemetry={"steps": float("inf"), "metrics": {"steps": float("inf"), "idle_seconds": float("nan"), "prompt_tokens": float("inf")}},
            pid_alive_fn=lambda _: True,
        )
        self.assertIn("swapHazard", non_fin)

        deliv = reb.evaluate_worker_health(
            {"worker": "w-del", "run_id": "run-del"},
            status_row={"run_id": "run-del", "state": "DELIVERY_UNKNOWN", "accepted": False},
            pid_alive_fn=lambda _: False,
        )
        self.assertEqual(deliv["action"], "RECONCILE_DELIVERY")
        self.assertEqual(deliv["swapHazard"]["action"], "RECONCILE_DELIVERY")

        unconf = reb.evaluate_worker_health(
            {"worker": "w-unc", "run_id": "run-unc"},
            status_row={"run_id": "run-unc", "state": "DONE", "accepted": False, "acceptanceStatus": "UNKNOWN"},
            pid_alive_fn=lambda _: False,
        )
        self.assertEqual(unconf["action"], "VERIFY_UNCONFIRMED_DONE")
        self.assertEqual(unconf["swapHazard"]["action"], "VERIFY_UNCONFIRMED_DONE")

        live_loop = reb.evaluate_worker_health(
            {"worker": "w-hot", "run_id": "run-hot"},
            status_row={"run_id": "run-hot", "state": "RUNNING", "accepted": False},
            telemetry={"hot_loop_detected": True, "metrics": {"idle_seconds": 360.0, "steps": 90, "prompt_tokens": 420000, "cache_hit_pct": 12.0}},
            pid_alive_fn=lambda _: True,
        )
        self.assertEqual(live_loop["action"], "RECOMMEND_COMPACT_REPLACE")
        self.assertIn("swapHazard", live_loop)

    def test_subagent_dispatcher_preserves_3_line_block_and_emits_loadout(self):
        out = dispatcher.dispatch(ROOT, target_files=["main/java/com/example/lms/ChatService.java"], task_goal="Fix chat citation", access="edit")
        self.assertEqual(len(out["block"]), 3)
        self.assertEqual(len(out["injectText"].splitlines()), 3)
        self.assertIn("loadout", out)
        self.assertLessEqual(out["loadoutSummary"]["skill_count"], 3)

        proc = subprocess.run(
            [sys.executable, "-B", str(SCRIPTS / "subagent_tool_dispatcher.py"), "dispatch", "--target-files", "scripts/orch/dyn/bridges.py"],
            cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8", check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(len(proc.stdout.strip().splitlines()), 3)

    def test_selfimprove_dyn_capability_flag_preserves_three_zone_boundaries(self):
        from scripts.orch.contracts import TelemetryObservation
        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            out_dir = td_p / "out"
            out_dir.mkdir()
            sig_events = [
                {
                    "eventId": f"e{i}", "signalId": "task_outcome",
                    "arm": "treatment" if i % 2 else "control",
                    "match": {"matchId": f"m{i//2}", "host": "shared"},
                    "metrics": {"completed": 1.0 if i % 2 else 0.0, "rework": 0.0},
                }
                for i in range(12)
            ]
            dyn_obs = [
                TelemetryObservation(
                    source_kind="devin_sub", agent_id="devin:swe-2-1-max", model="swe-2-1-max",
                    task_class="multi_file_edit", access="edit", n_allowed_paths=5,
                    state="RATE_LIMITED" if i < 2 else "DONE", accepted=None if i < 2 else True,
                    censor_kind="rate_limit" if i < 2 else "none", exec_sec=None if i < 2 else 220.0,
                    total_tokens=None if i < 2 else 550000, cache_hit_pct=28.0 if i == 2 else 76.0,
                    hot_loop=(i == 2), observed_at_utc=f"2026-11-28T0{i}:00:00+00:00",
                )
                for i in range(6)
            ]
            with patch("scripts.orch.dyn.telemetry.collect_multi_agent_telemetry", return_value=dyn_obs), patch(
                "scripts.selfimprove.signals.collect_seven_signals", return_value=sig_events
            ):
                res = si_run.run_scheduled_loop(
                    ROOT, out_dir, {"promotionEnabled": False, "signalMaxEvents": 100},
                    collect_live=True, dyn_capability=True,
                )
            self.assertIn("dynCapability", res)
            self.assertEqual(res["dynCapability"]["observations"], 6)
            self.assertGreaterEqual(res["dynCapability"]["proposals"], 2)
            self.assertGreaterEqual(res["compiledCount"], 1)
            cands = json.loads((out_dir / "candidates.json").read_text(encoding="utf-8"))
            for c in cands.get("candidates", []):
                tid = str(c.get("targetId") or "")
                self.assertFalse(tid.startswith("main/java/"))
                self.assertFalse(tid.startswith("scripts/"))


if __name__ == "__main__":
    unittest.main()
