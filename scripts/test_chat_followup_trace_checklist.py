#!/usr/bin/env python3
"""test_chat_followup_trace_checklist.py -- Unit tests for scripts/chat_followup_trace_checklist.py."""
import json
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "chat_followup_trace_checklist.py"

EXPECTED_NAMES = [
    "isPriorWebEvidenceRequest",
    "resolveCharacterTurn",
    "effectiveSearchMode",
    "useRag",
    "priorEvidenceReused",
    "verificationStatus",
    "releaseStatus",
    "memorySaveAllowed",
]


def run_checklist():
    return subprocess.run(
        [sys.executable, "-B", str(SCRIPT)],
        capture_output=True, text=True,
        cwd=str(ROOT), timeout=30,
    )


class ChatFollowupTraceChecklistTest(unittest.TestCase):

    def test_exit_zero(self):
        proc = run_checklist()
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)

    def test_stdout_is_single_json_object(self):
        proc = run_checklist()
        payload = json.loads(proc.stdout)
        self.assertIsInstance(payload, dict)
        self.assertIsInstance(payload.get("checklist"), list)

    def test_checklist_names_in_order(self):
        proc = run_checklist()
        payload = json.loads(proc.stdout)
        names = [item["name"] for item in payload["checklist"]]
        self.assertEqual(names, EXPECTED_NAMES)

    def test_every_item_unchecked(self):
        proc = run_checklist()
        payload = json.loads(proc.stdout)
        for item in payload["checklist"]:
            self.assertIs(item["checked"], False, msg=item["name"])


if __name__ == "__main__":
    unittest.main()
