#!/usr/bin/env python3
"""Tests for the managed Devin model pin and unlimited-plan max-token guard.

Contract: PASTE_DEVIN_devin-swe2-max-token_20261111-0830.
- The runner retains its model snapshot for compatibility and force-passes
  the current managed model in both cmd_dispatch and cmd_auto.
- The brief guard flags foreign models, token thrift, and low output caps.
- When the legacy Windsurf rule cards are present, check their historical
  SWE-2-MAX, 262K context, and zero-omission contract independently.

Repo files are read-only here; dispatch subprocesses are fully mocked - no real
devin.exe, no locks touched, no network.
"""
from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts import devin_free_model_policy, devin_runner  # noqa: E402

RULE_DOC = ROOT / ".windsurf" / "rules" / "devin-swe2-max-token.md"
OPERATING = ROOT / ".windsurf" / "rules" / "devin-swe2-operating.md"


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8") if path.is_file() else ""


def _dry_submit(captured):
    """Fake _submit_dispatch that records the spawned command list."""
    def fake(cmd, *args, **kwargs):
        captured["cmd"] = list(cmd)
        proc = subprocess.CompletedProcess(cmd, 0, stdout='{"ok": true, "dryRun": true}', stderr="")
        return proc, {"ok": True, "dryRun": True}, "", 0
    return fake


@unittest.skipUnless(RULE_DOC.is_file() or OPERATING.is_file(),
                     "legacy Windsurf rule cards are absent from this checkout")
class RuleDocTests(unittest.TestCase):
    """D1: the always-on rule card exists and carries the pin contract."""

    def test_rule_doc_exists_and_pins_swe2_max(self):
        self.assertTrue(RULE_DOC.is_file(), "devin-swe2-max-token.md missing")
        self.assertIn("swe-2-max", read(RULE_DOC))

    def test_rule_doc_states_full_context(self):
        text = read(RULE_DOC)
        self.assertTrue("262K" in text or "262,144" in text or "262144" in text,
                        "rule doc must state the 262K context premise")

    def test_rule_doc_states_zero_omission(self):
        text = read(RULE_DOC)
        self.assertTrue("제로 생략" in text or "무생략" in text,
                        "rule doc must state the zero-omission output rule")

    def test_operating_card_points_to_rule(self):
        self.assertIn("swe-2-max", read(OPERATING),
                      "devin-swe2-operating.md must reference the swe-2-max pin")


class ModelPinTests(unittest.TestCase):
    """D3a: the compatibility snapshot and launch-time model follow policy."""

    def test_pinned_model_constant_matches_active_model(self):
        self.assertEqual(devin_runner.active_devin_model(), devin_runner.PINNED_DEVIN_MODEL)

    def test_active_model_tracks_promo_and_legacy_policy(self):
        legacy = ("swe-2-max", "swe-2-flash-max")
        self.assertEqual(legacy, devin_runner.LEGACY_DEVIN_MODELS)
        for model in ("swe-2-1-max", *legacy):
            with self.subTest(model=model), \
                 mock.patch.object(devin_free_model_policy, "managed_model_settings",
                                   return_value=(model, None)):
                self.assertEqual(model, devin_runner.active_devin_model())

    def test_dispatch_passes_model_flag(self):
        with tempfile.TemporaryDirectory() as td:
            brief = Path(td) / "PASTE_DEVIN_probe.txt"
            brief.write_text("probe brief", encoding="utf-8")
            fake_ps1 = Path(td) / "devin_dispatch.ps1"
            fake_ps1.write_text("# stub", encoding="utf-8")
            captured = {}
            expected = devin_runner.active_devin_model()
            with mock.patch.object(devin_runner, "DEFAULT_DISPATCH_PS1", fake_ps1), \
                 mock.patch.object(devin_runner, "PINNED_DEVIN_MODEL", "stale-model-snapshot"), \
                 mock.patch.object(devin_runner, "_submit_dispatch", _dry_submit(captured)), \
                 mock.patch.object(devin_runner, "check_channel_dedup", return_value=None):
                rc = devin_runner.main(["dispatch", str(brief), "--force", "--dry-run"])
            self.assertEqual(0, rc)
            cmd = captured["cmd"]
            self.assertEqual(1, cmd.count("-Model"))
            self.assertEqual(expected, cmd[cmd.index("-Model") + 1])

    def test_auto_passes_model_flag(self):
        with tempfile.TemporaryDirectory() as td:
            brief = Path(td) / "PASTE_DEVIN_probe.txt"
            brief.write_text("probe brief", encoding="utf-8")
            captured = {}
            expected = devin_runner.active_devin_model()
            with mock.patch.object(devin_runner, "resolve_brief", return_value=brief), \
                 mock.patch.object(devin_runner, "PINNED_DEVIN_MODEL", "stale-model-snapshot"), \
                 mock.patch.object(devin_runner, "cmd_reap", return_value=0), \
                 mock.patch.object(devin_runner, "wait_for_capacity",
                                   return_value=(True, {"ok": True, "attempts": 0})), \
                 mock.patch.object(devin_runner, "cmd_preflight", return_value=0), \
                 mock.patch.object(devin_runner, "wait_for_singleton",
                                   return_value=(True, {"state": "free"})), \
                 mock.patch.object(devin_runner, "_submit_dispatch", _dry_submit(captured)), \
                 mock.patch.object(devin_runner, "check_channel_dedup", return_value=None):
                rc = devin_runner.main(["auto", str(brief), "--dry-run"])
            self.assertEqual(0, rc)
            cmd = captured["cmd"]
            self.assertEqual(1, cmd.count("-Model"))
            self.assertEqual(expected, cmd[cmd.index("-Model") + 1])


class ModelTokenGuardTests(unittest.TestCase):
    """D3b: guard flags conflicts, stays quiet on clean/pinned briefs."""

    def test_clean_brief_passes(self):
        self.assertEqual([], devin_runner.model_token_guard(
            "수정 허용: scripts/foo.py\nfix files, verify with focused tests"))

    def test_foreign_model_flagged(self):
        active = devin_runner.active_devin_model()
        findings = devin_runner.model_token_guard("run it with --model swe-1-6-fast")
        self.assertEqual([f"model-override-requested:swe-1-6-fast (pinned={active})"], findings)

    def test_active_model_not_flagged(self):
        active = devin_runner.active_devin_model()
        self.assertEqual([], devin_runner.model_token_guard(f"--model {active} always"))

    def test_token_thrift_flagged(self):
        findings = devin_runner.model_token_guard("토큰 절약을 위해 짧게 답해")
        self.assertTrue(any(f.startswith("token-thrift-directive") for f in findings), findings)

    def test_low_output_cap_flagged(self):
        for cap in (1024, 8191):
            with self.subTest(cap=cap):
                findings = devin_runner.model_token_guard(f"cap answers: max_tokens: {cap}")
                self.assertEqual([f"token-cap-below-saturation:{cap} (min=8192)"], findings)

    def test_saturated_cap_not_flagged(self):
        self.assertEqual([], devin_runner.model_token_guard("max_tokens: 8192"))


if __name__ == "__main__":
    unittest.main()
