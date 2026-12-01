"""Unfinished peer discovery must not be crowded out by newer closed work."""
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

# [WHY 2026-10-25] `python -B -m unittest scripts.<name>` from the repo root
# [WHY 2026-10-25] loads this file as a namespace-package member, so scripts/
# [WHY 2026-10-25] never lands on sys.path; insert the script dir and repo root
# [WHY 2026-10-25] from __file__ so sibling and scripts.* imports resolve under
# [WHY 2026-10-25] every documented invocation (04a006d9 wave5 pattern).
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import codex_parallel_lib as lib


class ActiveDuplicateDiscoveryTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.now = datetime.now(timezone.utc)

    def journal(self, task, status="closed", age=0, purpose="[Contract: CURRENT-RESUME]",
                scope="scripts/owned.py"):
        stamp = self.now - timedelta(minutes=age)
        path = self.root / lib.JOURNAL_BASE / task / "journal.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({
            "schemaVersion": "awx.work_journal.v1", "taskId": task,
            "agent": "fixture", "purpose": purpose, "plannedScope": [scope],
            "status": status, "result": None, "startedAtUtc": stamp.isoformat(),
            "updatedAtUtc": stamp.isoformat(), "events": [],
        }), encoding="utf-8")
        os.utime(path, (stamp.timestamp(), stamp.timestamp()))

    def crowded_inventory(self):
        for number in range(512):
            self.journal(f"closed-{number:04d}")
        self.journal("unfinished-peer", status="in_progress", age=45)

    def test_unfinished_peer_survives_newer_closed_cap(self):
        self.crowded_inventory()
        before = {p: p.read_bytes() for p in self.root.glob(f"{lib.JOURNAL_BASE}/*/journal.json")}
        peers = lib.detect_duplicates(self.root, "contract:CURRENT-RESUME", ["scripts/owned.py"])
        self.assertEqual(["unfinished-peer"], [row["taskId"] for row in peers])
        self.assertFalse(peers[0]["live"])
        recent = list(lib.iter_journals(self.root))
        self.assertEqual(512, len(recent))
        self.assertNotIn("unfinished-peer", [row["taskId"] for row in recent])
        self.assertEqual(before, {p: p.read_bytes() for p in before})

    def test_public_preflight_reports_quiet_peer_instead_of_clear_owner(self):
        self.crowded_inventory()
        tool = Path(__file__).with_name("codex_parallel_preflight.py")
        result = subprocess.run([
            sys.executable, "-X", "utf8", "-B", str(tool), "--root", str(self.root),
            "--goal-key", "contract:CURRENT-RESUME", "--scope", "scripts/owned.py",
            "--agent", "fixture", "--json",
        ], capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        packet = json.loads(result.stdout)
        self.assertEqual("DUPLICATE_GOAL_QUIET", packet["verdict"])
        self.assertEqual(["unfinished-peer"], [row["taskId"] for row in packet["duplicates"]])

    def test_self_closed_other_goal_scope_and_peer_lane_remain_excluded(self):
        self.journal("self", "in_progress")
        self.journal("closed", "closed")
        self.journal("other-goal", "in_progress", purpose="[Contract: OTHER]")
        self.journal("other-scope", "in_progress", scope="scripts/other.py")
        self.journal("peer-lane", "in_progress",
                     purpose="[Contract: CURRENT-RESUME] [LANE: plan1/B]")
        peers = lib.detect_duplicates(self.root, "contract:CURRENT-RESUME", ["scripts/owned.py"],
                                      exclude_task="self", plan_id="plan1", lane_id="A")
        self.assertEqual([], peers)


if __name__ == "__main__":
    unittest.main()
