"""Regression tests for Agent Eye's live cooldown directive."""

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts.orch.eye.state_classifier import link_and_classify_workspace


_REROUTE = {
    "action": "REROUTE_ELIGIBLE_TO_SOL_NO_429_RETRY",
    "reason": "provider_rate_limit_active",
}


class EyeCooldownDirectiveTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.tools = self.root / "tools"
        self.cooldown = self.tools / "devin-dispatch" / "ratelimit-cooldown.json"
        self.cooldown.parent.mkdir(parents=True)
        fleet = self.root / "data" / "agent-handoff" / "devin-fleet"
        fleet.mkdir(parents=True)
        (fleet / "test.fleet-progress.json").write_text(
            json.dumps({"jobs": {
                "w-rate": {"state": "RATE_LIMITED", "reason": "rate_limit_no_replay"},
                "w-unknown": {"state": "DELIVERY_UNKNOWN", "reason": "native_start_unobserved"},
            }}),
            encoding="utf-8",
        )
        self.now = datetime.now(timezone.utc)

    def observe(self):
        linked = link_and_classify_workspace(
            repo_root=self.root, tools_root=self.tools, logical_entities=[],
            raw_processes={}, port_rows=[],
        )
        self.assertEqual(linked["canonicalStateCounts"]["RATE_LIMITED"], 1)
        self.assertIn(
            {"action": "RECONCILE_DELIVERY_UNKNOWN", "reason": "reconcile_exact_run_id_before_replacement"},
            linked["directives"],
        )
        return linked["directives"]

    def write_cooldown(self, **fields):
        self.cooldown.write_text(json.dumps({"scopeVersion": 1, **fields}), encoding="utf-8")

    def test_inactive_cooldown_keeps_history_without_reroute(self):
        self.write_cooldown(active=False, globalActive=False, account={"active": False})
        self.assertNotIn(_REROUTE, self.observe())

    def test_active_account_or_model_cooldown_emits_reroute(self):
        due = (self.now + timedelta(minutes=10)).isoformat()
        entry = {"active": True, "cooldownUntilUtc": due}
        for scope in ({"account": entry}, {"models": {"swe-2-1-max": entry}}):
            with self.subTest(scope=next(iter(scope))):
                self.write_cooldown(active=True, globalActive=True, cooldownUntilUtc=due, **scope)
                self.assertIn(_REROUTE, self.observe())

    def test_expired_cooldown_ignores_stale_active_flags(self):
        due = (self.now - timedelta(minutes=10)).isoformat()
        self.write_cooldown(
            active=True, globalActive=True, cooldownUntilUtc=due,
            account={"active": True, "cooldownUntilUtc": due},
        )
        self.assertNotIn(_REROUTE, self.observe())

    def test_missing_unreadable_or_malformed_cooldown_fails_closed(self):
        self.assertNotIn(_REROUTE, self.observe())
        self.cooldown.write_text("{invalid json", encoding="utf-8")
        self.assertNotIn(_REROUTE, self.observe())
        read_text = Path.read_text

        def fail_cooldown_read(path, *args, **kwargs):
            if path == self.cooldown:
                raise PermissionError
            return read_text(path, *args, **kwargs)

        with patch.object(Path, "read_text", fail_cooldown_read):
            self.assertNotIn(_REROUTE, self.observe())
