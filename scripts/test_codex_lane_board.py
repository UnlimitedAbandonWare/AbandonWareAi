"""Regression coverage for the installed lane board CLI."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone


HERE = Path(__file__).resolve().parent
BOARD = HERE / "codex_lane_board.py"
PLAN = "plan-board0001"
OLD = "2026-10-25T01:00:00+00:00"
NEW = "2026-10-25T02:00:00+00:00"
FIRST_CHAT = "01a1b1bc-aaaa-7aaa-aaaa-aaaaaaaaaaaa"
SECOND_CHAT = "01a1b1bc-bbbb-7bbb-bbbb-bbbbbbbbbbbb"


class LaneBoardTests(unittest.TestCase):
    def setUp(self):
        fixture = tempfile.TemporaryDirectory(prefix="board-fixture-")
        self.addCleanup(fixture.cleanup)
        self.root = Path(fixture.name)
        handoff = self.root / "data" / "agent-handoff"
        self.journals = handoff / "codex-autonomy"
        self.write_json(handoff / "parallel-lanes" / PLAN / "plan.json", {
            "schemaVersion": "awx.parallel-lane-plan.v1", "planId": PLAN,
            "lanes": [{"laneId": lane, "role": "OWNER"} for lane in ("A", "B")],
        })

    def write_json(self, path, value):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value, indent=2), encoding="utf-8")

    def journal(self, task, lane, stamp, status, agent="", chat="", events=(), plan=PLAN):
        path = self.journals / task / "journal.json"
        self.write_json(path, {
            "schemaVersion": "awx.work_journal.v1", "taskId": task,
            "status": status, "agent": agent, "updatedAtUtc": stamp,
            "purpose": f"[LANE: {plan}/{lane} of 2] {chat}", "events": list(events),
        })
        return path

    def run_result(self, task, code):
        self.write_json(self.journals / task / "cycle-01" / "run.json", {
            "exitCode": code, "commandId": f"{task}-test",
        })

    def board(self, *options):
        result = subprocess.run(
            [sys.executable, "-B", str(BOARD), "--root", str(self.root),
             "--plan", PLAN, *options],
            capture_output=True, text=True, encoding="utf-8", timeout=15,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def rows(self):
        doc = json.loads(self.board("--json"))
        self.assertEqual(doc["schemaVersion"], "awx.lane-board.v1")
        return doc["lanes"]

    def test_running_attempt_does_not_inherit_old_status_agent_or_passing_test(self):
        old = self.journal("old-closed", "A", OLD, "closed", "old-agent", FIRST_CHAT)
        current = self.journal("current-open", "A", NEW, "in_progress", "current-agent")
        self.run_result("old-closed", 0)
        os.utime(old, (1_900_000_000, 1_900_000_000))
        os.utime(current, (1_800_000_000, 1_800_000_000))

        row = self.rows()[0]
        self.assertEqual(
            (row["journalStatus"], row["agent"], row["chat"], row["lastTestResult"]),
            ("in_progress", "current-agent", "", ""),
        )
        self.assertEqual(row["taskIds"], ["current-open", "old-closed"])
        self.assertEqual(row["selectedTaskId"], "current-open")
        self.assertEqual(row["selectedJournalUpdatedAtUtc"], NEW)
        self.assertEqual(row["lastActivityUtc"],
                         datetime.fromtimestamp(1_800_000_000, timezone.utc).isoformat())

    def test_failed_test_is_kept_with_its_own_journal_and_chat(self):
        self.journal("old-pass", "A", OLD, "closed", "old-agent", SECOND_CHAT)
        self.run_result("old-pass", 0)
        self.journal("current-fail", "A", NEW, "in_progress", "current-agent", FIRST_CHAT)
        self.run_result("current-fail", 7)

        row = self.rows()[0]
        self.assertEqual(
            (row["journalStatus"], row["agent"], row["chat"], row["lastTestResult"]),
            ("in_progress", "current-agent", "01a1b1bc", "exit=7 current-fail-test"),
        )

    def test_unknown_does_not_inherit_old_agent_or_passing_test(self):
        self.journal("old-pass", "A", OLD, "closed", "old-agent", FIRST_CHAT)
        self.run_result("old-pass", 0)
        self.journal("current-unknown", "A", NEW, "unknown")
        self.run_result("current-unknown", "UNKNOWN")

        row, unassigned = self.rows()
        self.assertEqual((row["journalStatus"], row["agent"], row["chat"], row["lastTestResult"]),
                         ("unknown", "", "", "exit=UNKNOWN current-unknown-test"))
        self.assertEqual(unassigned["journalStatus"], "unassigned")
        self.assertIsNone(unassigned["selectedTaskId"])
        self.assertIsNone(unassigned["selectedJournalUpdatedAtUtc"])

    def test_same_chat_prefix_keeps_distinct_journal_provenance(self):
        self.journal("first-attempt", "A", NEW, "in_progress", chat=FIRST_CHAT)
        self.journal("second-attempt", "B", NEW, "in_progress", chat=SECOND_CHAT)
        first, second = self.rows()
        self.assertEqual(first["chat"], "01a1b1bc")
        self.assertEqual(second["chat"], first["chat"])
        self.assertEqual([first.get("selectedTaskId"), second.get("selectedTaskId")],
                         ["first-attempt", "second-attempt"])
        for row in (first, second):
            self.assertNotIn("threadId", row)
            self.assertNotIn("hostId", row)
        table = self.board()
        self.assertIn("selectedTaskId", table)
        self.assertIn("first-attempt", table)
        self.assertIn("second-attempt", table)

    def test_appended_marker_does_not_reassign_an_existing_journal(self):
        self.journal("other-plan", "A", NEW, "in_progress", plan="plan-other0001",
                     events=[{"text": f"[LANE: {PLAN}/B of 2]"}])
        first, second = self.rows()
        self.assertEqual(first["taskIds"], [])
        self.assertEqual(second["taskIds"], [])


if __name__ == "__main__":
    unittest.main()
