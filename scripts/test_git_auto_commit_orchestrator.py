from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import git_auto_commit_orchestrator as orchestrator
from git_auto_commit_policy import git, git_text, tool_json

PASS = 'python -B -c "raise SystemExit(0)"'
FAIL = 'python -B -c "raise SystemExit(9)"'


def require_git(repo, *args):
    result = git(repo, *args)
    if result.returncode:
        raise AssertionError(f"fixture git {args[0]} failed ({result.returncode})")
    return result.stdout


def make_repo(repo, branch="codex/test-cycle"):
    repo.mkdir(parents=True, exist_ok=True)
    require_git(repo, "init", "-b", branch)
    return configure_fixture(repo)


def configure_fixture(repo):
    for key, value in (("demo1.gittest", "fixture"), ("user.name", "Synthetic fixture"),
                       ("user.email", "fixture@example.invalid"), ("core.hooksPath", ".githooks")):
        require_git(repo, "config", "--local", key, value)
    (repo / ".githooks").mkdir(exist_ok=True)
    hook = repo / ".githooks/pre-commit"
    hook.write_text("#!/bin/sh\nprintf 'ran\\n' >> .git/hook-evidence\n", encoding="ascii", newline="\n")
    hook.chmod(0o755)
    (repo / "scripts").mkdir(exist_ok=True)
    return repo


def write(repo, name, text):
    path = repo / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def invoke(repo, *paths, verify=PASS, more=(), task="fixture-auto"):
    argv = ["--repo", str(repo), "--task-id", task, "--agent", "codex-test", "--purpose",
            "Verify fixture unit", "--json"]
    for path in paths:
        argv.extend(("--path", path))
    if verify:
        argv.extend(("--verify-cmd", verify.replace("python", f'"{Path(sys.executable).as_posix()}"', 1)))
    return tool_json(repo, "git_auto_commit_orchestrator.py", [*argv, *more], 100)


def seed(repo, paths):
    msg = repo.parent / f"seed-{repo.name}.txt"
    msg.write_text("Fixture baseline\n\nReason: Isolated test\nVerify: Fixture setup\nConstraint: Local fixture\n",
                   encoding="utf-8")
    args = ["--repo", str(repo), "--message-file", str(msg), "--preserve-foreign-staged"]
    for path in paths:
        args.extend(("--path", path))
    code, result = tool_json(repo, "agent_git_vibe_commit.py", args, 80)
    if code or result.get("outcome") != "committed":
        raise AssertionError(f"fixture seed deferred: {result.get('deferred')}")
    return result["committed"]


class DailyJournalTest(unittest.TestCase):
    """Use the real local journal and receipt writer without touching a Git index."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = Path(self.tmp.name).resolve()
        self.task = "daily-auto-0123456789ab-1"
        self.sha = "a" * 40
        self.path = "scripts/example.py"

    def run_daily(self, *, fail_link=False, fail_final=False, missing_proof=False):
        def unit(repo, args, receipt):
            receipt.update(paths=[self.path], verificationCount=1,
                           verificationCompletedAtUtc="2026-12-21T00:00:00+00:00",
                           verification=[{"ordinal": 1, "exit": 0}])
            orchestrator.commit(repo, args, [self.path], "fixture", receipt)
            if missing_proof:
                receipt.pop("verificationCompletedAtUtc")

        def helper(repo, tool, argv, timeout):
            self.assertEqual(tool, "agent_git_vibe_commit.py")
            status = orchestrator.journal_note(repo, self.task, "fixture", commit=self.sha)
            return 0, {"outcome": "committed", "committed": self.sha, "journalNote": status}

        original = orchestrator.journal_note
        write = orchestrator.write_json

        def persist(path, data):
            if fail_final and "journalNoteVerification" in data:
                raise OSError("interrupted final save")
            write(path, data)

        def note(*args, **kwargs):
            return "failed:2" if fail_link and kwargs.get("ref") else original(*args, **kwargs)

        with (patch.object(orchestrator, "exact_root", return_value=True),
              patch.object(orchestrator.gate, "repo_allowed", return_value=True),
              patch.object(orchestrator, "Store"), patch.object(orchestrator, "run_unit", unit),
              patch.object(orchestrator, "tool_json", side_effect=helper) as call,
              patch.object(orchestrator, "journal_note", side_effect=note),
              patch.object(orchestrator, "write_json", side_effect=persist),
              patch.object(orchestrator, "emit", side_effect=lambda r, code: r)):
            result = orchestrator.main(["--repo", str(self.repo), "--agent", "daily-git-autocommit",
                                        "--task-id", self.task, "--auto-verify", "--path", self.path])
        saved = json.loads((self.repo / result["receipt"]).read_text(encoding="utf-8"))
        if fail_final:
            self.assertEqual(result["outcome"], "deferred")
        else:
            self.assertEqual(saved, result)
        return saved, call.call_count

    def test_daily_commit_links_persisted_receipt_once(self):
        import work_journal
        saved, calls = self.run_daily()
        self.assertEqual(calls, 1)
        self.assertEqual(saved["journalNote"], "ok")
        self.assertEqual(saved["journalNoteVerification"], "ok")
        _, journal = work_journal.load(self.repo, self.task)
        self.assertEqual(journal["status"], "closed")
        self.assertEqual(journal["plannedScope"], [self.path])
        links = [e for e in journal["events"] if saved["receipt"] in e["refs"]]
        self.assertEqual([e["commits"] for e in links], [[self.sha]])
        replay, calls = self.run_daily()
        self.assertEqual((replay["outcome"], calls), ("deferred", 0))

    def test_failed_final_save_keeps_recoverable_sha_on_disk(self):
        saved, calls = self.run_daily(fail_final=True)
        self.assertEqual((saved["committed"], calls), (self.sha, 1))
        self.assertEqual((saved["outcome"], saved["statusClass"]), ("deferred", "deferred_hold"))
        self.assertEqual(saved["deferred"], "commit-recorded-needs-reconciliation")

    def test_missing_link_proof_keeps_recoverable_sha_on_disk(self):
        saved, calls = self.run_daily(missing_proof=True)
        self.assertEqual((saved["committed"], calls), (self.sha, 1))
        self.assertEqual(saved["outcome"], "deferred")

    def test_failed_link_persists_original_sha_without_second_commit(self):
        saved, calls = self.run_daily(fail_link=True)
        self.assertEqual((saved["committed"], calls), (self.sha, 1))
        self.assertEqual(saved["journalNoteVerification"], "failed:2")
        self.assertEqual(saved["outcome"], "deferred")


class OrchestratorTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = make_repo(Path(self.tmp.name) / "repo")

    def test_audit_journal_failure_keeps_commit_and_original_verification_reference(self):
        sha = "a" * 40
        ref = f"var/git-autocommit/runs/{'b' * 32}.json"
        receipt = {"committed": sha, "receipt": ref, "verificationCount": 1,
                   "verificationCompletedAtUtc": "2026-12-21T00:00:00+00:00",
                   "verification": [{"ordinal": 1, "exit": 0}]}
        with patch.object(orchestrator, "journal_note", return_value="failed:2") as journal:
            orchestrator._link_verification_receipt(self.repo, "fixture-auto", receipt)
            journal.assert_called_once_with(self.repo, "fixture-auto",
                                            f"AUTO:verification-receipt committed={sha}",
                                            commit=sha, ref=ref)
        self.assertEqual(receipt["committed"], sha)
        self.assertEqual(receipt["journalNoteVerification"], "failed:2")
        failed_run = {**receipt, "verification": [{"ordinal": 1, "exit": 1}]}
        with patch.object(orchestrator, "journal_note") as journal:
            orchestrator._link_verification_receipt(self.repo, "fixture-auto", failed_run)
            journal.assert_not_called()

    def test_failed_verification_and_user_window(self):
        path = "scripts/normal.py"
        write(self.repo, path, "a = 1\n")
        code, payload = invoke(self.repo, path, verify=FAIL)
        self.assertEqual((code, payload["deferred"]), (2, "verification-failed"))
        self.assertEqual(payload["verification"][0]["exit"], 9)
        self.assertFalse(git_text(self.repo, "rev-parse", "--verify", "HEAD"))
        write(self.repo, "var/git-commit-window.flag", json.dumps({
            "openedAt": datetime.now(timezone.utc).isoformat(), "ttlMinutes": 5}))
        code, payload = invoke(self.repo, path)
        self.assertEqual((code, payload["deferred"]), (2, "user-commit-window-open"))

    def test_plan_and_dry_run_keep_head_unchanged(self):
        path = "scripts/normal.py"
        write(self.repo, path, "a = 1\n")
        plan = self.repo / "plan.json"
        plan.write_text(json.dumps({"paths": [path]}), encoding="utf-8")
        code, payload = invoke(self.repo, verify=FAIL, more=("--unit-plan", str(plan), "--dry-run"))
        self.assertEqual((code, payload["outcome"], payload["verification"]), (0, "plan", []))
        audit = json.loads((self.repo / payload["receipt"]).read_text(encoding="utf-8"))
        self.assertEqual(audit["postimages"], payload["postimages"])
        self.assertFalse(git_text(self.repo, "rev-parse", "--verify", "HEAD"))

    def test_staged_selected_and_inactive_hook_defer(self):
        path = "scripts/normal.py"
        write(self.repo, path, "a = 1\n")
        require_git(self.repo, "add", "--", path)
        code, payload = invoke(self.repo, path)
        self.assertEqual((code, payload["deferred"]), (2, "selected-staging-conflict"))
        write(self.repo, "scripts/owned.py", "a = 1\n")
        (self.repo / ".githooks/pre-commit").unlink()
        code, payload = invoke(self.repo, "scripts/owned.py")
        self.assertEqual((code, payload["deferred"]), (2, "commit-hook-inactive"))

    def test_verifier_cannot_change_verified_bytes(self):
        path = "scripts/normal.py"
        write(self.repo, path, "a = 1\n")
        verify = f'python -B -c "from pathlib import Path; Path(\'{path}\').write_text(\'a = 2\')"'
        code, payload = invoke(self.repo, path, verify=verify)
        self.assertEqual((code, payload["deferred"]), (2, "candidate-changed-after-verification"))
        self.assertFalse(git_text(self.repo, "rev-parse", "--verify", "HEAD"))

    def test_reuse_requires_fresh_complete_verification_of_current_bytes(self):
        path = "scripts/normal.py"
        write(self.repo, path, "a = 1\n")
        expected = {"branch": "codex/test-cycle", "headBefore": "", "paths": [path],
                    "postimages": orchestrator.postimages(self.repo, [path]),
                    "verificationContext": "fixed", "verificationCount": 1}
        candidate = {**expected, "schemaVersion": orchestrator.SCHEMA, "dryRun": False,
                     "verificationCompletedAtUtc": datetime.now(timezone.utc).isoformat(),
                     "verification": [{"ordinal": 1, "exit": 0}]}
        variants = (
            (True, {}),
            (False, {"postimages": {path: "0" * 64}}),
            (False, {"postimages": {path: None}}),
            (False, {"verificationCompletedAtUtc":
                     (datetime.now(timezone.utc) - timedelta(seconds=1801)).isoformat()}),
            (False, {"verification": [{"ordinal": 1, "exit": 9}]}),
            (False, {"verificationContext": "different"}),
        )
        for valid, changes in variants:
            with self.subTest(changes=changes):
                write(self.repo, "verify.json", json.dumps({**candidate, **changes}))
                result = dict(expected)
                self.assertEqual(orchestrator.reuse_verification(self.repo, Path("verify.json"), result), valid)
                if valid:
                    self.assertEqual(result["verification"], [{"ordinal": 1, "exit": 0, "elapsedMs": 0,
                                                               "reused": True}])
                    self.assertEqual(result["verificationCompletedAtUtc"], candidate["verificationCompletedAtUtc"])

    def test_index_wait_observes_release_and_preserves_held_lock(self):
        git_dir = self.repo / ".git"
        lock = git_dir / "index.lock"
        lock.write_bytes(b"fixture lock")
        with patch.object(orchestrator.time, "sleep", side_effect=lambda _: lock.unlink()) as sleeper:
            orchestrator.wait_for_index(git_dir, {})
        sleeper.assert_called_once()
        lock.write_bytes(b"fixture lock")
        with patch.object(orchestrator, "DEFAULT_LOCK_WAIT_MS", 1):
            with self.assertRaisesRegex(orchestrator.CycleError, "^index-lock$"):
                orchestrator.wait_for_index(git_dir, {})
        self.assertEqual(lock.read_bytes(), b"fixture lock")

    def test_noop_with_push_approved_branch_invokes_push_and_propagates_failure(self):
        path = "scripts/noop_push.py"
        write(self.repo, path, "a = 1\n")
        sha = seed(self.repo, [path])
        with patch.object(orchestrator, "tool_json", return_value=(2, {
            "outcome": "deferred", "statusClass": "publish_failed", "deferred": "remote-unreachable"
        })) as tool_mock:
            receipt = {"paths": [], "outcome": None}
            args = orchestrator.argparse.Namespace(
                path=[path], unit_plan=None, task_id="fixture-push", agent="codex-test",
                purpose="Publish pending", verify_cmd=[PASS], auto_verify=False,
                reuse_verify_receipt=None, experience_json=None, push_approved_branch=True,
                allow_clean_projection=True, verify_remote_api=True, dry_run=False, queue_daily=False,
            )
            with patch.object(orchestrator, "exact_root", return_value=True):
                with self.assertRaisesRegex(orchestrator.CycleError, "publish-remote-unreachable"):
                    orchestrator.run_unit(self.repo, args, receipt)
            self.assertEqual(receipt["outcome"], "noop")
            tool_mock.assert_called_once()
        self.assertEqual(git_text(self.repo, "rev-parse", "HEAD"), sha)

    def test_mixed_path_list_records_unchanged_skipped_paths(self):
        import work_journal

        clean_path = "scripts/clean_file.py"
        dirty_path = "scripts/dirty_file.py"
        write(self.repo, clean_path, "a = 1\n")
        seed(self.repo, [clean_path])
        write(self.repo, dirty_path, "b = 2\n")
        work_journal.open_journal(self.repo, "fixture-auto", "codex-test", "Bind verified fixture",
                                  [clean_path, dirty_path])
        code, payload = invoke(self.repo, clean_path, dirty_path)
        self.assertEqual((code, payload["outcome"]), (0, "committed"), payload)
        self.assertEqual(payload["paths"], [dirty_path])
        self.assertEqual(payload["unchangedSkippedPaths"], [clean_path])
        self.assertEqual(payload["journalNoteVerification"], "ok")
        _, journal = work_journal.load(self.repo, "fixture-auto", locked=False)
        audit_event = next(event for event in journal["events"]
                           if event["text"].startswith("AUTO:verification-receipt "))
        self.assertEqual(audit_event["refs"], [payload["receipt"]])
        self.assertEqual(audit_event["commits"], [payload["committed"]])
        audit = json.loads((self.repo / payload["receipt"]).read_text(encoding="utf-8"))
        for field in ("committed", "verification", "postimages", "verificationCompletedAtUtc"):
            self.assertEqual(audit[field], payload[field])

    def test_allow_verified_deletions_bypasses_bulk_area_quarantine_for_explicit_unit(self):
        del_paths = [f"scripts/obsolete_{i}.py" for i in range(16)]
        for p in del_paths:
            write(self.repo, p, "old = True\n")
        seed(self.repo, del_paths)
        for p in del_paths:
            (self.repo / p).unlink()
        code, payload = invoke(self.repo, del_paths[0])
        self.assertEqual((code, payload["deferred"]), (2, "bulk-deletion-area"))
        code2, payload2 = invoke(self.repo, del_paths[0], more=("--allow-verified-deletions",))
        self.assertEqual((code2, payload2["outcome"]), (0, "committed"), payload2)

    def test_ownerless_empty_index_lock_cannot_be_recovered_by_age(self):
        import os
        import time

        path = "scripts/owned.py"
        write(self.repo, path, "own = 1\n")
        head = seed(self.repo, [path])
        write(self.repo, path, "own = 2\n")
        directory = self.repo / ".git"
        old_index = (directory / "index").read_bytes()
        lock = directory / "index.lock"
        lock.write_bytes(b"")
        old = time.time() - 7 * 3600
        os.utime(lock, (old, old))
        code, receipt = invoke(self.repo, path)
        self.assertEqual((code, receipt["deferred"]), (2, "index-lock"))
        self.assertEqual(receipt["indexLockRecovery"], {
            "action": "preserved", "reason": "lock-owner-unproven",
        })
        self.assertEqual(lock.read_bytes(), b"")
        self.assertEqual((directory / "index").read_bytes(), old_index)
        self.assertEqual(git_text(self.repo, "rev-parse", "HEAD"), head)

    def test_stale_empty_index_lock_recovered_on_live_commit_and_preserved_on_dry_run_or_nonempty(self):
        import os
        import time

        foreign_path = "scripts/foreign_staged.py"
        owned_path = "scripts/owned_after_lock.py"
        write(self.repo, foreign_path, "foreign = 1\n")
        write(self.repo, owned_path, "owned = 1\n")
        seed(self.repo, [foreign_path, owned_path])

        write(self.repo, foreign_path, "foreign = 2\n")
        require_git(self.repo, "add", "--", foreign_path)
        before_foreign_staged = require_git(self.repo, "diff", "--cached", "--", foreign_path)
        write(self.repo, owned_path, "owned = 2\n")

        lock = self.repo / ".git/index.lock"
        lock.write_bytes(b"")
        stale_ts = time.time() - (7 * 3600)
        os.utime(lock, (stale_ts, stale_ts))

        dry_code, dry_payload = invoke(self.repo, owned_path, more=("--dry-run",))
        self.assertEqual((dry_code, dry_payload["deferred"]), (2, "index-lock"))
        self.assertTrue(lock.exists())
        self.assertEqual(int(lock.stat().st_mtime), int(stale_ts))

        lock.write_bytes(b"conditional-local-git:" + b"9" * 32)
        os.utime(lock, (stale_ts, stale_ts))
        marker_code, marker_payload = invoke(self.repo, owned_path)
        self.assertEqual((marker_code, marker_payload["deferred"]), (2, "index-lock"))
        self.assertTrue(lock.exists())

        lock.write_bytes(b"")
        fresh_ts = time.time()
        os.utime(lock, (fresh_ts, fresh_ts))
        fresh_code, fresh_payload = invoke(self.repo, owned_path)
        self.assertEqual((fresh_code, fresh_payload["deferred"]), (2, "index-lock"))
        self.assertTrue(lock.exists())

        os.utime(lock, (stale_ts, stale_ts))
        live_code, live_payload = invoke(self.repo, owned_path)
        self.assertEqual((live_code, live_payload["outcome"]), (0, "committed"), live_payload)
        self.assertFalse(lock.exists())
        self.assertEqual(live_payload["indexLockRecovery"]["action"], "moved")
        self.assertTrue(live_payload["indexLockRecovery"]["indexUnchanged"])
        archived = list((self.repo / "data/agent-handoff/stale-index-lock").glob("index.lock.bak-*"))
        self.assertEqual(len(archived), 1)
        self.assertEqual(archived[0].stat().st_size, 0)
        self.assertEqual(before_foreign_staged, require_git(self.repo, "diff", "--cached", "--", foreign_path))


if __name__ == "__main__":
    unittest.main()
