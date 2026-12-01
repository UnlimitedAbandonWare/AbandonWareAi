#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Cycle test for the Devin stand-in admitter. No provider calls."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import agent_complement_admit as admit


class ComplementCycleTest(unittest.TestCase):
    def test_cycle_holds_devin_then_returns_one_at_a_time(self):
        report = admit.run_cycle()
        self.assertTrue(report["ok"], report["failed"])
        self.assertEqual(report["devinCallsDuringHold"], 0)
        self.assertEqual(report["final"]["solLive"], 2)
        self.assertEqual(report["final"]["allowedLive"], 2)
        self.assertEqual(report["final"]["devinLive"], 2)
        self.assertGreaterEqual(report["final"]["devinCalls"], 1)
        names = [step["name"] for step in report["steps"]]
        self.assertIn("handoff_sol", names)
        self.assertIn("collision", names)
        self.assertIn("early_return", names)
        self.assertIn("one_probe", names)

    def test_auth_account_scope_blocks_devin_until_cleared(self):
        state = admit.fresh_state()
        state, decision = admit.apply_event(state, {
            "type": "provider_limit",
            "kind": "auth",
            "accountScope": True,
            "runId": "auth-1",
            "now": "2026-11-29T00:00:00Z",
            "task": {"goal": "stop the 401", "files": ["scripts/agy_devin.py"], "difficulty": "low",
                     "progress": "stopped", "verify": "not_run", "open": ["classify"]},
        })
        self.assertEqual(decision["action"], "handoff_no_replay")
        self.assertFalse(decision["devinCall"])
        state, blocked = admit.apply_event(state, {
            "type": "return_probe", "now": "2026-11-29T03:00:00Z", "runId": "nope",
        })
        self.assertEqual(blocked["reason"], "auth_no_retry")
        self.assertFalse(blocked["devinCall"])
        state, cleared = admit.apply_event(state, {"type": "auth_cleared", "now": "2026-11-29T03:01:00Z"})
        self.assertEqual(cleared["action"], "auth_cleared")

    def test_secret_paths_are_dropped_not_copied(self):
        _state, decision = admit.apply_event(admit.fresh_state(), {
            "type": "provider_limit",
            "kind": "rate_limit",
            "runId": "sec-1",
            "retryAfterUtc": "2026-11-29T01:00:00Z",
            "now": "2026-11-29T00:00:00Z",
            "task": {"goal": "skip secrets", "files": [".env", "scripts/ok.py"], "difficulty": "low",
                     "progress": "x", "verify": "y", "open": ["z"]},
        })
        self.assertEqual(decision["pack"]["files"], ["scripts/ok.py"])
        self.assertEqual(decision["pack"]["redactedFiles"], 1)
        self.assertNotIn(".env", json.dumps(decision))

    def test_missing_retry_after_does_not_relaunch(self):
        state, decision = admit.apply_event(admit.fresh_state(), {
            "type": "provider_limit",
            "kind": "rate_limit",
            "runId": "no-until",
            "now": "2026-11-29T00:00:00Z",
            "task": {"goal": "wait for the provider time", "files": ["scripts/a.py"],
                     "difficulty": "low", "progress": "held", "verify": "not_run", "open": ["until"]},
        })
        self.assertEqual(decision["action"], "handoff")
        self.assertFalse(decision["devinCall"])
        _state, blocked = admit.apply_event(state, {
            "type": "return_probe", "now": "2026-11-29T06:00:00Z", "runId": "too-soon",
        })
        self.assertEqual(blocked["reason"], "retry_after_unstated")
        self.assertFalse(blocked["devinCall"])

    def test_record_is_idempotent_and_traces(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = admit.TraceStore(root)
            event = {
                "type": "provider_limit",
                "kind": "rate_limit",
                "runId": "same-run",
                "retryAfterUtc": "2099-01-01T00:00:00Z",
                "now": "2026-11-29T00:00:00Z",
                "task": {"goal": "once", "files": ["scripts/a.py"], "difficulty": "high",
                         "progress": "p", "verify": "v", "open": ["o"]},
            }
            first = store.update(event)
            second = store.update(event)
            self.assertEqual(first["action"], "handoff")
            self.assertEqual(second["action"], "duplicate_hold")
            lines = (root / "trace.jsonl").read_text(encoding="utf-8").strip().splitlines()
            self.assertEqual(len(lines), 2)
            self.assertEqual(json.loads(lines[0])["lane"], "sol")


if __name__ == "__main__":
    unittest.main()
