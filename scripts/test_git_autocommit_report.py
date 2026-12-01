from pathlib import Path
import tempfile
import unittest

from git_autocommit_report import build_report, read_receipt, recent_receipts
from git_auto_commit_policy import write_json


class ReportTest(unittest.TestCase):
    def test_counts_and_baseline(self):
        baseline = {"gitState": {"head": "a"}, "trackedDirty": {"total": 18},
                    "publishReviewOriginCodexBranch": {"verdict": "BLOCKED", "detail": "omitted"}}
        receipts = [
            {"outcome": "committed", "paths": ["a.py", "b.py"], "verification": [{"exit": 0}]},
            {"outcome": "deferred", "deferred": "verification-failed", "verification": [{"exit": 9}]},
            {"outcome": "noop"},
        ]
        report = build_report(baseline, receipts, {"passed": 3}, {"outcome": "dry-run"})
        self.assertEqual(report["baseline"], {"trackedDirtyCount": 18, "head": "a", "publishReview": "BLOCKED"})
        self.assertEqual(report["unitVerification"], {"passed": 1, "total": 2})
        self.assertEqual(report["deferrals"], {"verification-failed": 1})
        self.assertEqual(report["committedPaths"], 2)

    def test_ignores_malformed_and_oversized_receipts(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            folder = repo / "var/git-autocommit/runs"
            write_json(folder / "valid.json", {"outcome": "plan"})
            (folder / "bad.json").write_text("[]", encoding="utf-8")
            (folder / "oversized.json").write_bytes(b" " * (1024 * 1024 + 1))
            self.assertEqual(recent_receipts(repo), [{"outcome": "plan"}])
            self.assertIsNone(read_receipt(folder / "missing.json"))


if __name__ == "__main__":
    unittest.main()
