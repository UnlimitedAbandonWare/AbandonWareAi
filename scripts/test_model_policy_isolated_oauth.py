#!/usr/bin/env python3
"""Offline fixture for the chat-verify isolated OAuth gap. No network."""
from __future__ import annotations

import sys
import unittest
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import test_model_policy as pol  # noqa: E402

NOW = datetime(2026, 11, 25, 22, 0, tzinfo=pol.KST)
USAGE = str(ROOT / "var" / "grok-devin20" / "ct16-no-usage.jsonl")
POLICY = {
    "dateGate": {"apiFirstUntil": "2026-12-30", "afterMode": "dynamic"},
    "apiPrefixes": ["chatgpt-oauth:", "llmrouter.", "groq."],
    "neverSelect": [],
    "purposes": {
        "chat-verify": {"prefer": ["groq.fast", "llmrouter.gemini-cue",
                                   "chatgpt-oauth:gpt-6.2-sol"]},
        "local_fallback": {"prefer": []},
    },
}


def _row(row_id, provider, selectable=True):
    return {"id": row_id, "provider": provider, "modelId": row_id,
            "selectable": selectable, "status": "configured"}


def _resolve(catalog):
    return pol.resolve("chat-verify", catalog=catalog, policy=POLICY,
                       now=NOW, usage_log=USAGE)


def json_policy_oauth_first():
    policy = dict(POLICY)
    policy["purposes"] = {
        "chat-verify": {"prefer": ["chatgpt-oauth:gpt-6.2-sol", "groq.fast"]},
        "local_fallback": {"prefer": []},
    }
    return policy


class IsolatedOauthGapTest(unittest.TestCase):
    def test_missing_oauth_skips_groq(self):
        catalog = [_row("groq.fast", "groq"),
                   _row("llmrouter.gemini-cue", "gemini")]
        out = _resolve(catalog)
        self.assertIn("isolated_oauth_absent", str(out.get("reason")))
        self.assertNotIn("groq", str(out.get("selected") or "").lower())
        self.assertEqual("llmrouter.gemini-cue", out.get("selected"))

    def test_only_groq_selects_nothing(self):
        out = _resolve([_row("groq.fast", "groq")])
        self.assertIn("isolated_oauth_absent", str(out.get("reason")))
        self.assertNotIn("groq", str(out.get("selected") or "").lower())
        self.assertIsNone(out.get("selected"))

    def test_oauth_row_keeps_previous_selection(self):
        catalog = [
            _row("chatgpt-oauth:gpt-6.2-sol", "chatgpt-oauth", selectable=False),
            _row("groq.fast", "groq"),
        ]
        out = _resolve(catalog)
        self.assertEqual("groq.fast", out.get("selected"))
        self.assertNotIn("isolated_oauth_absent", str(out.get("reason") or ""))

    def test_selectable_oauth_row_stays_selected(self):
        catalog = [
            _row("chatgpt-oauth:gpt-6.2-sol", "chatgpt-oauth"),
            _row("groq.fast", "groq"),
        ]
        policy = json_policy_oauth_first()
        out = pol.resolve("chat-verify", catalog=catalog, policy=policy,
                          now=NOW, usage_log=USAGE)
        self.assertEqual("chatgpt-oauth:gpt-6.2-sol", out.get("selected"))
        self.assertNotIn("isolated_oauth_absent", str(out.get("reason") or ""))


if __name__ == "__main__":
    unittest.main()
