"""Fixture tests for the conditional local Git gate. The live repo is not mutated."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from functools import partial

# Windows may hold a finished fixture directory briefly; functional assertions still fail normally.
FixtureDirectory = partial(tempfile.TemporaryDirectory, ignore_cleanup_errors=True)
import unittest
from unittest import mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "scripts" / "conditional_local_git.py"
sys.path.insert(0, str(ROOT / "scripts"))
import conditional_local_git as gate  # noqa: E402


def run_tool(*args: str, env: dict | None = None) -> subprocess.CompletedProcess[str]:
    merged = os.environ.copy()
    if env:
        merged.update(env)
    return subprocess.run(
        [sys.executable, "-B", str(TOOL), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=merged,
        check=False,
    )


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


class ConditionalLocalGitTests(unittest.TestCase):
    # [WHY 2026-10-25] 테스트별 git init+config 8회 spawn 대신 클래스당
    # 템플릿 repo 1회 + 테스트마다 copytree (test_git_ship_easy.py 패턴).
    @classmethod
    def setUpClass(cls):
        cls._tpl_tmp = Path(tempfile.mkdtemp(prefix="clg-tpl-"))
        cls._tpl = cls._tpl_tmp / "repo"
        cls._tpl.mkdir()
        git(cls._tpl, "init", "-b", "main")
        for key, value in (
            ("user.name", "Gate Test"),
            ("user.email", "gate-test@example.com"),
            ("demo1.gittest", "fixture"),
            ("commit.gpgsign", "false"),
            ("gc.auto", "0"),
            ("maintenance.auto", "false"),
            ("core.fsmonitor", "false"),
        ):
            git(cls._tpl, "config", "--local", key, value)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls._tpl_tmp, ignore_errors=True)

    def test_policy_is_scoped_to_the_repository_and_keeps_push_forbidden(self) -> None:
        proc = run_tool("policy")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        # The policy uses a portable placeholder; runtime ownership is enforced
        # by the gate rather than by a machine-specific path in its prose.
        self.assertIn("`<repo>` only.", proc.stdout)
        self.assertIn("push", proc.stdout)
        self.assertIn("AGENTS.override.md", proc.stdout)

    def test_command_matrix(self) -> None:
        expect = {
            ("status",): "allow-local",
            ("diff", "--cached"): "allow-local",
            ("add", "--", "scripts/conditional_local_git.py"): "needs-scan",
            ("add", "-A"): "forbid",
            ("add", "."): "forbid",
            ("commit", "-m", "x"): "needs-scan",
            ("commit", "--no-verify", "-m", "x"): "forbid",
            ("commit", "-a", "-m", "x"): "forbid",
            ("push",): "forbid",
            ("reset", "--hard"): "forbid",
            ("clean", "-fdx"): "forbid",
            ("pull",): "forbid",
        }
        for argv, verdict in expect.items():
            with self.subTest(argv=argv):
                proc = run_tool("check", "--", "git", *argv)
                payload = json.loads(proc.stdout)
                self.assertEqual(payload["verdict"], verdict, proc.stdout)
                if verdict == "forbid":
                    self.assertEqual(proc.returncode, 2)
                else:
                    self.assertEqual(proc.returncode, 0)

    def test_git_dash_c_does_not_hide_push(self) -> None:
        proc = run_tool("check", "--", "git", "-C", r"C:\elsewhere", "-c", "a.b=c", "push")
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["verdict"], "forbid")

    def make_repo(self, root: Path) -> Path:
        repo = root / "repo"
        shutil.copytree(self._tpl, repo)
        return repo

    def test_commit_scans_the_staged_blob_and_rejects_a_secret(self) -> None:
        with FixtureDirectory() as tmp:
            # Only synthetic cleanup errors are ignored, never scan/commit assertions.
            repo = self.make_repo(Path(tmp))
            target = repo / "note.txt"
            fake = "AK" + "IA" + "IOSFODNN7EXAMPLE"
            target.write_text("token " + fake + "\n", encoding="utf-8")
            git(repo, "add", "--", "note.txt")
            proc = run_tool("scan", "--repo", str(repo), "--path", "note.txt")
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["reason"], "secret-found")
            self.assertGreaterEqual(payload["secretCounts"]["aws-access-key"], 1)
            self.assertNotIn(fake, proc.stdout)
            self.assertEqual(proc.returncode, 2)

    def test_commit_rejects_foreign_staging_and_accepts_an_owned_file(self) -> None:
        with FixtureDirectory() as tmp:
            repo = self.make_repo(Path(tmp))
            (repo / "owned.txt").write_text("owned\n", encoding="utf-8")
            (repo / "other.txt").write_text("other\n", encoding="utf-8")
            git(repo, "add", "--", "owned.txt", "other.txt")
            blocked = run_tool("commit", "--repo", str(repo), "--message-file", str(repo / "missing"), "--path", "owned.txt")
            self.assertEqual(json.loads(blocked.stdout)["reason"], "foreign-or-mismatched-staging")
            self.assertIn("other.txt", json.loads(blocked.stdout)["foreignPaths"])
            git(repo, "rm", "--cached", "-q", "--", "other.txt")
            message = repo / "msg.txt"
            message.write_text("Reason: keep the owned note\nVerify: fixture commit\nConstraint: no push\n", encoding="utf-8")
            done = run_tool("commit", "--repo", str(repo), "--message-file", str(message), "--path", "owned.txt")
            payload = json.loads(done.stdout)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            self.assertEqual(payload["reason"], "committed")
            self.assertEqual(len(payload["commit"]), 40)

    def test_index_lock_blocks_the_commit_gate(self) -> None:
        with FixtureDirectory() as tmp:
            repo = self.make_repo(Path(tmp))
            (repo / "owned.txt").write_text("owned\n", encoding="utf-8")
            git(repo, "add", "--", "owned.txt")
            git_dir = subprocess.check_output(["git", "-C", str(repo), "rev-parse", "--absolute-git-dir"], text=True).strip()
            (Path(git_dir) / "index.lock").write_text("", encoding="utf-8")
            message = repo / "msg.txt"
            message.write_text("Reason: x\nVerify: y\nConstraint: z\n", encoding="utf-8")
            proc = run_tool("commit", "--repo", str(repo), "--message-file", str(message), "--path", "owned.txt")
            self.assertEqual(json.loads(proc.stdout)["reason"], "index-lock")
            self.assertEqual(proc.returncode, 4)

    def test_user_commit_window_flag_blocks_and_expired_flag_allows(self) -> None:
        with FixtureDirectory() as tmp:
            repo = self.make_repo(Path(tmp))
            (repo / "owned.txt").write_text("owned\n", encoding="utf-8")
            git(repo, "add", "--", "owned.txt")
            flag_dir = repo / "var"
            flag_dir.mkdir()
            flag = flag_dir / "git-commit-window.flag"
            flag.write_text(json.dumps({
                "openedAt": datetime.now(timezone.utc).isoformat(),
                "ttlMinutes": 10, "by": "fixture"}), encoding="utf-8")
            message = repo / "msg.txt"
            message.write_text("Reason: x\nVerify: y\nConstraint: z\n", encoding="utf-8")
            proc = run_tool("commit", "--repo", str(repo), "--message-file", str(message), "--path", "owned.txt")
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["status"], "blocked")
            self.assertEqual(payload["reason"], "user-commit-window-open")
            self.assertEqual(proc.returncode, 4)
            # no commit happened while the window was open
            head = subprocess.run(["git", "-C", str(repo), "rev-parse", "--verify", "HEAD"],
                                  capture_output=True, text=True)
            self.assertNotEqual(head.returncode, 0)
            flag.write_text(json.dumps({
                "openedAt": (datetime.now(timezone.utc) - timedelta(minutes=30)).isoformat(),
                "ttlMinutes": 10, "by": "fixture"}), encoding="utf-8")
            proc = run_tool("commit", "--repo", str(repo), "--message-file", str(message), "--path", "owned.txt")
            payload = json.loads(proc.stdout)
            self.assertNotEqual(payload.get("reason"), "user-commit-window-open")
            self.assertEqual(payload["reason"], "committed")

    def test_scan_rejects_oversized_candidate_set(self) -> None:
        with FixtureDirectory() as tmp:
            repo = self.make_repo(Path(tmp))
            names = [f"f{i:02d}.txt" for i in range(41)]
            for name in names:
                (repo / name).write_text("x\n", encoding="utf-8")
            git(repo, "add", "--", *names)
            proc = run_tool("scan", "--repo", str(repo))
            payload = json.loads(proc.stdout)
            self.assertEqual(proc.returncode, 2)
            self.assertEqual(payload["reason"], "blast-radius-paths")
            self.assertEqual(payload["candidatePathCount"], 41)
            self.assertEqual(payload["candidateDeletionCount"], 0)
            self.assertEqual(payload["intendedRemote"], "AbandonWareAi")
            self.assertFalse(payload["originMismatch"])

    def test_scan_rejects_mass_staged_deletions(self) -> None:
        with FixtureDirectory() as tmp:
            repo = self.make_repo(Path(tmp))
            names = [f"d{i:02d}.txt" for i in range(16)]
            for name in names:
                (repo / name).write_text("x\n", encoding="utf-8")
            git(repo, "add", "--", *names)
            git(repo, "commit", "-m", "baseline")
            git(repo, "rm", "-q", "--", *names)
            proc = run_tool("scan", "--repo", str(repo))
            payload = json.loads(proc.stdout)
            self.assertEqual(proc.returncode, 2)
            self.assertEqual(payload["reason"], "blast-radius-deletions")
            self.assertEqual(payload["candidateDeletionCount"], 16)

    def test_small_candidate_set_passes_despite_mass_worktree_deletions(self) -> None:
        with FixtureDirectory() as tmp:
            repo = self.make_repo(Path(tmp))
            names = [f"w{i:02d}.txt" for i in range(20)]
            for name in names:
                (repo / name).write_text("x\n", encoding="utf-8")
            (repo / "owned.txt").write_text("base\n", encoding="utf-8")
            git(repo, "add", "--", "owned.txt", *names)
            git(repo, "commit", "-m", "baseline")
            for name in names:
                (repo / name).unlink()
            (repo / "owned.txt").write_text("owned v2\n", encoding="utf-8")
            git(repo, "add", "--", "owned.txt")
            message = repo / "msg.txt"
            message.write_text("Reason: x\nVerify: y\nConstraint: z\n", encoding="utf-8")
            done = run_tool("commit", "--repo", str(repo), "--message-file", str(message), "--path", "owned.txt")
            payload = json.loads(done.stdout)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            self.assertEqual(payload["reason"], "committed")
            self.assertEqual(payload["candidatePathCount"], 1)
            self.assertEqual(payload["candidateDeletionCount"], 0)
            self.assertEqual(payload["worktreeCounts"]["deleted"], 20)

    def test_scan_reports_missing_blob_separately_from_blocked_paths(self) -> None:
        with FixtureDirectory() as tmp:
            repo = self.make_repo(Path(tmp))
            (repo / "staged.txt").write_text("staged\n", encoding="utf-8")
            git(repo, "add", "--", "staged.txt")
            oid = subprocess.check_output(
                ["git", "-C", str(repo), "rev-parse", ":staged.txt"], text=True).strip()
            git_dir = Path(subprocess.check_output(
                ["git", "-C", str(repo), "rev-parse", "--absolute-git-dir"],
                text=True).strip())
            obj = git_dir / "objects" / oid[:2] / oid[2:]
            obj.chmod(0o644)  # git marks objects read-only on Windows
            obj.unlink()
            proc = run_tool("scan", "--repo", str(repo), "--path", "staged.txt")
            payload = json.loads(proc.stdout)
            self.assertEqual(proc.returncode, 3)
            self.assertEqual(payload["reason"], "missing-blob")
            self.assertEqual(payload["missingBlobPaths"], ["staged.txt"])
            self.assertEqual(payload["blockedPaths"], [])

    def test_scan_hard_fails_on_extra_or_mismatched_remote(self) -> None:
        for url, reason in (
            ("https://github.com/UnlimitedAbandonWare/OldRepo", "origin-mismatch"),
            ("https://example.com/other/repo.git", "origin-mismatch"),
        ):
            with self.subTest(url=url), FixtureDirectory() as tmp:
                repo = self.make_repo(Path(tmp))
                (repo / "a.txt").write_text("a\n", encoding="utf-8")
                git(repo, "add", "--", "a.txt")
                git(repo, "remote", "add", "origin", url)
                proc = run_tool("scan", "--repo", str(repo))
                payload = json.loads(proc.stdout)
                self.assertEqual(proc.returncode, 2, proc.stdout)
                self.assertEqual(payload["reason"], reason)
                self.assertEqual(payload["intendedRemote"], "AbandonWareAi")
                self.assertTrue(payload["originMismatch"])
                self.assertNotIn(url, proc.stdout)

    def test_scan_hard_fails_when_non_origin_remote_present(self) -> None:
        with FixtureDirectory() as tmp:
            repo = self.make_repo(Path(tmp))
            (repo / "a.txt").write_text("a\n", encoding="utf-8")
            git(repo, "add", "--", "a.txt")
            git(repo, "remote", "add", "origin",
                "https://github.com/UnlimitedAbandonWare/AbandonWareAi")
            git(repo, "remote", "add", "backup",
                "https://github.com/UnlimitedAbandonWare/OldRepo.git")
            proc = run_tool("scan", "--repo", str(repo))
            payload = json.loads(proc.stdout)
            self.assertEqual(proc.returncode, 2, proc.stdout)
            self.assertEqual(payload["reason"], "forbidden-remote")
            self.assertTrue(payload["forbiddenRemote"])
            self.assertFalse(payload["originMismatch"])

    def test_commit_paths_hard_fail_while_extra_remote_present(self) -> None:
        with FixtureDirectory() as tmp:
            repo = self.make_repo(Path(tmp))
            (repo / "owned.txt").write_text("owned\n", encoding="utf-8")
            git(repo, "add", "--", "owned.txt")
            git(repo, "remote", "add", "origin",
                "https://github.com/UnlimitedAbandonWare/AbandonWareAi")
            git(repo, "remote", "add", "backup",
                "https://github.com/UnlimitedAbandonWare/OldRepo.git")
            message = repo / "msg.txt"
            message.write_text("Reason: x\nVerify: y\nConstraint: z\n", encoding="utf-8")
            for extra in ([], ["--preserve-foreign-staged"]):
                proc = run_tool("commit", "--repo", str(repo), "--message-file",
                                str(message), *extra, "--path", "owned.txt")
                payload = json.loads(proc.stdout)
                self.assertEqual(proc.returncode, 2, proc.stdout)
                self.assertEqual(payload["reason"], "forbidden-remote")
            head = subprocess.run(["git", "-C", str(repo), "rev-parse", "--verify", "HEAD"],
                                  capture_output=True)
            self.assertNotEqual(head.returncode, 0)

    def test_scan_passes_with_sole_intended_origin(self) -> None:
        with FixtureDirectory() as tmp:
            repo = self.make_repo(Path(tmp))
            (repo / "a.txt").write_text("a\n", encoding="utf-8")
            git(repo, "add", "--", "a.txt")
            git(repo, "remote", "add", "origin",
                "https://github.com/UnlimitedAbandonWare/AbandonWareAi")
            proc = run_tool("scan", "--repo", str(repo))
            payload = json.loads(proc.stdout)
            self.assertEqual(proc.returncode, 0, proc.stdout)
            self.assertEqual(payload["reason"], "ok")
            self.assertFalse(payload["forbiddenRemote"])
            self.assertFalse(payload["originMismatch"])

    def selected_fixture(self, root):
        repo = self.make_repo(root)
        (repo / "owned.txt").write_text("base owned\n", encoding="utf-8")
        (repo / "SelfAskPlannerOwnershipContractTest.java").write_text("base foreign\n", encoding="utf-8")
        git(repo, "add", "--", "owned.txt", "SelfAskPlannerOwnershipContractTest.java")
        git(repo, "commit", "-m", "fixture baseline")
        (repo / "SelfAskPlannerOwnershipContractTest.java").write_text("staged foreign\n", encoding="utf-8")
        git(repo, "add", "--", "SelfAskPlannerOwnershipContractTest.java")
        (repo / "SelfAskPlannerOwnershipContractTest.java").write_text("unstaged foreign\n", encoding="utf-8")
        (repo / "owned.txt").write_text("selected owned\n", encoding="utf-8")
        message = root / "message.txt"
        message.write_text("Reason: selected fixture\nVerify: synthetic tests\nConstraint: local only\n", encoding="utf-8")
        return repo, message

    def capture(self, repo, *args):
        return subprocess.check_output(["git", "-C", str(repo), *args])

    def selected(self, repo, message, *paths):
        args = ["commit", "--repo", str(repo), "--message-file", str(message), "--preserve-foreign-staged"]
        for path in paths:
            args += ["--path", path]
        return run_tool(*args)

    def test_selected_commit_preserves_foreign_partial_staging_and_updates_only_owned_index(self):
        with FixtureDirectory() as tmp:
            repo, message = self.selected_fixture(Path(tmp))
            foreign = "SelfAskPlannerOwnershipContractTest.java"
            before_entry = self.capture(repo, "ls-files", "--stage", "-z", "--", foreign)
            before_diff = self.capture(repo, "diff", "--cached", "--", foreign)
            done = self.selected(repo, message, "owned.txt")
            self.assertEqual(0, done.returncode, done.stdout + done.stderr)
            self.assertTrue(json.loads(done.stdout)["foreignStagingPreserved"])
            self.assertEqual(before_entry, self.capture(repo, "ls-files", "--stage", "-z", "--", foreign))
            self.assertEqual(before_diff, self.capture(repo, "diff", "--cached", "--", foreign))
            self.assertEqual(b"base foreign\n", self.capture(repo, "show", "HEAD:" + foreign))
            self.assertEqual("unstaged foreign\n", (repo / foreign).read_text(encoding="utf-8"))
            self.assertEqual(b"owned.txt\n", self.capture(repo, "diff-tree", "--no-commit-id", "--name-only", "-r", "HEAD"))
            self.assertEqual(b"", self.capture(repo, "diff", "--cached", "--", "owned.txt"))
            self.assertEqual(b"selected owned\n", self.capture(repo, "show", "HEAD:owned.txt"))
            self.assertFalse((repo / ".git/index.lock").exists())

    def test_selected_commit_disables_automatic_gc_and_keeps_foreign_blob_readable(self):
        with FixtureDirectory() as tmp:
            repo, message = self.selected_fixture(Path(tmp))
            foreign = "SelfAskPlannerOwnershipContractTest.java"
            oid = self.capture(repo, "rev-parse", ":" + foreign).decode().strip()
            before = self.capture(repo, "cat-file", "blob", oid)
            git(repo, "config", "gc.auto", "1")
            git(repo, "config", "maintenance.auto", "true")
            git(repo, "config", "gc.pruneExpire", "now")
            hook = repo / ".git/hooks/pre-commit"
            hook.write_text('#!/bin/sh\n[ "$(git config --get gc.auto)" = "0" ] || exit 41\n[ "$(git config --get maintenance.auto)" = "false" ] || exit 42\ngit gc --auto\n', encoding="utf-8")
            hook.chmod(0o755)
            done = self.selected(repo, message, "owned.txt")
            self.assertEqual(0, done.returncode, done.stdout + done.stderr)
            self.assertEqual(before, self.capture(repo, "cat-file", "blob", oid))
            self.assertEqual(oid, self.capture(repo, "rev-parse", ":" + foreign).decode().strip())
            self.assertEqual(b"1\n", self.capture(repo, "config", "--local", "--get", "gc.auto"))

    def test_selected_delete_new_unicode_and_literal_pathspec(self):
        with FixtureDirectory() as tmp:
            repo, message = self.selected_fixture(Path(tmp))
            (repo / "owned.txt").unlink()
            name = "notes/한글 [a].txt"
            (repo / "notes").mkdir()
            (repo / name).write_text("selected unicode", encoding="utf-8")
            done = self.selected(repo, message, "owned.txt", name)
            self.assertEqual(0, done.returncode, done.stdout + done.stderr)
            self.assertEqual("selected unicode".encode(), self.capture(repo, "show", "HEAD:" + name))
            self.assertEqual(b"", self.capture(repo, "ls-files", "--stage", "--", "owned.txt"))
            self.assertEqual(b"", self.capture(repo, "diff", "--cached", "--", name))

    def test_selected_scan_failure_preserves_real_index_and_head(self):
        for name, content in (("owned.txt", "sk-" + "Q" * 30),
                              ("build/generated.txt", "generated"),
                              ("owned.txt", "x" * (2 * 1024 * 1024 + 1))):
            with self.subTest(name=name, size=len(content)), FixtureDirectory() as tmp:
                repo, message = self.selected_fixture(Path(tmp))
                target = repo / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(content, encoding="utf-8")
                before = (repo / ".git/index").read_bytes()
                head = self.capture(repo, "rev-parse", "HEAD")
                rejected = self.selected(repo, message, name)
                self.assertNotEqual(0, rejected.returncode)
                payload = json.loads(rejected.stdout)
                self.assertEqual("selected-staged-scan-failed", payload["reason"])
                # W2: 불투명 실패 대신 guard reason/findings(경로 해시만)가 실려야 한다.
                self.assertIn("scanReason", payload)
                self.assertTrue(payload["scanFindings"])
                self.assertTrue(all(set(f) == {"pathHash", "rule"}
                                    for f in payload["scanFindings"]))
                self.assertNotIn("Q" * 30, rejected.stdout)
                self.assertEqual(before, (repo / ".git/index").read_bytes())
                self.assertEqual(head, self.capture(repo, "rev-parse", "HEAD"))

    def test_selected_commit_runs_existing_hook_and_keeps_foreign_index_on_failure(self):
        with FixtureDirectory() as tmp:
            repo, message = self.selected_fixture(Path(tmp))
            hook = repo / ".git/hooks/pre-commit"
            hook.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
            hook.chmod(0o755)
            before = (repo / ".git/index").read_bytes()
            head = self.capture(repo, "rev-parse", "HEAD")
            rejected = self.selected(repo, message, "owned.txt")
            self.assertNotEqual(0, rejected.returncode)
            self.assertEqual(before, (repo / ".git/index").read_bytes())
            self.assertEqual(head, self.capture(repo, "rev-parse", "HEAD"))
            self.assertFalse((repo / ".git/index.lock").exists())

    def test_selected_preexisting_lock_and_ambient_index_are_never_touched(self):
        with FixtureDirectory() as tmp:
            repo, message = self.selected_fixture(Path(tmp))
            lock = repo / ".git/index.lock"
            lock.write_bytes(b"foreign owner")
            before = (repo / ".git/index").read_bytes()
            rejected = self.selected(repo, message, "owned.txt")
            self.assertEqual("index-lock", json.loads(rejected.stdout)["reason"])
            self.assertEqual(b"foreign owner", lock.read_bytes())
            self.assertEqual(before, (repo / ".git/index").read_bytes())
            alternate = run_tool("commit", "--repo", str(repo), "--message-file", str(message),
                                 "--preserve-foreign-staged", "--path", "owned.txt",
                                 env={"GIT_INDEX_FILE": str(Path(tmp) / "foreign-index")})
            self.assertEqual("ambient-git-routing", json.loads(alternate.stdout)["reason"])

    # [WHY 2026-11-01] gitopt-clg-lock-wait: commit_selected의 index.lock 즉시
    # 실패를 AWX_CLG_LOCK_WAIT_MS(기본 3000ms, 250ms 폴링) 한시 대기로 완화한다.
    # 외국 lock은 절대 삭제하지 않고, 0이면 종전 즉시 실패와 동일해야 한다.
    def test_selected_lock_wait_commits_after_foreign_lock_is_released(self):
        import threading
        import time

        with FixtureDirectory() as tmp:
            repo, message = self.selected_fixture(Path(tmp))
            lock = repo / ".git/index.lock"
            lock.write_bytes(b"foreign owner")

            def release():
                time.sleep(1.0)
                lock.unlink()

            releaser = threading.Thread(target=release, daemon=True)
            # Keep the native environment intact for later Windows Git child processes.
            with mock.patch.object(os, "environ", {**os.environ, "AWX_CLG_LOCK_WAIT_MS": "8000"}):
                releaser.start()
                result = gate.commit_selected(repo, message, ["owned.txt"])
            releaser.join(5)
            self.assertTrue(result["ok"], result)
            self.assertEqual(result["reason"], "committed-selected")
            self.assertFalse(lock.exists())

    def test_selected_lock_wait_still_fails_when_lock_persists(self):
        import time

        with FixtureDirectory() as tmp:
            repo, message = self.selected_fixture(Path(tmp))
            lock = repo / ".git/index.lock"
            lock.write_bytes(b"foreign owner")
            with mock.patch.object(os, "environ", {**os.environ, "AWX_CLG_LOCK_WAIT_MS": "600"}):
                started = time.monotonic()
                result = gate.commit_selected(repo, message, ["owned.txt"])
                elapsed = time.monotonic() - started
            self.assertFalse(result["ok"])
            self.assertEqual(result["reason"], "index-lock")
            self.assertEqual(result["exit"], 4)
            self.assertGreaterEqual(elapsed, 0.5)
            self.assertLess(elapsed, 4.0)
            self.assertEqual(b"foreign owner", lock.read_bytes())

    def test_selected_lock_wait_zero_keeps_instant_fail(self):
        import time

        with FixtureDirectory() as tmp:
            repo, message = self.selected_fixture(Path(tmp))
            lock = repo / ".git/index.lock"
            lock.write_bytes(b"foreign owner")
            with mock.patch.object(os, "environ", {**os.environ, "AWX_CLG_LOCK_WAIT_MS": "0"}):
                started = time.monotonic()
                result = gate.commit_selected(repo, message, ["owned.txt"])
                elapsed = time.monotonic() - started
            self.assertFalse(result["ok"])
            self.assertEqual(result["reason"], "index-lock")
            self.assertEqual(result["exit"], 4)
            self.assertLess(elapsed, 2.5)
            self.assertEqual(b"foreign owner", lock.read_bytes())

    def test_selected_newborn_commit_leaves_foreign_addition_staged(self):
        with FixtureDirectory() as tmp:
            repo = self.make_repo(Path(tmp))
            (repo / "owned.txt").write_text("owned", encoding="utf-8")
            (repo / "foreign.txt").write_text("foreign", encoding="utf-8")
            git(repo, "add", "--", "foreign.txt")
            message = Path(tmp) / "message.txt"
            message.write_text("Reason: x\nVerify: y\nConstraint: z\n", encoding="utf-8")
            done = self.selected(repo, message, "owned.txt")
            self.assertEqual(0, done.returncode, done.stdout + done.stderr)
            self.assertEqual(b"foreign.txt\n", self.capture(repo, "diff", "--cached", "--name-only"))

    def test_selected_commit_ignores_foreign_staged_deletions_for_blast_radius(self):
        with FixtureDirectory() as tmp:
            repo, message = self.selected_fixture(Path(tmp))
            names = [f"gone{i:02d}.txt" for i in range(16)]
            for name in names:
                (repo / name).write_text("x\n", encoding="utf-8")
            git(repo, "add", "--", *names)
            git(repo, "commit", "-m", "baseline2")
            git(repo, "rm", "-q", "--", *names)
            done = self.selected(repo, message, "owned.txt")
            self.assertEqual(0, done.returncode, done.stdout + done.stderr)
            payload = json.loads(done.stdout)
            self.assertEqual(payload["candidatePathCount"], 1)
            self.assertEqual(payload["candidateDeletionCount"], 0)
            staged_deletions = self.capture(repo, "diff", "--cached", "--name-only", "--diff-filter=D")
            self.assertEqual(16, len(staged_deletions.split()))

    def test_selected_commit_rejects_oversized_wanted_set(self):
        with FixtureDirectory() as tmp:
            repo, message = self.selected_fixture(Path(tmp))
            names = [f"s{i:02d}.txt" for i in range(41)]
            for name in names:
                (repo / name).write_text("x\n", encoding="utf-8")
            before = (repo / ".git/index").read_bytes()
            rejected = self.selected(repo, message, *names)
            self.assertEqual(2, rejected.returncode)
            payload = json.loads(rejected.stdout)
            self.assertEqual(payload["reason"], "blast-radius-paths")
            self.assertEqual(payload["candidatePathCount"], 41)
            self.assertEqual(before, (repo / ".git/index").read_bytes())
            self.assertFalse((repo / ".git/index.lock").exists())

    def test_selected_commit_rejects_mass_selected_deletions(self):
        with FixtureDirectory() as tmp:
            repo, message = self.selected_fixture(Path(tmp))
            names = [f"del{i:02d}.txt" for i in range(16)]
            for name in names:
                (repo / name).write_text("x\n", encoding="utf-8")
            git(repo, "add", "--", *names)
            git(repo, "commit", "-m", "baseline2")
            for name in names:
                (repo / name).unlink()
            before = (repo / ".git/index").read_bytes()
            rejected = self.selected(repo, message, *names)
            self.assertEqual(2, rejected.returncode)
            self.assertEqual(json.loads(rejected.stdout)["reason"], "blast-radius-deletions")
            self.assertEqual(before, (repo / ".git/index").read_bytes())


    def lock_repo(self, root: Path) -> tuple[Path, Path]:
        repo = self.make_repo(root)
        (repo / "owned.txt").write_text("owned\n", encoding="utf-8")
        git(repo, "add", "--", "owned.txt")
        git(repo, "commit", "-m", "fixture baseline")
        git_dir = subprocess.check_output(
            ["git", "-C", str(repo), "rev-parse", "--absolute-git-dir"], text=True).strip()
        return repo, Path(git_dir)

    def test_lock_subcommand_preserves_old_empty_lock_without_owner(self) -> None:
        with FixtureDirectory() as tmp:
            repo, git_dir = self.lock_repo(Path(tmp))
            lock = git_dir / "index.lock"
            lock.write_bytes(b"")
            import time
            past = time.time() - 2 * 86400
            os.utime(lock, (past, past))
            index_before = (git_dir / "index").read_bytes()
            backup_dir = Path(tmp) / "bak"
            proc = run_tool("lock", "--repo", str(repo), "--backup-dir", str(backup_dir))
            payload = json.loads(proc.stdout)
            self.assertEqual(proc.returncode, 4, proc.stdout + proc.stderr)
            self.assertEqual(payload["reason"], "lock-owner-unproven")
            self.assertTrue(lock.exists())
            self.assertFalse(backup_dir.exists())
            self.assertEqual(index_before, (git_dir / "index").read_bytes())

    def test_lock_subcommand_preserves_fresh_or_nonempty_lock(self) -> None:
        with FixtureDirectory() as tmp:
            repo, git_dir = self.lock_repo(Path(tmp))
            backup_dir = Path(tmp) / "bak"
            fresh = git_dir / "index.lock"
            fresh.write_bytes(b"")
            proc = run_tool("lock", "--repo", str(repo), "--backup-dir", str(backup_dir))
            self.assertEqual(json.loads(proc.stdout)["reason"], "lock-owner-unproven")
            self.assertEqual(proc.returncode, 4)
            self.assertTrue(fresh.exists())
            fresh.write_bytes(b"foreign owner")
            proc = run_tool("lock", "--repo", str(repo), "--backup-dir", str(backup_dir))
            self.assertEqual(json.loads(proc.stdout)["reason"], "lock-nonempty")
            self.assertEqual(b"foreign owner", fresh.read_bytes())

    def test_lock_subcommand_reports_absent_lock(self) -> None:
        with FixtureDirectory() as tmp:
            repo, git_dir = self.lock_repo(Path(tmp))
            proc = run_tool("lock", "--repo", str(repo), "--backup-dir", str(Path(tmp) / "bak"))
            payload = json.loads(proc.stdout)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertEqual(payload["action"], "absent")
            self.assertEqual(payload["reason"], "no-lock")

    @unittest.skipUnless(os.name == "nt", "Windows process identity fixture")
    def test_lock_subcommand_reclaims_only_after_the_owner_is_killed(self):
        with FixtureDirectory() as tmp:
            repo, git_dir = self.lock_repo(Path(tmp))
            tracked = repo / "owned.txt"
            tracked.write_text("staged\n", encoding="utf-8")
            git(repo, "add", "--", "owned.txt")
            tracked.write_text("unstaged\n", encoding="utf-8")
            index_before = (git_dir / "index").read_bytes()
            staged_before = subprocess.check_output(["git", "-C", str(repo), "diff", "--cached"])
            unstaged_before = subprocess.check_output(["git", "-C", str(repo), "diff"])
            lock = git_dir / "index.lock"
            backup_dir = Path(tmp) / "bak"
            code = (
                "import sys,time; from pathlib import Path; import conditional_local_git as g;"
                "r=Path(sys.argv[1]); d=g.git_dir(r);"
                "(d/'index.lock').write_bytes(g._index_lock_marker(g._current_index_head(r),"
                "(d/'index').read_bytes(), ['owned.txt'], 'fixture'));"
                "print('ready',flush=True); time.sleep(30)"
            )
            with subprocess.Popen([sys.executable, "-B", "-c", code, str(repo)],
                                  cwd=Path(gate.__file__).parent, stdout=subprocess.PIPE) as owner:
                try:
                    self.assertEqual(owner.stdout.readline().strip(), b"ready")
                    body = lock.read_bytes()
                    live = run_tool("lock", "--repo", str(repo), "--backup-dir", str(backup_dir))
                    self.assertEqual(json.loads(live.stdout)["reason"], "lock-owner-active")
                finally:
                    owner.kill()
                    owner.wait(timeout=10)
            proc = run_tool("lock", "--repo", str(repo), "--backup-dir", str(backup_dir))
            payload = json.loads(proc.stdout)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertEqual(payload["action"], "moved")
            self.assertTrue(payload["indexUnchanged"])
            self.assertFalse(lock.exists())
            self.assertEqual([body], [p.read_bytes() for p in backup_dir.glob("index.lock.bak-*")])
            self.assertEqual(index_before, (git_dir / "index").read_bytes())
            self.assertEqual(staged_before, subprocess.check_output(["git", "-C", str(repo), "diff", "--cached"]))
            self.assertEqual(unstaged_before, subprocess.check_output(["git", "-C", str(repo), "diff"]))

    def test_legacy_marker_without_owner_is_never_recovered(self):
        with FixtureDirectory() as tmp:
            repo, git_dir = self.lock_repo(Path(tmp))
            lock = git_dir / "index.lock"
            lock.write_bytes(b"conditional-local-git:" + b"1" * 32)
            result = gate.clear_stale_lock(repo, 0.0, Path(tmp) / "bak")
            self.assertEqual(result["action"], "preserved")
            self.assertEqual(result["reason"], "lock-owner-unproven")
            self.assertTrue(lock.exists())

    def test_dead_owner_with_advanced_head_requires_reconciliation(self):
        with FixtureDirectory() as tmp:
            repo, git_dir = self.lock_repo(Path(tmp))
            lock = git_dir / "index.lock"
            with mock.patch.object(gate, "_index_lock_owner_start", return_value=100):
                body = gate._index_lock_marker("b" * 40, (git_dir / "index").read_bytes(),
                                               ["owned.txt"], "fixture")
            lock.write_bytes(body)
            with mock.patch.object(gate, "_index_lock_owner_start", return_value="exited"):
                result = gate.clear_stale_lock(repo, 0.0, Path(tmp) / "bak")
            self.assertEqual(result["action"], "preserved")
            self.assertEqual(result["reason"], "index-or-head-reconciliation-required")
            self.assertEqual(body, lock.read_bytes())

    def test_selected_commit_failure_reports_error_type_and_detail(self):
        with FixtureDirectory() as tmp:
            repo, message = self.selected_fixture(Path(tmp))
            real_git = gate.git

            def flaky(repo_arg, args):
                if args[:2] == ["rev-parse", "--verify"]:
                    raise subprocess.TimeoutExpired(cmd="git", timeout=30)
                return real_git(repo_arg, args)

            with mock.patch.object(gate, "git", side_effect=flaky):
                result = gate.commit_selected(repo, message, ["owned.txt"])
            self.assertFalse(result["ok"])
            self.assertEqual(result["reason"], "selected-commit-failed")
            self.assertEqual(result["errorType"], "TimeoutExpired")
            self.assertTrue(result["errorDetail"])

    # [WHY 2026-10-25] --message-file 선행 UTF-8 BOM(EF BB BF)이 커밋 subject에
    # U+FEFF로 남던 결함(18012e1b). 메시지 로딩 seam에서 BOM 1개를 벗기고
    # git에는 BOM 없는 본문만 stdin으로 넘어가야 한다(실 커밋 없이 spy로 관찰).
    def test_commit_message_file_bom_is_stripped_before_git(self) -> None:
        with FixtureDirectory() as tmp:
            repo = self.make_repo(Path(tmp))
            (repo / "owned.txt").write_text("owned\n", encoding="utf-8")
            git(repo, "add", "--", "owned.txt")
            message = repo / "msg.txt"
            plain_body = "Reason: x\nVerify: y\nConstraint: z\n".encode("utf-8")
            message.write_bytes(b"\xef\xbb\xbf" + plain_body)
            self.assertTrue(gate.message_ok(message))
            captured = {}
            real_git = gate.git

            def spy(repo_arg, args, data=None):
                if args[:1] == ["commit"]:
                    captured["args"] = args
                    captured["data"] = data
                    return subprocess.CompletedProcess(args, 0, b"", b"")
                return real_git(repo_arg, args)

            with mock.patch.object(gate, "git", side_effect=spy):
                gate.do_commit(repo, message, ["owned.txt"])
            self.assertEqual(["commit", "-F", "-"], captured["args"])
            self.assertTrue(captured["data"].startswith(b"Reason:"))
            self.assertNotIn(b"\xef\xbb\xbf", captured["data"])
            body = gate.commit_message_text(message)
            self.assertIsNotNone(body)
            self.assertFalse(body.startswith("\ufeff"))
            # BOM 없는 파일은 디코드-재인코드 후에도 바이트 동일해야 한다.
            plain = repo / "plain.txt"
            plain.write_bytes(plain_body)
            self.assertEqual(plain_body,
                             gate.commit_message_text(plain).encode("utf-8"))

    # [WHY 2026-10-25] wave4-clg: message-missing-reason-verify-constraint 거절
    # JSON의 hint 필드가 필수 헤더(영/한)와 실제 누락 헤더를 알려야 한다.
    def test_commit_message_rejection_hint_names_missing_sections(self) -> None:
        with FixtureDirectory() as tmp:
            repo = self.make_repo(Path(tmp))
            (repo / "owned.txt").write_text("owned\n", encoding="utf-8")
            git(repo, "add", "--", "owned.txt")
            message = repo / "msg.txt"
            message.write_text("Reason: only the reason\n", encoding="utf-8")
            for extra in ([], ["--preserve-foreign-staged"]):
                with self.subTest(extra=extra):
                    proc = run_tool("commit", "--repo", str(repo),
                                    "--message-file", str(message),
                                    *extra, "--path", "owned.txt")
                    payload = json.loads(proc.stdout)
                    self.assertEqual(proc.returncode, 2, proc.stdout)
                    self.assertEqual(payload["reason"],
                                     "message-missing-reason-verify-constraint")
                    hint = payload["hint"]
                    for required in ("Reason:", "Verify:", "Constraint:",
                                     "이유:", "검증:", "제약:"):
                        self.assertIn(required, hint)
                    missing = hint.rsplit("missing:", 1)[-1]
                    self.assertIn("Verify:", missing)
                    self.assertIn("Constraint:", missing)
                    self.assertNotIn("Reason:", missing)
            absent = repo / "absent.txt"
            proc = run_tool("commit", "--repo", str(repo),
                            "--message-file", str(absent), "--path", "owned.txt")
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["reason"],
                             "message-missing-reason-verify-constraint")
            missing = payload["hint"].rsplit("missing:", 1)[-1]
            for required in ("Reason:", "Verify:", "Constraint:"):
                self.assertIn(required, missing)

    def test_add_rejects_pycache_and_compiled_artifacts(self) -> None:
        for path in ("scripts/__pycache__/x.cpython-311.pyc",
                     "tools/__pycache__/miner.pyc",
                     "scripts/dump.pyc",
                     "build/gen/Token.class"):
            with self.subTest(path=path):
                proc = run_tool("check", "--", "git", "add", "--", path)
                payload = json.loads(proc.stdout)
                self.assertEqual(payload["verdict"], "forbid")
                self.assertEqual(payload["reason"], "forbidden-path")

    def test_live_canonical_repo_is_not_a_fixture(self) -> None:
        proc = run_tool("check", "--", "git", "add", "--", ".secrets/providers.json")
        self.assertEqual(json.loads(proc.stdout)["verdict"], "forbid")

    # [WHY 2026-10-25] --dry-run-summary / preflight: 한 줄 게이트, git 무쓰기.
    def test_dry_run_summary_reports_clean_targets_and_foreign_staging(self) -> None:
        with FixtureDirectory() as tmp:
            repo = self.make_repo(Path(tmp))
            (repo / "owned.txt").write_text("owned\n", encoding="utf-8")
            (repo / "foreign.txt").write_text("foreign\n", encoding="utf-8")
            git(repo, "add", "--", "foreign.txt")
            index_before = (repo / ".git" / "index").read_bytes()
            for argv in (("--dry-run-summary", "--repo", str(repo),
                          "--files", "owned.txt"),
                         ("preflight", "--repo", str(repo),
                          "--files", "owned.txt")):
                with self.subTest(argv=argv):
                    proc = run_tool(*argv)
                    self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
                    line = proc.stdout.strip()
                    self.assertTrue(line.startswith("PREFLIGHT_OK"), line)
                    self.assertIn("targets=1", line)
                    self.assertIn("foreign_staged=1", line)
                    self.assertIn("lock=free", line)
            self.assertEqual(index_before, (repo / ".git" / "index").read_bytes())

    def test_dry_run_summary_blocks_denylisted_secret_path(self) -> None:
        with FixtureDirectory() as tmp:
            repo = self.make_repo(Path(tmp))
            (repo / ".env.local").write_text("x=1\n", encoding="utf-8")
            proc = run_tool("--dry-run-summary", "--repo", str(repo),
                            "--files", ".env.local", "owned.txt")
            line = proc.stdout.strip()
            self.assertTrue(line.startswith("PREFLIGHT_BLOCKED"), line)
            self.assertIn("reason=forbidden-path:.env.local", line)
            self.assertEqual(proc.returncode, 2)

    def test_dry_run_summary_blocks_on_active_index_lock(self) -> None:
        with FixtureDirectory() as tmp:
            repo = self.make_repo(Path(tmp))
            (repo / "owned.txt").write_text("owned\n", encoding="utf-8")
            lock = repo / ".git" / "index.lock"
            lock.write_bytes(b"foreign owner")
            proc = run_tool("--dry-run-summary", "--repo", str(repo),
                            "--files", "owned.txt")
            line = proc.stdout.strip()
            self.assertTrue(line.startswith("PREFLIGHT_BLOCKED"), line)
            self.assertIn("reason=index-lock", line)
            self.assertIn("lock=present", line)
            self.assertEqual(proc.returncode, 4)
            self.assertEqual(b"foreign owner", lock.read_bytes())

    def test_dry_run_summary_blocks_on_missing_target(self) -> None:
        with FixtureDirectory() as tmp:
            repo = self.make_repo(Path(tmp))
            proc = run_tool("preflight", "--repo", str(repo),
                            "--files", "ghost.txt")
            line = proc.stdout.strip()
            self.assertTrue(line.startswith("PREFLIGHT_BLOCKED"), line)
            self.assertIn("reason=target-missing:ghost.txt", line)
            self.assertEqual(proc.returncode, 2)

    def test_direct_do_commit_and_commit_selected_enforce_user_window(self) -> None:
        with FixtureDirectory() as tmp:
            repo = self.make_repo(Path(tmp))
            (repo / "owned.txt").write_text("owned\n", encoding="utf-8")
            msg = repo / "msg.txt"
            msg.write_text("Reason: x\nVerify: y\nConstraint: z\n", encoding="utf-8")
            flag = repo / "var" / "git-commit-window.flag"
            flag.parent.mkdir(parents=True, exist_ok=True)
            flag.write_text(json.dumps({
                "openedAt": datetime.now(timezone.utc).isoformat(), "ttlMinutes": 5, "by": "user",
            }), encoding="utf-8")
            r1 = gate.do_commit(repo, msg, ["owned.txt"])
            r2 = gate.commit_selected(repo, msg, ["owned.txt"])
            self.assertEqual((r1["ok"], r1["reason"]), (False, "user-commit-window-open"))
            self.assertEqual((r2["ok"], r2["reason"]), (False, "user-commit-window-open"))

    def test_empty_only_lock_clear_rejects_self_marker_and_canonical_writer_detects_bare_commit(self) -> None:
        with FixtureDirectory() as tmp:
            repo, git_dir = self.lock_repo(Path(tmp))
            lock = git_dir / "index.lock"
            marker_body = b"conditional-local-git:" + b"a" * 32
            lock.write_bytes(marker_body)
            with mock.patch.object(gate, "git_writers", return_value=0):
                preserved = gate.clear_stale_lock(repo, 0.0, Path(tmp) / "bak", empty_only=True)
            self.assertEqual((preserved["ok"], preserved["action"], preserved["reason"]),
                             (False, "preserved", "lock-nonempty"))
            self.assertEqual(lock.read_bytes(), marker_body)

            fake_procs = json.dumps([
                {"ProcessId": 101, "CommandLine": "git fsmonitor--daemon run --detach"},
                {"ProcessId": 102, "CommandLine": "git -C C:\\other\\repo commit -m test"},
                {"ProcessId": 103, "CommandLine": "git status --porcelain"},
                {"ProcessId": 104, "CommandLine": "git commit -m interactive"},
                {"ProcessId": 105, "CommandLine": "git -C . add owned.txt"},
                {"ProcessId": 106, "CommandLine": "git --git-dir=.git commit -m rel"},
            ]).encode("utf-8")
            completed = subprocess.CompletedProcess(["powershell"], 0, fake_procs, b"")
            with mock.patch.object(gate, "CANONICAL", repo), \
                    mock.patch.object(subprocess, "run", return_value=completed):
                pids = gate.git_writer_pids(repo)
            self.assertEqual(pids, {104, 105, 106})


if __name__ == "__main__":
    unittest.main()
