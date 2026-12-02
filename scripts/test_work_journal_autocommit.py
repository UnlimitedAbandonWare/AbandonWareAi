from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from git_auto_commit_policy import git_text, tool_json
from test_git_auto_commit_orchestrator import make_repo, seed, write
import work_journal as journal


class JournalAutoCommitTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.repo = make_repo(Path(temp.name) / "repo")
        self.path = "scripts/test_candidate.py"
        write(self.repo, self.path, "assert True\n")

    def open(self, task):
        journal.open_journal(self.repo, task, "codex-test", "Verify journal candidate", [self.path])

    def close(self, task, *flags, result="verified"):
        return tool_json(self.repo, "work_journal.py",
                         ["close", "--root", str(self.repo), "--task", task, "--result", result,
                          "--summary", "Fixture checked", "--no-status-doc", *flags], 100)

    def test_default_advisory_and_non_verified_close_do_not_commit(self):
        self.open("fixture-default")
        code, report = self.close("fixture-default")
        self.assertEqual(code, 0)
        self.assertEqual(report["commitAdvisory"]["paths"], [self.path])
        self.assertIn("scripts/git_auto_commit_orchestrator.py", report["commitAdvisory"]["command"])
        self.assertNotIn("autoCommit", report)
        self.open("fixture-partial")
        code, report = self.close("fixture-partial", "--auto-commit", result="partial")
        self.assertEqual(code, 0)
        self.assertNotIn("autoCommit", report)
        self.assertFalse(git_text(self.repo, "rev-parse", "--verify", "HEAD"))
        self.assertFalse((self.repo / "var/git-autocommit").exists())

    def test_verified_close_commits_and_idempotent_replay_does_not_repeat(self):
        self.open("fixture-commit")
        code, result = self.close("fixture-commit", "--auto-commit")
        self.assertEqual((code, result["autoCommit"]["outcome"]), (0, "committed"))
        sha = result["autoCommit"]["committed"]
        self.assertEqual(sha, git_text(self.repo, "rev-parse", "HEAD"))
        self.assertEqual(result["events"][-1]["text"], f"AUTO:committed={sha}")
        _, saved = journal.load(self.repo, "fixture-commit")
        self.assertEqual(saved["events"][-1]["commits"], [sha])
        code, replay = self.close("fixture-commit", "--auto-commit", "--idempotent")
        self.assertEqual((code, replay["alreadyClosed"], replay["events"]), (0, True, saved["events"]))

    def test_preview_and_daily_queue_preserve_head(self):
        for name, flag, reason in (("dry", "--commit-dry-run", "dry-run"),
                                   ("queue", "--queue-daily", "queued-daily")):
            with self.subTest(flag=flag):
                self.open(f"fixture-{name}")
                code, result = self.close(f"fixture-{name}", "--auto-commit", flag)
                self.assertEqual((code, result["events"][-1]["text"]), (0, f"AUTO:deferred={reason}"))
                queued = result["autoCommit"].get("queuedUnit")
                if name == "queue":
                    self.assertTrue((self.repo / queued).is_file())
                else:
                    self.assertIsNone(queued)
        self.assertFalse(git_text(self.repo, "rev-parse", "--verify", "HEAD"))

    def test_deletion_requires_explicit_commit_unit(self):
        head = seed(self.repo, [self.path])
        (self.repo / self.path).unlink()
        self.open("fixture-deletion")
        code, result = self.close("fixture-deletion", "--auto-commit")
        self.assertEqual((code, result["autoCommit"]["deferred"]), (0, "deletion-requires-explicit-unit"))
        self.assertEqual(git_text(self.repo, "rev-parse", "HEAD"), head)

    def test_passes_receipt_path_and_records_orchestrator_deferral(self):
        self.open("fixture-reuse")
        with patch("git_auto_commit_policy.tool_json",
                   return_value=(2, {"outcome": "deferred", "deferred": "index-lock"})) as run:
            report = journal.close_journal(self.repo, "fixture-reuse", "verified",
                                           "Fixture checked", touch_status=False, auto_commit=True,
                                           reuse_verify_receipt=Path("review.json"))
        self.assertEqual(run.call_args.args[2][-2:], ["--reuse-verify-receipt", "review.json"])
        self.assertEqual(report["events"][-1]["text"], "AUTO:deferred=index-lock")


if __name__ == "__main__":
    unittest.main()
