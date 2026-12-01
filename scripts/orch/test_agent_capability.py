#!/usr/bin/env python3
"""Offline unit tests for scripts/orch/agent_capability.py."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.orch.agent_capability import CapabilityStore  # noqa: E402
from scripts.orch.contracts import STAT_NAMES, TaskDescriptor, TelemetryObservation  # noqa: E402


def _obs(
    agent_id: str = "devin:swe-2-1-max",
    *,
    accepted: bool | None = True,
    censor_kind: str = "none",
    access: str = "edit",
    task_class: str = "python_script_edit",
    observed_at: datetime | None = None,
    **overrides,
) -> TelemetryObservation:
    values = {
        "source_kind": "devin_sub",
        "agent_id": agent_id,
        "model": agent_id.split(":", 1)[-1],
        "task_class": task_class,
        "access": access,
        "n_allowed_paths": 2,
        "state": "DONE" if accepted else ("RATE_LIMITED" if censor_kind == "rate_limit" else "FAILED"),
        "accepted": accepted,
        "censor_kind": censor_kind,
        "exec_sec": 120.0 if censor_kind == "none" else None,
        "steps": 8 if censor_kind == "none" else None,
        "total_tokens": 300_000 if censor_kind == "none" else None,
        "cache_hit_pct": 78.0 if censor_kind == "none" else None,
        "observed_at_utc": (observed_at or datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc)).isoformat(),
    }
    values.update(overrides)
    return TelemetryObservation(**values)


class AgentCapabilityTests(unittest.TestCase):
    def test_eight_stats_are_present_normalized_and_execution_based(self) -> None:
        now = datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc)
        observations = [
            _obs(observed_at=now + timedelta(minutes=i), verifier_passed=True)
            for i in range(3)
        ]
        store = CapabilityStore(half_life_days=14.0)
        profiles = store.fit_from_observations(observations, now_utc=now + timedelta(minutes=4))
        profile = profiles["devin:swe-2-1-max"]
        self.assertEqual(set(profile.stats), set(STAT_NAMES))
        for value in profile.stats.values():
            self.assertGreaterEqual(value, 0.0)
            self.assertLessEqual(value, 100.0)
        self.assertAlmostEqual(profile.effective_n, 3.0, delta=0.01)
        self.assertGreater(profile.posterior_accept_mean(), 0.75)
        self.assertGreater(profile.stats["attack"], 70.0)
        self.assertGreater(profile.stats["defense"], 60.0)

    def test_rate_limit_and_dedupe_update_cooldown_not_execution(self) -> None:
        now = datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc)
        store = CapabilityStore(half_life_days=14.0)
        store.record_outcome(_obs(observed_at=now), save=False)
        before = store.get_profile("devin:swe-2-1-max", "python_script_edit")
        before_attack = before.stats["attack"]
        before_defense = before.stats["defense"]
        before_posterior = before.posterior_accept_mean()
        before_sustain = before.stats["sustain"]
        before_cd_beta = before.cooldown_beta

        censored_kinds = []
        for index, kind in enumerate(("rate_limit", "dedupe_unknown"), start=1):
            store.record_outcome(_obs(
                accepted=False,
                censor_kind=kind,
                observed_at=now + timedelta(minutes=index),
                exec_sec=None,
                steps=None,
                total_tokens=None,
                cache_hit_pct=None,
            ), save=False)
            censored_kinds.append(kind)

        after = store.get_profile("devin:swe-2-1-max", "python_script_edit")
        self.assertEqual(censored_kinds, ["rate_limit", "dedupe_unknown"])
        self.assertEqual(after.alpha, before.alpha)
        self.assertEqual(after.beta, before.beta)
        self.assertEqual(after.stats["attack"], before_attack)
        self.assertEqual(after.stats["defense"], before_defense)
        self.assertAlmostEqual(after.posterior_accept_mean(), before_posterior)
        self.assertGreater(after.cooldown_beta, before_cd_beta)
        self.assertLess(after.cooldown_survival_mean(), before.cooldown_survival_mean())
        self.assertLess(after.stats["sustain"], before_sustain)

    def test_execution_failure_updates_beta_without_cooldown_failure(self) -> None:
        now = datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc)
        store = CapabilityStore(half_life_days=14.0)
        store.record_outcome(_obs(observed_at=now), save=False)
        before = store.get_profile("devin:swe-2-1-max", "python_script_edit")
        store.record_outcome(_obs(
            accepted=False,
            observed_at=now + timedelta(minutes=1),
            verifier_passed=False,
        ), save=False)
        after = store.get_profile("devin:swe-2-1-max", "python_script_edit")
        self.assertGreater(after.beta, before.beta)
        self.assertEqual(after.cooldown_beta, before.cooldown_beta)
        self.assertGreater(after.cooldown_alpha, before.cooldown_alpha)
        self.assertLess(after.stats["attack"], before.stats["attack"])
        self.assertLess(after.posterior_accept_mean(), before.posterior_accept_mean())

    def test_half_life_decay_weights_recent_outcomes_higher(self) -> None:
        now = datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc)
        old_ts = now - timedelta(days=42)
        new_ts = now - timedelta(hours=1)
        observations = [
            _obs(accepted=False, observed_at=old_ts + timedelta(minutes=i), verifier_passed=False)
            for i in range(4)
        ] + [
            _obs(accepted=True, observed_at=new_ts + timedelta(minutes=i), verifier_passed=True)
            for i in range(4)
        ]
        store = CapabilityStore(half_life_days=14.0)
        profile = store.fit_from_observations(observations, now_utc=now)["devin:swe-2-1-max"]
        self.assertGreater(profile.posterior_accept_mean(), 0.70)
        self.assertGreater(profile.stats["attack"], 70.0)

    def test_synergy_lift_tracks_support_and_cross_stage_verification(self) -> None:
        now = datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc)
        observations = []
        for index in range(2):
            observations.append(_obs(observed_at=now + timedelta(minutes=index), prior_support_used=True))
            observations.append(_obs(
                observed_at=now + timedelta(minutes=10 + index),
                verifier_passed=True,
            ))
        for index in range(2):
            observations.append(_obs(
                accepted=False,
                observed_at=now + timedelta(minutes=20 + index),
                verifier_passed=None,
                prior_support_used=False,
            ))
        store = CapabilityStore(half_life_days=14.0)
        profile = store.fit_from_observations(observations, now_utc=now + timedelta(minutes=30))["devin:swe-2-1-max"]
        self.assertGreater(profile.stats["synergy"], 60.0)

    def test_atomic_json_persistence_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            store_path = Path(tmpdir) / "nested" / "capability-store.json"
            store = CapabilityStore(store_path=store_path, half_life_days=14.0)
            now = datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc)
            profile = store.record_outcome(_obs(observed_at=now, prior_support_used=True), save=True)
            self.assertTrue(store_path.is_file())
            self.assertEqual(list(store_path.parent.glob("*.tmp")), [])
            payload = json.loads(store_path.read_text(encoding="utf-8"))
            self.assertEqual(payload["schema_version"], "awx.orch.dynamic-jev.v1")
            reloaded = CapabilityStore(store_path=store_path, half_life_days=14.0)
            restored = reloaded.get_profile("devin:swe-2-1-max", "python_script_edit")
            self.assertEqual(restored.stats, profile.stats)
            self.assertEqual(restored.alpha, profile.alpha)
            self.assertEqual(restored.cooldown_alpha, profile.cooldown_alpha)
            self.assertEqual(len(reloaded.all_profiles()), 2)

    def test_rank_candidates_prefers_clean_strong_agent(self) -> None:
        now = datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc)
        observations = []
        for index in range(5):
            observations.append(_obs(
                "devin:strong",
                observed_at=now + timedelta(minutes=index),
                prior_support_used=index < 2,
                verifier_passed=True,
            ))
        for index in range(4):
            observations.append(_obs(
                "devin:weak",
                accepted=False,
                observed_at=now + timedelta(minutes=index),
                exec_sec=1800.0,
                steps=40,
                total_tokens=4_000_000,
                cache_hit_pct=10.0,
                hot_loop=True,
                error_loop=True,
                duplicate_reads=6,
                scope_drift_count=2,
                unread_token_burn=1_000_000,
                verifier_passed=False,
            ))
        observations.append(_obs(
            "devin:weak",
            accepted=None,
            censor_kind="rate_limit",
            observed_at=now + timedelta(minutes=8),
            exec_sec=None,
            steps=None,
            total_tokens=None,
            cache_hit_pct=None,
        ))
        store = CapabilityStore(half_life_days=14.0)
        store.fit_from_observations(observations, now_utc=now + timedelta(minutes=10))
        task = TaskDescriptor.normalize({
            "title": "Fix orchestration script",
            "access": "edit",
            "priority": "P1",
            "allowed_paths": ["scripts/orch/agent_capability.py"],
        })
        ranked = store.rank_candidates(task, ["devin:weak", "devin:strong"])
        self.assertEqual(ranked[0]["agent_id"], "devin:strong")
        self.assertGreater(ranked[0]["score"], ranked[1]["score"])


if __name__ == "__main__":
    unittest.main()
