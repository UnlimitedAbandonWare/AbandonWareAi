"""Regression checks against temporary Git repositories and mocked GitHub I/O."""

import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import git_ship_reviewed_main as ship


class ReviewedMainTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="reviewed-main-")
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.git("init", "-q")
        self.git("config", "user.name", "Git Test")
        self.git("config", "user.email", "reviewed@example.invalid")
        self.git("remote", "add", "origin", "https://" + ship.candidate.TARGET)
        (self.root / "old.md").write_text("before", encoding="utf-8")
        self.git("add", "old.md")
        self.git("commit", "-qm", "Base")
        self.base = self.git("rev-parse", "HEAD")

    def git(self, *args):
        return ship.git(self.root, *args).decode("utf-8").strip()

    def test_status_preserves_refs_index_and_files_with_a_staged_move(self):
        self.git("mv", "old.md", "moved.md")
        (self.root / "new.md").write_text("new", encoding="utf-8")
        index = self.root / ".git/index"
        before = index.read_bytes(), self.git("show-ref")
        out = io.StringIO()
        with patch.object(ship, "ownership", return_value={"other.md"}), contextlib.redirect_stdout(out):
            self.assertEqual(ship.main(["--root", str(self.root)]), 0)
        self.assertIn("R. old.md -> moved.md [staged]", out.getvalue())
        self.assertIn("?? new.md", out.getvalue())
        self.assertEqual((index.read_bytes(), self.git("show-ref")), before)
        self.assertFalse((self.root / "var").exists())

    def test_status_distinguishes_staging_from_index_stat_refresh(self):
        index = self.root / ".git/index"
        before_index = index.read_bytes()
        before_staged = ship.git(self.root, "ls-files", "--stage", "-z")
        path = self.root / "old.md"
        stat = path.stat()
        os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns - 120_000_000_000))
        self.git("update-index", "--refresh")
        self.assertNotEqual(index.read_bytes(), before_index)
        self.assertEqual(ship.git(self.root, "ls-files", "--stage", "-z"), before_staged)
        self.assertEqual(self.git("diff", "--cached", "--name-only"), "")

        refreshed_index = index.read_bytes()
        out = io.StringIO()
        with patch.object(ship, "ownership", return_value=set()), contextlib.redirect_stdout(out):
            ship.print_status(self.root, online=False)
        self.assertIn("staged 0", out.getvalue())
        self.assertIn("Index entries SHA-256 ", out.getvalue())
        self.assertIn("Index file metadata can change independently of staging.", out.getvalue())
        self.assertEqual(index.read_bytes(), refreshed_index)

    def test_explicit_prepare_preserves_unrelated_staging_and_exact_bytes(self):
        (self.root / "foreign.md").write_text("staged work", encoding="utf-8")
        self.git("add", "foreign.md")
        content = b"approved\r\nexact\r\n"
        (self.root / "old.md").write_bytes(content)
        index = self.root / ".git/index"
        before = index.read_bytes()
        with (patch.object(ship, "remote_tip", return_value=self.base),
              patch.object(ship, "ownership", return_value={"elsewhere/active.md"}),
              contextlib.redirect_stdout(io.StringIO())):
            self.assertEqual(ship.main(["--root", str(self.root), "--prepare", "change",
                                        "--take", "old.md"]), 0)
        oid = self.git("rev-parse", "refs/publish-candidates/change")
        self.assertEqual(self.git("rev-list", "--parents", "-n", "1", oid), f"{oid} {self.base}")
        self.assertEqual(ship.git(self.root, "show", f"{oid}:old.md"), content)
        self.assertEqual(self.git("diff-tree", "--no-commit-id", "--name-only", "-r", oid), "old.md")
        self.assertEqual(index.read_bytes(), before)
        self.assertEqual(self.git("rev-parse", "HEAD"), self.base)

    def test_held_staged_and_local_paths_are_rejected(self):
        (self.root / "old.md").write_text("staged", encoding="utf-8")
        self.git("add", "old.md")
        with patch.object(ship, "ownership", return_value={"docs/owned"}):
            for path in ("old.md", "docs/owned/new.md"):
                with self.subTest(path=path), self.assertRaisesRegex(ship.GitError, "owner-held"):
                    ship.check_selection(self.root, [path])
            with self.assertRaisesRegex(ship.GitError, "separate-review"):
                ship.check_selection(self.root, ["scratch/notes.md"])
        (self.root / ".gitignore").write_text("/target/\n", encoding="utf-8")
        with self.assertRaisesRegex(ship.GitError, "ignored-by-repository"):
            ship.check_selection(self.root, ["target/run-info.txt"])

    def test_chat_export_is_blocked_before_preparing_or_reviewing_a_candidate(self):
        export = json.dumps([{"title": "Synthetic fixture", "mapping": {
            "example": {"message": {"author": {"name": None, "role": "user"}, "content": {"parts": ["fixture"]}}}
        }}])
        (self.root / "old.md").write_text(export, encoding="utf-8-sig")
        self.assertEqual(ship.path_class("docs/conversations.json"), "local-review")
        with self.assertRaisesRegex(ship.GitError, "selected-path-contains-private-data"):
            ship.capture_files(self.root, self.base, ["old.md"])
        self.git("add", "old.md")
        self.git("commit", "-qm", "Imported fixture")
        oid = self.git("rev-parse", "HEAD")
        with self.assertRaisesRegex(ship.GitError, "candidate-selected-path-contains-private-data"):
            ship.reviewed_delta(self.root, self.base, oid)

    def test_compare_omits_old_private_data_with_public_replacement(self):
        (self.root / "old.md").write_text(
            "# ChatGPT conversation export\n## User\nfixture question\n## Assistant\nfixture answer\n",
            encoding="utf-8",
        )
        self.git("add", "old.md")
        self.git("commit", "-qm", "Historical fixture")
        base = self.git("rev-parse", "HEAD")
        (self.root / "old.md").write_text("public replacement\n", encoding="utf-8")
        self.git("add", "old.md")
        self.git("commit", "-qm", "Reviewed replacement")
        oid = self.git("rev-parse", "HEAD")
        out = io.StringIO()
        with patch.object(ship, "reviewed_delta", return_value=["old.md"]), contextlib.redirect_stdout(out):
            ship.compare_candidate(self.root, base, oid)
        self.assertIn("Text preview withheld", out.getvalue())
        self.assertNotIn("fixture question", out.getvalue())

    def test_explicit_personal_identifier_is_blocked_but_public_contact_doc_is_allowed(self):
        self.assertTrue(ship.private_content(b"- SSN: 123-45-6789"))
        self.assertFalse(ship.private_content(b"Support: help@example.invalid\n## User\n## Assistant"))

    def test_imported_commit_message_with_personal_identifier_is_blocked(self):
        self.git("commit", "--allow-empty", "-qm", "Synthetic metadata", "-m", "- SSN: 123-45-6789")
        with self.assertRaisesRegex(ship.GitError, "candidate-commit-metadata-contains-private-data"):
            ship.reviewed_delta(self.root, self.base, self.git("rev-parse", "HEAD"))

    def test_compare_resume_and_history_bind_exact_candidate(self):
        (self.root / "old.md").write_text("after\n", encoding="utf-8")
        (self.root / "unselected.md").write_text("unselected content", encoding="utf-8")
        out = io.StringIO()
        with (patch.object(ship, "remote_tip", return_value=self.base) as remote,
              patch.object(ship, "ownership", return_value=set()), contextlib.redirect_stdout(out)):
            self.assertEqual(ship.main(["--root", str(self.root), "--prepare", "review", "--take", "old.md"]), 0)
            oid = self.git("rev-parse", "refs/publish-candidates/review")
            flags = ["--root", str(self.root), "--base", self.base]
            self.assertEqual(ship.main([*flags, "--compare-candidate", oid]), 0)
            self.assertEqual(ship.main([*flags, "--resume-candidate", oid]), 0)
            remote.return_value = oid
            self.assertEqual(ship.main([*flags, "--resume-candidate", oid]), 0)
            self.assertEqual(ship.main(["--root", str(self.root), "--history"]), 0)
        output = out.getvalue()
        self.assertIn("-before", output)
        self.assertIn("+after", output)
        self.assertNotIn("unselected", output)
        self.assertIn(f"Approval pending for {oid}", output)
        self.assertIn(f"| published-{oid} | published | {self.base} | {oid} | {oid}", output)
        self.assertEqual(self.git("rev-parse", "HEAD"), self.base)

    def test_compare_omits_secret_pattern_in_removed_line(self):
        before = b"Authorization: Bearer " + b"sk-" + b"A" * 25 + b"\n"
        (self.root / "old.md").write_bytes(before)
        self.git("add", "old.md")
        self.git("commit", "-qm", "Historical fixture")
        base = self.git("rev-parse", "HEAD")
        out = io.StringIO()
        with (patch.object(ship, "reviewed_delta", return_value=["old.md"]),
              contextlib.redirect_stdout(out)):
            ship.compare_candidate(self.root, base, "2" * 40)
        self.assertIn("Text preview withheld", out.getvalue())
        self.assertNotIn(before.decode().strip(), out.getvalue())

    def test_compare_checks_prior_size_before_generating_a_patch(self):
        (self.root / "old.md").write_bytes(b"x" * (ship.MAX_BYTES + 1))
        self.git("add", "old.md")
        self.git("commit", "-qm", "Oversized fixture")
        base = self.git("rev-parse", "HEAD")
        with (patch.object(ship, "reviewed_delta", return_value=["old.md"]),
              patch.object(ship, "git", side_effect=AssertionError("diff should not run")),
              contextlib.redirect_stdout(io.StringIO()) as out):
            ship.compare_candidate(self.root, base, "2" * 40)
        self.assertIn("Text preview withheld", out.getvalue())

    def test_menu_checks_status_before_accepting_only_exact_phrase(self):
        oid = "2" * 40
        answers = ["4", oid, self.base, f"PUBLISH {self.base}", "4", oid, self.base, f"PUBLISH {oid}", "0"]
        with (patch.object(ship, "print_status") as status, patch.object(ship, "compare_candidate") as compare,
              patch.object(ship, "publish") as publish, patch("builtins.input", side_effect=answers),
              contextlib.redirect_stdout(io.StringIO()) as out):
            ship.interactive_menu(self.root)
        status.assert_called_once_with(self.root, False)
        self.assertEqual(compare.call_count, 2)
        publish.assert_called_once_with(self.root, self.base, oid, oid)
        self.assertIn("Approval pending", out.getvalue())

    def test_menu_with_redirected_input_runs_only_status(self):
        with (patch.object(ship.sys.stdin, "isatty", return_value=False), patch.object(ship, "print_status") as status,
              patch.object(ship, "interactive_menu") as menu):
            self.assertEqual(ship.main(["--root", str(self.root), "--menu"]), 0)
        status.assert_called_once_with(self.root, False)
        menu.assert_not_called()

    def test_unapproved_or_stale_candidate_never_reaches_push(self):
        with (patch.object(ship, "remote_tip", return_value="3" * 40) as remote,
              patch.object(ship, "reviewed_delta") as scan, patch.object(ship, "run_git") as runner):
            with self.assertRaisesRegex(ship.GitError, "approval-required"):
                ship.publish(self.root, self.base, "2" * 40, "1" * 40)
            remote.assert_not_called()
            with self.assertRaisesRegex(ship.GitError, "remote-base-changed"):
                ship.publish(self.root, self.base, "2" * 40, "2" * 40)
            scan.assert_not_called()
            runner.assert_not_called()

    def test_approved_push_binds_base_and_candidate_and_checks_remote(self):
        oid = "2" * 40
        result = subprocess.CompletedProcess([], 0, b"", b"")
        with (patch.object(ship, "remote_tip", side_effect=[self.base, oid]) as remote,
              patch.object(ship, "require_active_hook") as hook,
              patch.object(ship, "reviewed_delta") as scan,
              patch.object(ship, "run_git", return_value=result) as runner,
              contextlib.redirect_stdout(io.StringIO())):
            ship.publish(self.root, self.base, oid, oid)
        scan.assert_called_once_with(self.root, self.base, oid)
        hook.assert_called_once_with(self.root)
        self.assertEqual(remote.call_count, 2)
        self.assertIn(f"publish.expectedRemoteOid={self.base}", runner.call_args.args)
        self.assertIn(f"{oid}:refs/heads/main", runner.call_args.args)
        self.assertFalse(any(arg.startswith("--force") for arg in runner.call_args.args[1:]))

    def test_git_transport_rejects_a_rewound_remote_before_transmission(self):
        remote = self.root / "bare.git"
        self.git("init", "--bare", str(remote))
        self.git("remote", "set-url", "origin", str(remote))
        older = self.base
        (self.root / "old.md").write_text("base newer than remote", encoding="utf-8")
        self.git("add", "old.md")
        self.git("commit", "-qm", "Reviewed base")
        base = self.git("rev-parse", "HEAD")
        self.git("push", "origin", f"{older}:refs/heads/main")

        hook_directory = self.root / ".githooks"
        hook_directory.mkdir()
        hook = hook_directory / "pre-push"
        hook.write_bytes(
            b"#!/bin/sh\nread local_ref local_sha remote_ref remote_sha\n"
            b'expected=$(git config --get publish.expectedRemoteOid)\n'
            b'if [ "$remote_sha" != "$expected" ]; then\n'
            b'  echo push-expected-remote-oid-mismatch >&2\n  exit 1\nfi\n'
        )
        hook.chmod(0o755)
        self.git("add", ".githooks/pre-push")
        self.git("commit", "-qm", "Candidate with fixture hook")
        oid = self.git("rev-parse", "HEAD")
        self.git("config", "core.hooksPath", ".githooks")

        with (patch.object(ship, "remote_tip", return_value=base),
              patch.object(ship, "reviewed_delta"),
              self.assertRaisesRegex(ship.GitError, "remote-base-changed")):
            ship.publish(self.root, base, oid, oid)

        self.assertEqual(self.git("--git-dir", str(remote), "rev-parse", "refs/heads/main"), older)

    def test_checked_in_guard_rejects_expected_base_mismatch(self):
        guard = Path(ship.review.__file__).resolve()
        env = ship.candidate.git_env()
        env.update(AWX_PUBLISH_APPROVED="1", GIT_CONFIG_COUNT="1",
                   GIT_CONFIG_KEY_0="publish.expectedRemoteOid", GIT_CONFIG_VALUE_0="1" * 40)
        payload = f"HEAD {self.base} refs/heads/main {self.base}\n".encode()
        result = subprocess.run(
            [sys.executable, "-B", str(guard), "--root", str(self.root), "--hook-stdin",
             "--remote", "origin", "--allow-ref", "refs/heads/main",
             "--allow-target", ship.candidate.TARGET, "--json"],
            cwd=self.root, env=env, input=payload, capture_output=True, timeout=60, check=False,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("push-expected-remote-oid-mismatch", json.loads(result.stdout)["reasons"])


if __name__ == "__main__":
    unittest.main()
