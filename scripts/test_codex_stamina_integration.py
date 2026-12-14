#!/usr/bin/env python3
"""Integration tests for Codex stamina hooks, allocators, throttle, home sync, and recovery."""
from __future__ import annotations

import io
import json
from pathlib import Path
import sys
import tempfile
import tomllib
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

import codex_subagent_throttle as throttle  # noqa: E402
import codex_turn_start_cli as turn_cli  # noqa: E402
import fleet_context_policy as fcp  # noqa: E402
import sync_codex_model_stamina_home as home_sync  # noqa: E402
from scripts.orch.dyn import adaptive_allocator as adaptive  # noqa: E402
from scripts.orch.dyn import continuity_handoff as ch  # noqa: E402
from scripts.orch.dyn import desktop_allocator as desktop  # noqa: E402
from scripts.orch.dyn import hybrid_router as hr  # noqa: E402


class TurnStartStaminaHookTests(unittest.TestCase):
    def test_hook_switches_posture_by_active_model_inside_1197_bytes(self):
        with tempfile.TemporaryDirectory() as td:
            c_home = Path(td) / ".codex"
            c_home.mkdir()
            (c_home / "models_cache.json").write_text(
                json.dumps({
                    "models": [
                        {"slug": "gpt-6.3-astra", "context_window": 272000, "effective_context_window_percent": 95, "max_output_tokens": 128000},
                        {"slug": "gpt-6.2-sol", "context_window": 500000, "effective_context_window_percent": 95, "max_output_tokens": 128000},
                    ]
                }),
                encoding="utf-8",
            )
            cases = [
                ("gpt-6.3-astra", "ASTRA_DEL"),
                ("gpt-6.2-sol", "SOL62_FULL(ISOLATED)"),
                ("", "UNIDENTIFIED/NO_ASSUMPTION"),
            ]
            for model_val, expected_token in cases:
                payload = json.dumps({
                    "hook_event_name": "UserPromptSubmit",
                    "prompt": "PRIVATE_SECRET_999 check status",
                    **({"model": model_val} if model_val else {}),
                })
                buf = io.StringIO()
                with patch.object(turn_cli.sys, "stdin", io.StringIO(payload)), \
                     patch.object(turn_cli.sys, "stdout", buf):
                    rc = turn_cli.main(["--hook", "user-prompt", "--codex-home", str(c_home)])
                self.assertEqual(rc, 0)
                out = buf.getvalue().strip()
                self.assertLessEqual(len((out + "\r\n").encode("utf-8")), turn_cli.HOOK_STDOUT_MAX_BYTES)
                doc = json.loads(out)
                ctx = doc["hookSpecificOutput"]["additionalContext"]
                self.assertIn(expected_token, ctx)
                self.assertNotIn("PRIVATE_SECRET_999", ctx)


class AllocatorAndContextIsolationTests(unittest.TestCase):
    def test_allocators_preserve_default_5_and_expand_to_20_when_explicit(self):
        tasks = [{"priority": 1, "downstreamUnblockCount": 1} for _ in range(18)]
        b_def = adaptive.compute_sol62_pool_budget(tasks, free_ram_gb=64.0, cpu_percent=10.0)
        self.assertEqual(b_def["maxSolTotal"], 5)
        b_exp = adaptive.compute_sol62_pool_budget(tasks, free_ram_gb=96.0, cpu_percent=10.0, max_sol_total=20, reserve_verifier_slots=2)
        self.assertEqual(b_exp["maxSolTotal"], 20)
        self.assertEqual(b_exp["workerLimit"], 18)

        prof_legacy = hr.build_campaign_hybrid_profile(sol_total=9)
        self.assertEqual(prof_legacy["solRange"], (2, 5))
        prof_20 = hr.build_codex_sol20_hybrid_profile(sol_total=20, devin_max=5, reserve_verifier_slots=2)
        plan_20 = hr.compute_hybrid_pool_plan(
            devin_circuit={"circuitState": "OPEN", "admitCap": 0},
            host_resources={"freeRamGB": 96.0, "cpuPercent": 10.0},
            fallback_candidates=tasks,
            global_codex_cap=20,
            profile=prof_20,
        )
        self.assertEqual(plan_20["solTargetBand"], [2, 20])
        self.assertGreaterEqual(plan_20["solWorkerLimit"], 10)

        rec = desktop.recommend_dynamic_allocation(
            disjoint_units=18,
            difficulty="high",
            active_codex_model="gpt-6.2-sol",
            sol_pool_max=20,
            devin_pool_max=5,
            eye_override={"ok": True, "admission": {"cpuPct": 15.0, "freeRamGB": 96.0}},
            devin_cap_override={"actionableHeadroom": 5, "inCooldown": False, "blockerReason": "ready"},
            coord_doc_override={"claims": [], "verifyQueue": [], "portAuth": None},
        )
        self.assertEqual(rec["sharedPools"]["sol62"]["maxPool"], 20)
        self.assertEqual(rec["sharedPools"]["devin"]["maxPool"], 5)
        self.assertEqual(rec["codexModelStrategy"]["strategyId"], "SOL62_FULL_LOAD")

    def test_context_limits_and_subagent_cap_separation(self):
        self.assertEqual(fcp.model_aware_compact_limit("gpt-6.3-astra", stamina_tier="NORMAL"), 160000)
        self.assertEqual(fcp.model_aware_compact_limit("gpt-6.3-astra", stamina_tier="CONSERVE"), 144000)
        self.assertEqual(fcp.model_aware_compact_limit("gpt-6.2-sol", full_load=True), 372000)
        self.assertGreaterEqual(throttle.recommended_session_subagent_cap("gpt-6.2-sol", free_ram_gb=32.0, cpu_pct=20.0), 8)


class HomeSyncAndContinuityTests(unittest.TestCase):
    def test_home_sync_backups_and_preserves_mcp_while_setting_subagent_defaults(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td) / ".codex"
            home.mkdir()
            (home / "config.toml").write_text(
                'model = "gpt-6.3-astra"\n'
                'model_reasoning_effort = "ultra"\n'
                'model_auto_compact_token_limit = 300000\n\n'
                '[agents]\nmax_threads = 999\nmax_depth = 1\n\n'
                '[mcp_servers.devin_sub]\nenabled = true\n',
                encoding="utf-8",
            )
            rc = home_sync.cmd_apply(home)
            self.assertEqual(rc, 0)
            parsed = tomllib.loads((home / "config.toml").read_text(encoding="utf-8"))
            self.assertEqual(parsed["model_reasoning_effort"], "high")
            self.assertEqual(parsed["model_auto_compact_token_limit"], 180000)
            self.assertEqual(parsed["agents"]["default_subagent_model"], "gpt-6.2-sol")
            self.assertTrue(parsed["mcp_servers"]["devin_sub"]["enabled"])
            self.assertTrue((home / "agents" / "sol62_fast_scout.toml").is_file())
            self.assertTrue(list(home.glob("config.toml.bak-stamina-*")))

    def test_continuity_preserves_verified_checks_across_compaction(self):
        post = {"scripts/codex_model_stamina_policy.py": "a" * 64}
        completed = [
            {
                "check": "unit_policy -> PASS",
                "result": "PASS",
                "independentSession": True,
                "evidence": "var/receipts/sol-15.json",
                "baseCommit": "9a4db520" * 5,
                "postimageSha256": post,
                "instructionEpoch": 1,
            }
        ]
        done, rem = ch.filter_remaining_acceptance(
            ["unit_policy -> PASS", "integration -> PASS"],
            completed,
            base_commit="9a4db520" * 5,
            postimages=post,
            instruction_epoch=1,
        )
        self.assertEqual(done, ["unit_policy -> PASS"])
        self.assertEqual(rem, ["integration -> PASS"])


if __name__ == "__main__":
    unittest.main()
