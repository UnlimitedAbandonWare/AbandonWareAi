#!/usr/bin/env python3
"""Offline unit tests for scripts.orch.dyn.telemetry and scripts.orch.dyn.capability."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.orch.contracts import STAT_NAMES, TaskDescriptor, TelemetryObservation  # noqa: E402
from scripts.orch.dyn.capability import CapabilityStore  # noqa: E402
from scripts.orch.dyn.telemetry import (  # noqa: E402
    collect_multi_agent_telemetry,
    load_observations_jsonl,
    parse_timestamp_utc,
    summarize_observations,
)


def _write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


class TelemetryTests(unittest.TestCase):
    def test_kst_and_iso_timestamp_parsing(self) -> None:
        dt_kst = parse_timestamp_utc("2026-11-28 09:13:47 KST")
        self.assertIsNotNone(dt_kst)
        self.assertEqual(dt_kst, datetime(2026, 11, 28, 0, 13, 47, tzinfo=timezone.utc))

        dt_iso7 = parse_timestamp_utc("2026-11-28T00:16:07.9083276+00:00")
        self.assertIsNotNone(dt_iso7)
        self.assertEqual(dt_iso7.hour, 0)
        self.assertEqual(dt_iso7.minute, 16)
        self.assertEqual(dt_iso7.tzinfo, timezone.utc)

        dt_z = parse_timestamp_utc("2026-11-28T00:02:23.129Z")
        self.assertIsNotNone(dt_z)
        self.assertEqual(dt_z.second, 23)
        self.assertIsNone(parse_timestamp_utc("not-a-timestamp"))

    def test_collect_join_censor_and_redaction(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            sub_dir = root / "sub_runs"
            dd_dir = root / "dd_runs"
            codex_dir = root / "codex"
            agy_dir = root / "agy"

            # 1. Joined devin-sub DONE run with ATIF + missing runDir path fallback
            sub1 = sub_dir / "20261128-090000-edit-py-111111"
            _write_json(sub1 / "sub-run.json", {
                "id": sub1.name,
                "title": "Secret prompt title sk-FAKE1234567890",
                "goal": "TOP SECRET USER PROMPT",
                "access": "edit",
                "allowedPaths": ["scripts/orch/dyn/sample.py"],
                "state": "DONE",
                "verdict": "DONE",
                "accepted": True,
                "acceptanceStatus": "PASS",
                "requestedModel": "swe-2-1-max",
                "activeModel": "swe-2-1-max",
                "createdAt": "2026-11-28 09:00:00 KST",
                "startedAt": "2026-11-28 09:01:00 KST",
                "endedAt": "2026-11-28 09:04:00 KST",
                "runDir": str(root / "missing_moved_run_dir"),
            })
            dd1 = dd_dir / "dd-run-111111"
            _write_json(dd1 / "meta.json", {
                "brief": f"C:\\Users\\fake\\devin-sub\\runs\\{sub1.name}\\PASTE_DEVIN.txt",
                "model": "swe-2-1-max",
                "startedAt": "2026-11-28T00:01:00.0000000+00:00",
            })
            _write_json(dd1 / "conversation.export", {
                "schema_version": "atif-v1.7",
                "agent": {"model_name": "SWE-2.1 Max"},
                "steps": [
                    {"step_id": 1, "source": "agent", "metrics": {"prompt_tokens": 1000, "completion_tokens": 200, "cached_tokens": 800},
                     "tool_calls": [{"function_name": "Bash", "arguments": {"command": "echo sk-SECRET_ABC123456"}}]}
                ],
                "final_metrics": {"total_prompt_tokens": 1000, "total_completion_tokens": 200, "total_cached_tokens": 800},
            })

            # 2. Censored rate_limit run + dedupe_unknown + preboot + infra_hold
            for slug, st, rsn, ver, acc in [
                ("run-rl", "NEEDS_CONFIRM", "rate_limit_no_replay", "RATE_LIMITED", False),
                ("run-dedupe", "DELIVERY_UNKNOWN", "native_dedupe_unconfirmed", "", None),
                ("run-preboot", "DEFERRED_PRE_REBOOT", "", "", None),
                ("run-hold", "STOPPED", "user_hold_credits", "", None),
            ]:
                _write_json(sub_dir / slug / "sub-run.json", {
                    "id": slug, "state": st, "reason": rsn, "verdict": ver, "accepted": acc,
                    "access": "read-only", "requestedModel": "swe-2-max",
                    "createdAt": "2026-11-28 09:05:00 KST",
                })

            # 3. Codex rollout JSONL
            roll = codex_dir / "2026" / "11" / "rollout-2026-11-28T09-10-00-test.jsonl"
            roll.parent.mkdir(parents=True, exist_ok=True)
            roll.write_text("\n".join([
                json.dumps({"timestamp": "2026-11-28T00:10:00Z", "type": "session_meta", "payload": {"id": "c1", "model": "gpt-6.2-sol", "source": "exec"}}),
                json.dumps({"timestamp": "2026-11-28T00:10:01Z", "type": "turn_context", "payload": {"model": "gpt-6.2-sol", "sandbox_policy": {"type": "danger-full-access"}}}),
                json.dumps({"timestamp": "2026-11-28T00:10:02Z", "type": "event_msg", "payload": {"type": "task_started"}}),
                json.dumps({"timestamp": "2026-11-28T00:10:03Z", "type": "response_item", "payload": {"type": "function_call", "name": "apply_patch", "arguments": "Bearer TOPSECRET_JWT"}}),
                json.dumps({"timestamp": "2026-11-28T00:10:04Z", "type": "event_msg", "payload": {"type": "token_count", "info": {"total_token_usage": {"input_tokens": 2000, "cached_input_tokens": 1500, "output_tokens": 500, "total_tokens": 2500}}}}),
                json.dumps({"timestamp": "2026-11-28T00:11:02Z", "type": "event_msg", "payload": {"type": "task_complete", "duration_ms": 60000, "last_agent_message": "AIzaSySecretKey12345678"}}),
            ]) + "\n", encoding="utf-8")

            # 4. AGY transcript JSONL
            agy_log = agy_dir / "conv-1" / ".system_generated" / "logs" / "transcript.jsonl"
            agy_log.parent.mkdir(parents=True, exist_ok=True)
            agy_log.write_text("\n".join([
                json.dumps({"type": "SYSTEM_MESSAGE", "created_at": "2026-11-28T00:12:00Z", "content": "ghp_SecretToken9999999", "status": "DONE"}),
                json.dumps({"type": "PLANNER_RESPONSE", "created_at": "2026-11-28T00:13:00Z", "model": "gemini-4-hydrogen-xhigh",
                            "input_tokens": 4000, "output_tokens": 400, "cache_read_tokens": 2000, "status": "DONE",
                            "tool_calls": [{"name": "read_file", "arguments": {"Path": "x.py"}}]}),
            ]) + "\n", encoding="utf-8")

            obs = collect_multi_agent_telemetry(
                sub_runs_dir=sub_dir, dd_runs_dir=dd_dir, codex_dir=codex_dir, agy_dir=agy_dir,
            )
            self.assertEqual(len(obs), 7)
            joined = next(o for o in obs if o.source_kind == "devin_sub" and o.censor_kind == "none")
            self.assertEqual(joined.agent_id, "devin:swe-2-1-max")
            self.assertEqual(joined.exec_sec, 180.0)
            self.assertEqual(joined.queue_wait_sec, 60.0)
            self.assertEqual(joined.total_tokens, 1200)
            self.assertAlmostEqual(joined.cache_hit_pct or 0.0, 44.4, delta=0.5)
            self.assertTrue(joined.accepted)

            censors = {o.censor_kind for o in obs}
            self.assertEqual(censors, {"none", "rate_limit", "dedupe_unknown", "preboot", "infra_hold"})

            # Redaction guarantee: no secret substrings or raw prompts anywhere in serialized telemetry
            serialized = json.dumps([o.to_dict() for o in obs])
            for leak in ("sk-FAKE", "sk-SECRET", "TOP SECRET USER PROMPT", "TOPSECRET_JWT", "AIzaSy", "ghp_Secret"):
                self.assertNotIn(leak, serialized)

            # Summary + JSONL roundtrip + secret redaction on dirty JSONL load
            jsonl_p = root / "obs.jsonl"
            dirty = joined.to_dict()
            dirty["loadout_id"] = "sk-LeakInLoadout1234567"
            jsonl_p.write_text(json.dumps(dirty) + "\n", encoding="utf-8")
            loaded = load_observations_jsonl(jsonl_p)
            self.assertEqual(len(loaded), 1)
            self.assertEqual(loaded[0].loadout_id, "[REDACTED]")

            summary = summarize_observations(obs)
            self.assertEqual(summary["total"], 7)
            self.assertEqual(summary["censored"], 4)
            self.assertEqual(summary["uncensored"], 3)
            self.assertEqual(summary["accepted"], 3)
            self.assertIsNotNone(summary["dur_p50_sec"])
            self.assertIsNotNone(summary["dur_p90_sec"])
            self.assertIn("devin:swe-2-1-max", summary["by_agent"])
            self.assertIn("gpt-6.2-sol", summary["by_model"])


class CapabilityTests(unittest.TestCase):
    def test_censoring_separates_cooldown_and_sustain_from_attack(self) -> None:
        store = CapabilityStore(half_life_days=14.0, kappa=6.0)
        now = datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc)
        base_obs = [
            TelemetryObservation(
                source_kind="devin_sub", agent_id="devin:swe-2-1-max", model="swe-2-1-max",
                task_class="python_script_edit", access="edit", n_allowed_paths=2,
                state="DONE", accepted=True, censor_kind="none", exec_sec=120.0,
                steps=8, total_tokens=400_000, cache_hit_pct=75.0,
                observed_at_utc=(now - timedelta(minutes=10 - i)).isoformat(),
            )
            for i in range(4)
        ]
        store.fit_from_observations(base_obs, now_utc=now)
        before = store.get_profile("devin:swe-2-1-max", "python_script_edit")
        attack_before = before.stats["attack"]
        alpha_before, beta_before = before.alpha, before.beta
        sustain_before = before.stats["sustain"]

        for i in range(6):
            store.record_outcome(TelemetryObservation(
                source_kind="devin_sub", agent_id="devin:swe-2-1-max", model="swe-2-1-max",
                task_class="python_script_edit", access="edit", state="RATE_LIMITED",
                accepted=False, censor_kind="rate_limit",
                observed_at_utc=(now + timedelta(days=i + 1)).isoformat(),
            ))
        after = store.get_profile("devin:swe-2-1-max", "python_script_edit")
        self.assertEqual(after.stats["attack"], attack_before)
        self.assertEqual(after.alpha, alpha_before)
        self.assertEqual(after.beta, beta_before)
        self.assertGreater(after.cooldown_beta, before.cooldown_beta)
        self.assertLess(after.cooldown_survival_mean(), before.cooldown_survival_mean())
        self.assertLess(after.stats["sustain"], sustain_before)

    def test_time_decay_weights_recent_outcomes_higher(self) -> None:
        now = datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc)
        old_ts = (now - timedelta(days=42)).isoformat()  # 3 half-lives -> weight 0.125
        new_ts = (now - timedelta(hours=1)).isoformat()   # weight ~1.0
        obs = [
            TelemetryObservation(
                source_kind="devin_sub", agent_id="devin:m1", model="m1",
                task_class="python_script_edit", access="edit",
                state="FAILED", accepted=False, censor_kind="none", observed_at_utc=old_ts,
            )
            for _ in range(4)
        ] + [
            TelemetryObservation(
                source_kind="devin_sub", agent_id="devin:m1", model="m1",
                task_class="python_script_edit", access="edit",
                state="DONE", accepted=True, censor_kind="none", observed_at_utc=new_ts,
            )
            for _ in range(4)
        ]
        store = CapabilityStore(half_life_days=14.0)
        profs = store.fit_from_observations(obs, now_utc=now)
        p = profs["devin:m1"]
        self.assertGreater(p.posterior_accept_mean(), 0.70)
        self.assertGreater(p.stats["attack"], 70.0)

    def test_cold_start_fallback_and_atomic_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store_path = Path(td) / "nested" / "cap_store.json"
            store = CapabilityStore(store_path=store_path, half_life_days=14.0, kappa=6.0)
            now = datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc)
            obs = [
                TelemetryObservation(
                    source_kind="devin_sub", agent_id="devin:swe-2-1-max", model="swe-2-1-max",
                    task_class="python_script_edit", access="edit", n_allowed_paths=2,
                    state="DONE", accepted=True, censor_kind="none", exec_sec=100.0, steps=10,
                    total_tokens=250_000, cache_hit_pct=80.0, prior_support_used=True,
                    observed_at_utc=now.isoformat(),
                ),
                TelemetryObservation(
                    source_kind="devin_sub", agent_id="devin:swe-2-1-max", model="swe-2-1-max",
                    task_class="python_script_edit", access="edit", n_allowed_paths=2,
                    state="DONE", accepted=True, censor_kind="none", exec_sec=110.0, steps=10,
                    total_tokens=260_000, cache_hit_pct=82.0, prior_support_used=False,
                    observed_at_utc=(now + timedelta(minutes=1)).isoformat(),
                ),
            ]
            store.fit_from_observations(obs, now_utc=now + timedelta(minutes=2))
            store.save()
            self.assertTrue(store_path.is_file())

            reloaded = CapabilityStore(store_path=store_path, half_life_days=14.0, kappa=6.0)
            self.assertEqual(len(reloaded.all_profiles()), 2)

            # Fallback to global "all" for seen agent on unseen task_class
            fb_seen = reloaded.get_profile("devin:swe-2-1-max", "java_core_edit")
            self.assertEqual(fb_seen.task_class, "all")
            self.assertGreater(fb_seen.stats["attack"], 60.0)

            # Pooled cold-start prior for completely unseen agent
            fb_unseen = reloaded.get_profile("devin:brand-new", "java_core_edit")
            self.assertEqual(fb_unseen.agent_id, "devin:brand-new")
            self.assertEqual(fb_unseen.effective_n, 0.0)
            self.assertGreater(fb_unseen.posterior_accept_mean(), 0.5)

    def test_8_stat_ranking_and_synergy_defense(self) -> None:
        now = datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc)
        obs = []
        # Strong clean agent
        for i in range(6):
            obs.append(TelemetryObservation(
                source_kind="devin_sub", agent_id="devin:strong", model="strong",
                task_class="java_core_edit", access="edit", n_allowed_paths=2,
                state="DONE", accepted=True, censor_kind="none", exec_sec=90.0, steps=12,
                total_tokens=200_000, cache_hit_pct=85.0, prior_support_used=(i < 3),
                verifier_passed=True, observed_at_utc=(now + timedelta(minutes=i)).isoformat(),
            ))
        # Weak rate-limited + error-looping agent
        for i in range(4):
            obs.append(TelemetryObservation(
                source_kind="devin_sub", agent_id="devin:weak", model="weak",
                task_class="java_core_edit", access="edit", n_allowed_paths=6,
                state="FAILED", accepted=False, censor_kind="none", exec_sec=1800.0, steps=40,
                total_tokens=4_000_000, cache_hit_pct=15.0, hot_loop=True, error_loop=True,
                duplicate_reads=6, scope_drift_count=2, unread_token_burn=1_000_000,
                verifier_passed=False, observed_at_utc=(now + timedelta(minutes=i)).isoformat(),
            ))
        obs.append(TelemetryObservation(
            source_kind="devin_sub", agent_id="devin:weak", model="weak",
            task_class="java_core_edit", access="edit", state="RATE_LIMITED",
            accepted=None, censor_kind="rate_limit",
            observed_at_utc=(now + timedelta(minutes=10)).isoformat(),
        ))

        store = CapabilityStore()
        profs = store.fit_from_observations(obs, now_utc=now + timedelta(minutes=15))
        strong = profs["devin:strong"]
        weak = profs["devin:weak"]
        self.assertEqual(set(strong.stats.keys()), set(STAT_NAMES))
        for k in ("attack", "attack_speed", "burst", "defense", "recovery", "sustain"):
            self.assertGreater(strong.stats[k], weak.stats[k])
        self.assertGreater(strong.stats["synergy"], 50.0)

        task = TaskDescriptor.normalize({
            "title": "Fix core service",
            "access": "edit",
            "priority": "P0",
            "allowed_paths": ["main/java/com/example/lms/service/Core.java"],
        })
        ranked = store.rank_candidates(task, ["devin:weak", "devin:strong", "devin:unseen"])
        self.assertEqual([r["agent_id"] for r in ranked], ["devin:strong", "devin:unseen", "devin:weak"])


if __name__ == "__main__":
    unittest.main()
