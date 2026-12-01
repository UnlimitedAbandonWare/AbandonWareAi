from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import git_backlog_triage as triage
from test_git_auto_commit_orchestrator import make_repo, write


class TriageTest(unittest.TestCase):
    def test_categorizes_foreign_staged_temp_and_bulk(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            write(repo, "scripts/local.py", "a=1")
            write(repo, "scripts/test_local.py", "a=1")
            rows = [{"path": f"docs/bulk/{n}.md", "status": " D", "deleted": True} for n in range(17)]
            rows += [{"path": path, "status": status, "deleted": False} for path, status in (
                ("scripts/foreign.py", " M"), ("scripts/local.py", " M"), ("scripts/test_local.py", " M"),
                ("run/output.py", " M"), ("scripts/staged.py", "M "), ("scripts/auth.json", " M"))]
            with (patch.object(triage, "exact_root", return_value=True),
                  patch.object(triage, "tracked_entries", return_value=rows),
                  patch.object(triage, "untracked_entries", return_value=([], {})),
                  patch.object(triage, "ownership", return_value=({"scripts/foreign.py"}, {}, 0))):
                report = triage.triage(repo)
            self.assertEqual(report["deferredBulkDelete"], 17)
            self.assertEqual(report["deferredForeignLease"], 1)
            self.assertEqual(report["excludedTempJunk"], 1)
            self.assertEqual(report["excludedProtected"], 1)
            self.assertEqual(report["deferredStagedOrUnmerged"], 1)
            self.assertEqual(report["safeUnits"][0]["paths"], ["scripts/local.py", "scripts/test_local.py"])
            self.assertTrue(report["safeUnits"][0]["verifyAvailable"])

    def test_bounded_windows_safe_walk(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = make_repo(Path(tmp) / "repo")
            write(repo, ".gitignore", "scripts/ignored.py\n")
            for name in ("scripts/untracked.py", "scripts/ignored.py", "scripts/build/out.py",
                         "scripts/.secrets/blocked.py", "docs/guide.md", "docs/denied/ref.md",
                         "UsersnninnAppDataLocalTemp-do-not-open/temp.py"):
                write(repo, name, "sample")
            original = triage.os.scandir

            def guarded(directory):
                if Path(directory).name == "denied":
                    raise PermissionError
                return original(directory)

            with patch.object(triage.os, "scandir", side_effect=guarded):
                visible, stats = triage.untracked_entries(repo)
            self.assertEqual([r["path"] for r in visible], ["docs/guide.md", "scripts/untracked.py"])
            self.assertEqual(stats["inaccessibleDirectories"], 1)
            with patch.object(triage, "MAX_SCANNED", 1):
                _, bounded = triage.untracked_entries(repo)
            self.assertTrue(bounded["truncated"])


if __name__ == "__main__":
    unittest.main()
