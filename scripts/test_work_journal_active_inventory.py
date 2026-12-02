"""Recent/active journal inventory regressions; every fixture uses a temporary root."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(os.environ.get("WORK_JOURNAL_SCRIPT", Path(__file__).with_name("work_journal.py"))).resolve()
SPEC = importlib.util.spec_from_file_location("inventory_work_journal", SCRIPT)
WJ = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(WJ)


class WorkJournalActiveInventoryTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def journal(self, name, status="closed", updated="2026-01-01T00:00:00+00:00"):
        path = self.root / WJ.BASE / name / "journal.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({
            "schemaVersion": WJ.SCHEMA, "taskId": name, "agent": "fixture",
            "status": status, "result": None, "purpose": "synthetic inventory",
            "startedAtUtc": updated, "updatedAtUtc": updated,
            "events": [], "plannedScope": [],
        }), encoding="utf-8")
        return path

    def old_closed(self):
        for number in range(WJ.MAX_JOURNALS):
            self.journal(f"a-old-{number:04d}")

    def test_active_filter_precedes_result_cap(self):
        self.old_closed()
        self.journal("z-current", "in_progress", "2026-10-24T07:00:00+00:00")
        packet = WJ.list_journals(self.root, active_only=True)
        self.assertEqual(["z-current"], [row["taskId"] for row in packet["tasks"]])
        self.assertEqual("z-current", WJ.load(self.root, "z-current")[1]["taskId"])

    def test_recency_precedes_result_cap(self):
        self.old_closed()
        self.journal("z-current", "in_progress", "2026-10-24T07:00:00+00:00")
        rows = WJ.list_journals(self.root, active_only=False)["tasks"]
        self.assertEqual(WJ.MAX_JOURNALS, len(rows))
        self.assertEqual("z-current", rows[0]["taskId"])

    def test_recent_directory_sample_reports_incomplete_active_inventory(self):
        sampled = self.journal("sampled", "in_progress", "2026-10-24T07:00:00+00:00")
        outside = self.journal("outside", "in_progress", "2026-10-24T08:00:00+00:00")
        closed = self.journal("closed")
        for path, stamp in ((outside, 100), (sampled, 200), (closed, 300)):
            os.utime(path.parent, (stamp, stamp))

        selection = WJ.list_journals(self.root, active_only=True, recent_directory_limit=2)
        self.assertEqual(["sampled"], [row["taskId"] for row in selection["tasks"]])
        self.assertEqual(2, selection["discovery"]["scanned"])
        self.assertEqual("recent_sample", selection["discovery"]["coverage"])
        exact = WJ.list_journals(self.root, active_only=True)
        self.assertEqual(["outside", "sampled"], [row["taskId"] for row in exact["tasks"]])

    def test_many_active_journals_remain_bounded_and_recent(self):
        for number in range(WJ.MAX_JOURNALS + 1):
            self.journal(f"task-{number:04d}", "in_progress",
                         f"2026-10-24T07:{number // 60:02d}:{number % 60:02d}+00:00")
        rows = WJ.list_journals(self.root, active_only=True)["tasks"]
        self.assertEqual(WJ.MAX_JOURNALS, len(rows))
        self.assertEqual(f"task-{WJ.MAX_JOURNALS:04d}", rows[0]["taskId"])
        self.assertNotIn("task-0000", [row["taskId"] for row in rows])

    def test_invalid_records_cannot_consume_result_cap(self):
        for number in range(WJ.MAX_JOURNALS):
            path = self.journal(f"a-invalid-{number:04d}")
            path.write_text("{" if number % 2 else '{"schemaVersion":"unsupported"}',
                            encoding="utf-8")
        self.journal("z-valid", "in_progress")
        rows = WJ.list_journals(self.root, active_only=False)["tasks"]
        self.assertEqual(["z-valid"], [row["taskId"] for row in rows])

    def test_small_inventory_preserves_closed_and_active_semantics(self):
        self.journal("a-closed")
        self.journal("b-active", "in_progress", "2026-10-24T06:00:00+00:00")
        self.journal("c-newest", "in_progress", "2026-10-24T07:00:00+00:00")
        self.assertEqual(["c-newest", "b-active"],
                         [row["taskId"] for row in WJ.list_journals(self.root, True)["tasks"]])
        self.assertEqual(["c-newest", "b-active", "a-closed"],
                         [row["taskId"] for row in WJ.list_journals(self.root, False)["tasks"]])

    def test_public_cli_reports_active_task_without_mutating_journals(self):
        self.old_closed()
        self.journal("z-current", "in_progress", "2026-10-24T07:00:00+00:00")
        before = {p.relative_to(self.root).as_posix(): p.read_bytes()
                  for p in self.root.rglob("*") if p.is_file()}
        result = subprocess.run([sys.executable, "-B", str(SCRIPT), "list",
                                 "--root", str(self.root), "--active"],
                                capture_output=True, text=True, timeout=20)
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertEqual(["z-current"],
                         [row["taskId"] for row in json.loads(result.stdout)["tasks"]])
        after = {p.relative_to(self.root).as_posix(): p.read_bytes()
                 for p in self.root.rglob("*") if p.is_file()}
        self.assertEqual(before, after)


if __name__ == "__main__":
    unittest.main()
