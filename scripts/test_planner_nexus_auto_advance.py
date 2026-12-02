#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unit tests for planner_nexus_auto_advance.py"""

import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time
import unittest

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import planner_nexus_auto_advance as pna


class TestPlannerNexusAutoAdvance(unittest.TestCase):
    def setUp(self):
        self.test_dir = tempfile.mkdtemp(prefix="test_pna_")
        self.orig_var = pna.VAR_DIR
        self.orig_data = pna.DATA_DIR
        self.orig_pending = pna.PENDING_FILE
        self.orig_hist = pna.HISTORY_FILE
        self.orig_channel = pna.CHANNEL_FILE

        pna.VAR_DIR = Path(self.test_dir) / "var" / "planner-nexus"
        pna.DATA_DIR = Path(self.test_dir) / "data" / "agent-handoff" / "planner-nexus"
        pna.PENDING_FILE = pna.VAR_DIR / "pending_phases.json"
        pna.HISTORY_FILE = pna.DATA_DIR / "phase_advance_history.jsonl"
        pna.CHANNEL_FILE = Path(self.test_dir) / "GROK_DOT_CHANNEL.md"

    def tearDown(self):
        pna.VAR_DIR = self.orig_var
        pna.DATA_DIR = self.orig_data
        pna.PENDING_FILE = self.orig_pending
        pna.HISTORY_FILE = self.orig_hist
        pna.CHANNEL_FILE = self.orig_channel
        shutil.rmtree(self.test_dir, ignore_errors=True)

    def test_register_and_pending_load(self):
        item = pna.register_phase_transition(
            topic="Test Task 1",
            phase1_summary="Phase 1 completed",
            phase2_plan="Phase 2 edge-case verification",
            target_agent="devin",
            timeout_sec=30,
        )
        self.assertEqual(item["status"], "WAITING_STEP2")
        self.assertEqual(item["topic"], "Test Task 1")

        pending = pna.load_pending()
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0]["topic"], "Test Task 1")

    def test_inactivity_timeout_auto_advance(self):
        # Register with 0s timeout so it qualifies immediately for auto-advance
        item = pna.register_phase_transition(
            topic="Timeout Task",
            phase1_summary="Bug fixed in phase 1",
            phase2_plan="Run smoke test in phase 2",
            target_agent="codex",
            timeout_sec=0,
        )
        time.sleep(0.05)

        events = pna.tick()
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["status"], "AUTO_ADVANCED")
        self.assertIn("Claimed Phase 2", events[0]["advance_reason"])

        # Pending should now be cleared
        pending = pna.load_pending()
        self.assertEqual(len(pending), 0)

    def test_cancel_on_user_input(self):
        item = pna.register_phase_transition(
            topic="Cancel Task",
            phase1_summary="Phase 1 done",
            phase2_plan="Phase 2 plan",
            target_agent="devin",
            timeout_sec=60,
        )
        ok = pna.cancel_phase_transition("Cancel Task", reason="User stopped next phase")
        self.assertTrue(ok)

        # Pending should be empty after cancel
        pending = pna.load_pending()
        self.assertEqual(len(pending), 0)


if __name__ == "__main__":
    unittest.main()
