#!/usr/bin/env python3
"""Tests for scripts/grok_telegram_absorb.py."""

import unittest
import sys
import tempfile
import json
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import grok_telegram_absorb
import grokbot_account_hub as hub


class TestGrokTelegramAbsorb(unittest.TestCase):
    def test_sync_does_not_copy_or_overwrite_archive_memory(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "source" / "memory"
            target = root / "work" / "memory"
            source.mkdir(parents=True)
            target.mkdir(parents=True)
            (source / "shared_profile.md").write_bytes(b"synthetic stale memory")
            (source / "transcript.txt").write_bytes(b"synthetic transcript")
            (target / "shared_profile.md").write_bytes(b"locally curated")
            with patch.multiple(grok_telegram_absorb, SOURCE_ROOT=source.parent,
                                WORK_DIR=target.parent, GLOBAL_GROK=root / "grok"):
                report = grok_telegram_absorb.sync_grokbot_to_telegram()
            self.assertEqual(report["memory_copied"], 0)
            self.assertEqual((target / "shared_profile.md").read_bytes(), b"locally curated")
            self.assertFalse((target / "transcript.txt").exists())

    def test_portable_handoff_requires_exact_current_unexpired_task(self):
        with tempfile.TemporaryDirectory() as temp, redirect_stdout(StringIO()):
            path = Path(temp) / "account_slots.json"
            with patch.dict("os.environ", {"GROKBOT_ACCOUNT_SLOTS": str(path)}):
                self.assertEqual(grok_telegram_absorb.portable_handoff("synthetic task")["status"],
                                 "unavailable")
                self.assertFalse(path.exists())
                hub.main(["switch", "--slot", "5", "--task", "synthetic task", "--no-memsync"])
                hub.main(["checkpoint", "--task", "synthetic task", "--note", "private note"])
                report = grok_telegram_absorb.portable_handoff("synthetic task")
                self.assertEqual(report["status"], "ready")
                self.assertEqual(report["source"], "checkpoint")
                self.assertFalse(report["authority_transferred"])
                self.assertEqual(set(report), {"status", "task", "expires_at", "source",
                                               "authority_transferred"})
                self.assertEqual(grok_telegram_absorb.portable_handoff("different task")["status"],
                                 "unavailable")
                self.assertEqual(grok_telegram_absorb.portable_handoff("token=synthetic")["status"],
                                 "unavailable")
                with patch.object(hub, "_live_context", return_value=False):
                    self.assertEqual(grok_telegram_absorb.portable_handoff("synthetic task")["status"],
                                     "unavailable")
                state = json.loads(path.read_text(encoding="utf-8"))
                state["slots"]["slot5"]["switches"] += 1
                path.write_text(json.dumps(state), encoding="utf-8")
                self.assertEqual(grok_telegram_absorb.portable_handoff("synthetic task")["status"],
                                 "unavailable")

    def test_verify_absorption(self):
        report = grok_telegram_absorb.verify_absorption()
        self.assertTrue(report.get("all_pass"), f"Absorption check failed: {report}")
        self.assertTrue(report.get("work_agents_md"))
        self.assertGreaterEqual(report.get("work_skills_count", 0), 25)
        self.assertGreaterEqual(report.get("work_memory_count", 0), 3)


if __name__ == "__main__":
    unittest.main()
