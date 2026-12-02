"""Fixture tests for agent_git_vibe_commit.py. The live repo is not mutated."""
from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from functools import partial
from unittest import mock

# Windows may hold a finished fixture directory briefly; functional assertions still fail normally.
FixtureDirectory = partial(tempfile.TemporaryDirectory, ignore_cleanup_errors=True)
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "scripts" / "agent_git_vibe_commit.py"
JOURNAL = ROOT / "scripts" / "work_journal.py"
sys.path.insert(0, str(ROOT / "scripts"))
import agent_git_vibe_commit as vibe  # noqa: E402
import conditional_local_git as gate  # noqa: E402


def run_tool(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-B", str(TOOL), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def git_out(repo: Path, *args: str) -> bytes:
    return subprocess.check_output(["git", "-C", str(repo), *args])


def git_dir(repo: Path) -> Path:
    return Path(git_out(repo, "rev-parse", "--absolute-git-dir").decode().strip())


def make_repo(root: Path) -> Path:
    repo = root / "repo"
    repo.mkdir()
    git(repo, "init", "-b", "main")
    git(repo, "config", "--local", "user.name", "Vibe Test")
    git(repo, "config", "--local", "user.email", "vibe-test@example.com")
    git(repo, "config", "--local", "demo1.gittest", "fixture")
    git(repo, "config", "--local", "commit.gpgsign", "false")
    git(repo, "config", "--local", "gc.auto", "0")
    git(repo, "config", "--local", "maintenance.auto", "false")
    git(repo, "config", "--local", "core.fsmonitor", "false")
    return repo


def message_file(root: Path) -> Path:
    path = root / "message.txt"
    path.write_text("Reason: vibe fixture\nVerify: synthetic tests\nConstraint: local only\n",
                    encoding="utf-8")
    return path


# [WHY 2026-10-25] wave11 template: 테스트마다 git init+config+commit 스폰(~10회)으로
# fixture를 새로 만들던 비용을 클래스당 1회로 줄이고, 각 테스트는 copytree로 복제한다.
# 복제 결과는 기존 owned_fixture/bare make_repo 상태와 동일하다.
def build_owned_template(root: Path) -> None:
    repo = make_repo(root)
    (repo / "owned.txt").write_text("base owned\n", encoding="utf-8")
    git(repo, "add", "--", "owned.txt")
    git(repo, "commit", "-m", "fixture baseline")
    (repo / "owned.txt").write_text("owned v2\n", encoding="utf-8")
    message_file(root)


def build_bare_template(root: Path) -> None:
    repo = make_repo(root)
    (repo / "owned.txt").write_text("owned\n", encoding="utf-8")
    (root / "bad.txt").write_text("no labels\n", encoding="utf-8")


def staged_foreign_blob_missing(repo: Path, path: str) -> None:
    """Stage a foreign path, then remove its loose object so the index entry is corrupt."""
    (repo / path).write_text("foreign staged\n", encoding="utf-8")
    git(repo, "add", "--", path)
    oid = git_out(repo, "rev-parse", ":" + path).decode().strip()
    obj = git_dir(repo) / "objects" / oid[:2] / oid[2:]
    obj.chmod(0o644)  # git marks objects read-only on Windows
    obj.unlink()


class AgentGitVibeCommitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._owned_tmp = FixtureDirectory()
        build_owned_template(Path(cls._owned_tmp.name))
        cls._bare_tmp = FixtureDirectory()
        build_bare_template(Path(cls._bare_tmp.name))

    @classmethod
    def tearDownClass(cls):
        cls._owned_tmp.cleanup()
        cls._bare_tmp.cleanup()

    def owned_fixture(self, root: Path):
        shutil.copytree(self._owned_tmp.name, root, dirs_exist_ok=True)
        return root / "repo", root / "message.txt"

    def bare_fixture(self, root: Path):
        shutil.copytree(self._bare_tmp.name, root, dirs_exist_ok=True)
        return root / "repo", root / "bad.txt"

    def test_dry_run_shows_plan_without_mutating(self):
        with FixtureDirectory() as tmp:
            repo, message = self.owned_fixture(Path(tmp))
            (repo / "foreign.txt").write_text("foreign\n", encoding="utf-8")
            git(repo, "add", "--", "foreign.txt")
            before_index = (git_dir(repo) / "index").read_bytes()
            before_head = git_out(repo, "rev-parse", "HEAD")
            proc = run_tool("--repo", str(repo), "--path", "owned.txt",
                            "--message-file", str(message), "--dry-run")
            payload = json.loads(proc.stdout)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertEqual(payload["outcome"], "plan")
            self.assertIsNone(payload["committed"])
            self.assertIsNone(payload["deferred"])
            steps = [s["step"] for s in payload["plan"]["steps"]]
            self.assertEqual(steps, ["lock", "add", "scan", "commit"])
            self.assertIn("--preserve-foreign-staged",
                          payload["plan"]["steps"][-1]["argv"])
            self.assertEqual(payload["plan"]["foreignStagedPaths"], ["foreign.txt"])
            self.assertEqual(before_index, (git_dir(repo) / "index").read_bytes())
            self.assertEqual(before_head, git_out(repo, "rev-parse", "HEAD"))

    def test_active_user_commit_window_preserves_head_and_index(self):
        with FixtureDirectory() as tmp:
            repo, message = self.owned_fixture(Path(tmp))
            (repo / "var").mkdir(exist_ok=True)
            (repo / "var/git-commit-window.flag").write_text(json.dumps({
                "openedAt": datetime.now(timezone.utc).isoformat(), "ttlMinutes": 10}),
                encoding="utf-8")
            before_head = git_out(repo, "rev-parse", "HEAD")
            before_index = (git_dir(repo) / "index").read_bytes()
            for extra in ((), ("--dry-run",)):
                proc = run_tool("--repo", str(repo), "--path", "owned.txt",
                                "--message-file", str(message), *extra)
                self.assertEqual(proc.returncode, 4, proc.stdout + proc.stderr)
                self.assertEqual(json.loads(proc.stdout)["deferred"], "user-commit-window-open")
                self.assertEqual(before_head, git_out(repo, "rev-parse", "HEAD"))
                self.assertEqual(before_index, (git_dir(repo) / "index").read_bytes())

    def test_expired_user_commit_window_allows_commit(self):
        with FixtureDirectory() as tmp:
            repo, message = self.owned_fixture(Path(tmp))
            (repo / "var").mkdir(exist_ok=True)
            (repo / "var/git-commit-window.flag").write_text(json.dumps({
                "openedAt": "2000-01-01T00:00:00+00:00", "ttlMinutes": 10}), encoding="utf-8")
            proc = run_tool("--repo", str(repo), "--path", "owned.txt",
                            "--message-file", str(message))
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertEqual(json.loads(proc.stdout)["outcome"], "committed")

    def test_preserve_repeated_commit_is_noop_with_foreign_staged(self):
        with FixtureDirectory() as tmp:
            repo, message = self.owned_fixture(Path(tmp))
            (repo / "foreign.txt").write_text("foreign\n", encoding="utf-8")
            git(repo, "add", "--", "foreign.txt")
            args = ("--repo", str(repo), "--path", "owned.txt",
                    "--message-file", str(message))
            first = run_tool(*args)
            self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
            self.assertEqual(json.loads(first.stdout)["outcome"], "committed")
            before_head = git_out(repo, "rev-parse", "HEAD")
            before_index = (git_dir(repo) / "index").read_bytes()
            repeated = run_tool(*args, "--task-id", "clean-tick")
            payload = json.loads(repeated.stdout)
            self.assertEqual(repeated.returncode, 0, repeated.stdout + repeated.stderr)
            self.assertEqual(payload["outcome"], "noop")
            self.assertEqual(payload["reason"], "no-selected-changes")
            self.assertIsNone(payload["committed"])
            self.assertNotIn("doctor", payload)
            self.assertNotIn("journalNote", payload)
            self.assertEqual(before_head, git_out(repo, "rev-parse", "HEAD"))
            self.assertEqual(before_index, (git_dir(repo) / "index").read_bytes())

    def test_noop_still_journals_archived_orphan_lock(self):
        result = {"outcome": "noop", "exit": 0, "committed": None,
                  "deferred": None, "reason": "no-selected-changes",
                  "lock": {"reason": "self-orphaned-marker-lock-archived",
                           "backup": "locks/marker.bak"}}
        with mock.patch.object(vibe, "orchestrate", return_value=result), \
                mock.patch.object(vibe, "journal_note", return_value="ok") as note, \
                contextlib.redirect_stdout(io.StringIO()) as output:
            code = vibe.main(["--repo", ".", "--path", "owned.txt",
                              "--message-file", "unused.txt", "--task-id", "noop-task"])
        self.assertEqual(code, 0)
        note.assert_called_once_with(Path(".").resolve(), "noop-task",
                                     "AUTO:self-orphaned-lock-cleared=marker.bak")
        payload = json.loads(output.getvalue())
        self.assertEqual(payload["journalNoteLock"], "ok")
        self.assertNotIn("journalNote", payload)

    def test_preserve_commit_with_foreign_staged(self):
        with FixtureDirectory() as tmp:
            repo, message = self.owned_fixture(Path(tmp))
            (repo / "foreign.txt").write_text("foreign\n", encoding="utf-8")
            git(repo, "add", "--", "foreign.txt")
            foreign_entry = git_out(repo, "ls-files", "--stage", "-z", "--", "foreign.txt")
            proc = run_tool("--repo", str(repo), "--path", "owned.txt",
                            "--message-file", str(message))
            payload = json.loads(proc.stdout)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertEqual(payload["outcome"], "committed")
            self.assertEqual(len(payload["committed"]), 40)
            self.assertEqual(payload["mode"], "preserve-foreign-staged")
            self.assertTrue(payload["foreignStagingPreserved"])
            self.assertEqual(foreign_entry,
                             git_out(repo, "ls-files", "--stage", "-z", "--", "foreign.txt"))
            self.assertEqual(b"owned v2\n", git_out(repo, "show", "HEAD:owned.txt"))

    def test_missing_blob_on_foreign_staging_does_not_block_preserve(self):
        with FixtureDirectory() as tmp:
            repo, message = self.owned_fixture(Path(tmp))
            staged_foreign_blob_missing(repo, "foreign.txt")
            foreign_entry = git_out(repo, "ls-files", "--stage", "-z", "--", "foreign.txt")
            proc = run_tool("--repo", str(repo), "--path", "owned.txt",
                            "--message-file", str(message))
            payload = json.loads(proc.stdout)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertEqual(payload["outcome"], "committed")
            self.assertEqual(foreign_entry,
                             git_out(repo, "ls-files", "--stage", "-z", "--", "foreign.txt"))

    def test_strict_mode_defers_on_foreign_staging(self):
        with FixtureDirectory() as tmp:
            repo, message = self.owned_fixture(Path(tmp))
            (repo / "foreign.txt").write_text("foreign\n", encoding="utf-8")
            git(repo, "add", "--", "foreign.txt")
            proc = run_tool("--repo", str(repo), "--path", "owned.txt",
                            "--message-file", str(message), "--strict-staging")
            payload = json.loads(proc.stdout)
            self.assertEqual(proc.returncode, 2, proc.stdout)
            self.assertEqual(payload["outcome"], "deferred")
            self.assertEqual(payload["deferred"], "foreign-or-mismatched-staging")
            self.assertEqual(b"owned v2\n",
                             git_out(repo, "show", ":owned.txt"))

    def test_strict_mode_commits_clean_set(self):
        with FixtureDirectory() as tmp:
            repo, message = self.owned_fixture(Path(tmp))
            proc = run_tool("--repo", str(repo), "--path", "owned.txt",
                            "--message-file", str(message), "--strict-staging")
            payload = json.loads(proc.stdout)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertEqual(payload["outcome"], "committed")
            self.assertEqual(payload["reason"], "committed")
            self.assertEqual(b"", git_out(repo, "diff", "--cached", "--name-only"))

    def test_stale_zero_byte_lock_is_soft_cleared_then_commit(self):
        with FixtureDirectory() as tmp:
            repo, message = self.owned_fixture(Path(tmp))
            lock = git_dir(repo) / "index.lock"
            lock.write_bytes(b"")
            import time
            past = time.time() - 2 * 86400
            os.utime(lock, (past, past))
            backup = Path(tmp) / "lockbak"
            proc = run_tool("--repo", str(repo), "--path", "owned.txt",
                            "--message-file", str(message),
                            "--backup-dir", str(backup))
            payload = json.loads(proc.stdout)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertEqual(payload["outcome"], "committed")
            self.assertEqual(payload["lock"]["action"], "moved")
            self.assertFalse(lock.exists())
            self.assertEqual(1, len(list(backup.glob("index.lock.bak-*"))))

    def test_fresh_or_nonempty_lock_defers_and_is_preserved(self):
        with FixtureDirectory() as tmp:
            repo, message = self.owned_fixture(Path(tmp))
            lock = git_dir(repo) / "index.lock"
            lock.write_bytes(b"")
            proc = run_tool("--repo", str(repo), "--path", "owned.txt",
                            "--message-file", str(message))
            payload = json.loads(proc.stdout)
            self.assertEqual(proc.returncode, 4, proc.stdout)
            self.assertEqual(payload["outcome"], "deferred")
            self.assertEqual(payload["deferred"], "index-lock")
            self.assertEqual(payload["lock"]["reason"], "lock-fresh")
            self.assertTrue(lock.exists())
            lock.write_bytes(b"foreign owner")
            proc = run_tool("--repo", str(repo), "--path", "owned.txt",
                            "--message-file", str(message))
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["lock"]["reason"], "lock-nonempty")
            self.assertEqual(b"foreign owner", lock.read_bytes())

    def test_dry_run_marks_self_orphaned_marker_lock_would_clear(self):
        with FixtureDirectory() as tmp:
            repo, message = self.owned_fixture(Path(tmp))
            lock = git_dir(repo) / "index.lock"
            lock.write_bytes(b"conditional-local-git:" + b"a" * 32)
            proc = run_tool("--repo", str(repo), "--path", "owned.txt",
                            "--message-file", str(message), "--dry-run")
            payload = json.loads(proc.stdout)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertEqual(payload["outcome"], "plan")
            self.assertIsNone(payload["deferred"])
            self.assertEqual(payload["plan"]["lock"]["action"], "would-clear")
            self.assertEqual(payload["plan"]["lock"]["reason"],
                             "self-orphaned-marker-lock")
            self.assertTrue(lock.exists())  # dry-run은 절대 이동하지 않는다

    def test_self_orphaned_marker_lock_reclaimed_then_commit(self):
        with FixtureDirectory() as tmp:
            repo, message = self.owned_fixture(Path(tmp))
            lock = git_dir(repo) / "index.lock"
            lock.write_bytes(b"conditional-local-git:" + b"b" * 32)
            backup = Path(tmp) / "lockbak"
            proc = run_tool("--repo", str(repo), "--path", "owned.txt",
                            "--message-file", str(message),
                            "--backup-dir", str(backup))
            payload = json.loads(proc.stdout)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertEqual(payload["outcome"], "committed")
            self.assertEqual(payload["lock"]["action"], "moved")
            self.assertEqual(payload["lock"]["reason"],
                             "self-orphaned-marker-lock-archived")
            self.assertFalse(lock.exists())
            self.assertEqual(1, len(list(backup.glob("index.lock.bak-*"))))

    def test_foreign_nonempty_lock_still_preserved(self):
        with FixtureDirectory() as tmp:
            repo, message = self.owned_fixture(Path(tmp))
            lock = git_dir(repo) / "index.lock"
            lock.write_bytes(b"another tool owns this")
            proc = run_tool("--repo", str(repo), "--path", "owned.txt",
                            "--message-file", str(message), "--dry-run")
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["plan"]["lock"]["action"], "preserved")
            self.assertEqual(payload["plan"]["lock"]["reason"], "lock-nonempty")
            self.assertEqual(payload["deferred"], "index-lock")
            self.assertEqual(lock.read_bytes(), b"another tool owns this")

    def test_forbidden_junk_path_defers_before_any_git_mutation(self):
        with FixtureDirectory() as tmp:
            repo, message = self.owned_fixture(Path(tmp))
            bad = "scripts/__pycache__/x.cpython-311.pyc"
            proc = run_tool("--repo", str(repo), "--path", bad,
                            "--message-file", str(message))
            payload = json.loads(proc.stdout)
            self.assertEqual(proc.returncode, 2, proc.stdout)
            self.assertEqual(payload["outcome"], "deferred")
            self.assertEqual(payload["deferred"], "forbidden-path")
            self.assertEqual(payload["badPath"], bad)
            self.assertEqual(b"", git_out(repo, "diff", "--cached", "--name-only"))

    def test_dry_run_reports_blast_capacity_before_scan(self):
        with FixtureDirectory() as tmp:
            repo, message = self.owned_fixture(Path(tmp))
            args = ["--repo", str(repo), "--message-file", str(message), "--dry-run"]
            for i in range(41):
                args += ["--path", f"p{i:02d}.txt"]
            proc = run_tool(*args)
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["outcome"], "plan")
            self.assertEqual(payload["deferred"], "blast-radius-paths")
            plan = payload["plan"]
            self.assertEqual(plan["candidatePathCount"], 41)
            self.assertEqual(plan["maxPaths"], 40)
            self.assertEqual(plan["remainingPathCapacity"], 0)

    def test_stale_lock_ttl_is_single_ssot(self):
        self.assertEqual(vibe.DEFAULT_STALE_LOCK_DAYS, gate.DEFAULT_STALE_LOCK_DAYS)
        low = gate.build_parser().parse_args(["lock", "--repo", "x"])
        self.assertEqual(low.days, gate.DEFAULT_STALE_LOCK_DAYS)
        high = vibe.build_parser().parse_args(
            ["--repo", "x", "--path", "a", "--message-file", "m"])
        self.assertEqual(high.stale_lock_days, gate.DEFAULT_STALE_LOCK_DAYS)

    def test_journal_auto_line_when_task_id_given(self):
        with FixtureDirectory() as tmp:
            repo, message = self.owned_fixture(Path(tmp))
            opened = subprocess.run([sys.executable, "-B", str(JOURNAL), "open",
                                     "--root", str(repo), "--task", "vibe-task",
                                     "--agent", "fixture", "--purpose", "test",
                                     "--scope", "owned.txt"],
                                    check=True, capture_output=True, text=True)
            task_id = json.loads(opened.stdout)["taskId"]
            proc = run_tool("--repo", str(repo), "--path", "owned.txt",
                            "--message-file", str(message), "--task-id", task_id)
            payload = json.loads(proc.stdout)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertEqual(payload["journalNote"], "ok")
            journal = json.loads(
                (repo / "data/agent-handoff/codex-autonomy" / task_id / "journal.json")
                .read_text(encoding="utf-8"))
            notes = [e["text"] for e in journal["events"] if e["kind"] == "info"]
            self.assertIn(f"AUTO:committed={payload['committed']}", notes)

    def test_extra_or_mismatched_remote_defers_every_mode(self):
        for name, url, reason in (
            ("origin", "https://github.com/UnlimitedAbandonWare/OldRepo", "origin-mismatch"),
            ("backup", "https://github.com/UnlimitedAbandonWare/OldRepo", "forbidden-remote"),
            ("origin", "https://example.com/other/repo.git", "origin-mismatch"),
        ):
            with self.subTest(name=name, url=url), FixtureDirectory() as tmp:
                repo, message = self.owned_fixture(Path(tmp))
                if name != "origin":
                    git(repo, "remote", "add", "origin",
                        "https://github.com/UnlimitedAbandonWare/AbandonWareAi")
                git(repo, "remote", "add", name, url)
                head_before = git_out(repo, "rev-parse", "HEAD")
                index_before = (git_dir(repo) / "index").read_bytes()
                for extra in ([], ["--dry-run"], ["--strict-staging"]):
                    proc = run_tool("--repo", str(repo), "--path", "owned.txt",
                                    "--message-file", str(message), *extra)
                    payload = json.loads(proc.stdout)
                    self.assertEqual(proc.returncode, 2, proc.stdout)
                    self.assertEqual(payload["outcome"], "deferred")
                    self.assertEqual(payload["deferred"], reason)
                    self.assertIsNone(payload["committed"])
                    self.assertNotIn(url, proc.stdout)
                self.assertEqual(head_before, git_out(repo, "rev-parse", "HEAD"))
                self.assertEqual(index_before, (git_dir(repo) / "index").read_bytes())

    def test_deferred_reason_for_missing_message_labels(self):
        with FixtureDirectory() as tmp:
            repo, bad = self.bare_fixture(Path(tmp))
            proc = run_tool("--repo", str(repo), "--path", "owned.txt",
                            "--message-file", str(bad))
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["outcome"], "deferred")
            self.assertEqual(payload["deferred"],
                             "message-missing-reason-verify-constraint")

    def test_task_id_appends_task_id_trailer_to_commit(self):
        with FixtureDirectory() as tmp:
            repo, message = self.owned_fixture(Path(tmp))
            proc = run_tool("--repo", str(repo), "--path", "owned.txt",
                            "--message-file", str(message),
                            "--task-id", "vibe-task-0927")
            payload = json.loads(proc.stdout)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertEqual(payload["outcome"], "committed")
            self.assertEqual(payload["taskId"], "vibe-task-0927")
            body = git_out(repo, "log", "-1", "--pretty=%B").decode()
            self.assertIn("Reason: vibe fixture", body)
            self.assertIn("Task-Id: vibe-task-0927", body)

    def test_task_id_dry_run_shows_trailer_intent(self):
        with FixtureDirectory() as tmp:
            repo, message = self.owned_fixture(Path(tmp))
            proc = run_tool("--repo", str(repo), "--path", "owned.txt",
                            "--message-file", str(message),
                            "--task-id", "dry-run-task", "--dry-run")
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["outcome"], "plan")
            self.assertEqual(payload["plan"]["taskTrailer"],
                             "Task-Id: dry-run-task")
            steps = [s["step"] for s in payload["plan"]["steps"]]
            self.assertIn("message-trailer", steps)
            self.assertNotIn("doctor", payload)  # dry-run은 doctor 미호출

    def test_commit_without_task_id_leaves_message_untouched(self):
        with FixtureDirectory() as tmp:
            repo, message = self.owned_fixture(Path(tmp))
            proc = run_tool("--repo", str(repo), "--path", "owned.txt",
                            "--message-file", str(message))
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["outcome"], "committed")
            self.assertIsNone(payload["taskId"])
            body = git_out(repo, "log", "-1", "--pretty=%B").decode()
            self.assertNotIn("Task-Id:", body)

    def test_invalid_or_secret_like_task_id_defers_without_mutation(self):
        for bad in ("../escape", "white space", "sk-" + "A" * 40, "x" * 81):
            with self.subTest(kind=bad[:12]), FixtureDirectory() as tmp:
                repo, message = self.owned_fixture(Path(tmp))
                index_before = (git_dir(repo) / "index").read_bytes()
                proc = run_tool("--repo", str(repo), "--path", "owned.txt",
                                "--message-file", str(message),
                                "--task-id", bad)
                payload = json.loads(proc.stdout)
                self.assertEqual(proc.returncode, 2, proc.stdout)
                self.assertEqual(payload["deferred"], "invalid-task-id")
                self.assertNotIn(bad, proc.stdout)
                self.assertEqual(index_before,
                                 (git_dir(repo) / "index").read_bytes())

    def test_deferred_index_lock_carries_doctor_summary(self):
        with FixtureDirectory() as tmp:
            repo, message = self.owned_fixture(Path(tmp))
            lock = git_dir(repo) / "index.lock"
            lock.write_bytes(b"another tool owns this")
            proc = run_tool("--repo", str(repo), "--path", "owned.txt",
                            "--message-file", str(message))
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["outcome"], "deferred")
            self.assertEqual(payload["deferred"], "index-lock")
            self.assertIn("doctor", payload)
            self.assertIn("ok", payload["doctor"])
            if payload["doctor"]["ok"]:
                self.assertIn("decision", payload["doctor"])
                self.assertIn("issueCount", payload["doctor"])
            self.assertNotIn("publishReview", payload)
            self.assertEqual(b"another tool owns this", lock.read_bytes())

    def test_committed_payload_has_no_doctor_attach(self):
        with FixtureDirectory() as tmp:
            repo, message = self.owned_fixture(Path(tmp))
            proc = run_tool("--repo", str(repo), "--path", "owned.txt",
                            "--message-file", str(message))
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["outcome"], "committed")
            self.assertNotIn("doctor", payload)
            self.assertNotIn("publishReview", payload)

    def test_doctor_soft_fail_preserves_original_deferred(self):
        with FixtureDirectory() as tmp:
            repo, message = self.owned_fixture(Path(tmp))
            lock = git_dir(repo) / "index.lock"
            lock.write_bytes(b"foreign owner")
            buf = io.StringIO()
            with mock.patch.object(vibe, "_tool_json",
                                   return_value=(None, None)), \
                    contextlib.redirect_stdout(buf):
                code = vibe.main(["--repo", str(repo), "--path", "owned.txt",
                                  "--message-file", str(message)])
            payload = json.loads(buf.getvalue())
            self.assertEqual(code, 4)
            self.assertEqual(payload["outcome"], "deferred")
            self.assertEqual(payload["deferred"], "index-lock")
            self.assertFalse(payload["doctor"]["ok"])
            self.assertEqual(payload["doctor"]["reason"], "doctor-unavailable")
            self.assertEqual(b"foreign owner", lock.read_bytes())

    def test_attach_publish_review_only_when_flagged(self):
        with FixtureDirectory() as tmp:
            repo, message = self.owned_fixture(Path(tmp))
            lock = git_dir(repo) / "index.lock"
            lock.write_bytes(b"another tool owns this")
            buf = io.StringIO()
            with mock.patch.object(
                    vibe, "_tool_json",
                    return_value=({"verdict": "BLOCKED",
                                   "reasons": ["fixture-reason"]}, 1)) as tool, \
                    contextlib.redirect_stdout(buf):
                code = vibe.main(["--repo", str(repo), "--path", "owned.txt",
                                  "--message-file", str(message),
                                  "--attach-publish-review"])
            payload = json.loads(buf.getvalue())
            self.assertEqual(code, 4)
            self.assertEqual(payload["deferred"], "index-lock")
            self.assertEqual(payload["publishReview"]["verdict"], "BLOCKED")
            self.assertEqual(payload["publishReview"]["reasons"],
                             ["fixture-reason"])
            names = [call.args[0] for call in tool.call_args_list]
            self.assertEqual(names, ["git_doctor.py", "git_publish_review.py"])

    def ignored_tracked_fixture(self, repo: Path, name: str = "cache/blob.bin",
                                pattern: str = "cache/\n",
                                blob: bytes = b"ignored blob\x00\x01\x02") -> Path:
        """Commit a file, then ignore its directory: tracked AND ignored."""
        target = repo / name
        target.parent.mkdir(exist_ok=True)
        target.write_bytes(blob)
        git(repo, "add", "--", name)
        (repo / ".gitignore").write_text(pattern, encoding="utf-8")
        git(repo, "add", "--", ".gitignore")
        git(repo, "commit", "-m", "track soon-ignored blob")
        self.assertEqual(target.read_bytes(), blob)
        self.assertEqual(git_out(repo, "check-ignore", "--no-index",
                                 "--", name).strip(), name.encode())
        return target

    def test_untrack_ignored_commit_preserves_worktree_and_foreign_stage(self):
        with FixtureDirectory() as tmp:
            repo, message = self.owned_fixture(Path(tmp))
            target = self.ignored_tracked_fixture(repo)
            (repo / "foreign.txt").write_text("foreign\n", encoding="utf-8")
            git(repo, "add", "--", "foreign.txt")
            foreign_entry = git_out(repo, "ls-files", "--stage", "-z",
                                    "--", "foreign.txt")
            before_head = git_out(repo, "rev-parse", "HEAD")
            before_bytes = target.read_bytes()
            before_mtime = target.stat().st_mtime_ns
            proc = run_tool("--repo", str(repo), "--path", "cache/blob.bin",
                            "--message-file", str(message), "--untrack-ignored")
            payload = json.loads(proc.stdout)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertEqual(payload["outcome"], "committed")
            self.assertEqual(len(payload["committed"]), 40)
            # worktree file kept: identical bytes and mtime after the commit
            self.assertEqual(before_bytes, target.read_bytes())
            self.assertEqual(before_mtime, target.stat().st_mtime_ns)
            # commit delta is exactly one staged deletion of the selected path
            delta = git_out(repo, "diff", "--name-status", "-z", "HEAD~1", "HEAD")
            self.assertEqual(b"D\x00cache/blob.bin\x00", delta)
            self.assertNotEqual(before_head, git_out(repo, "rev-parse", "HEAD"))
            # index no longer tracks it; disk file stays and is still ignored
            self.assertEqual(b"", git_out(repo, "ls-files", "-z",
                                          "--", "cache/blob.bin"))
            self.assertTrue(target.is_file())
            self.assertEqual(git_out(repo, "check-ignore", "--no-index", "--",
                                     "cache/blob.bin").strip(), b"cache/blob.bin")
            # unrelated shared stage kept byte-identical
            self.assertEqual(foreign_entry,
                             git_out(repo, "ls-files", "--stage", "-z",
                                     "--", "foreign.txt"))

    def test_untrack_ignored_dry_run_counts_deletions_toward_cap(self):
        with FixtureDirectory() as tmp:
            repo, message = self.owned_fixture(Path(tmp))
            (repo / "ign").mkdir()
            tracked = [f"ign/u{i:02d}.bin"
                       for i in range(gate.MAX_COMMIT_DELETIONS + 1)]
            for name in tracked:
                (repo / name).write_text("payload\n", encoding="utf-8")
            git(repo, "add", "--", *tracked)
            (repo / ".gitignore").write_text("ign/\n", encoding="utf-8")
            git(repo, "add", "--", ".gitignore")
            git(repo, "commit", "-m", "track soon-ignored set")
            args = ["--repo", str(repo), "--message-file", str(message),
                    "--untrack-ignored", "--dry-run"]
            for name in tracked:
                args += ["--path", name]
            before_index = (git_dir(repo) / "index").read_bytes()
            proc = run_tool(*args)
            payload = json.loads(proc.stdout)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertEqual(payload["outcome"], "plan")
            self.assertIsNone(payload["committed"])
            # untrack mode counts every selected path as a deletion: cap+1 defers
            self.assertEqual(payload["deferred"], "blast-radius-deletions")
            plan = payload["plan"]
            self.assertTrue(plan["untrackIgnored"])
            self.assertEqual(plan["candidateDeletionCount"], len(tracked))
            self.assertEqual(plan["maxDeletions"], gate.MAX_COMMIT_DELETIONS)
            steps = [s["step"] for s in plan["steps"]]
            self.assertIn("untrack", steps)
            self.assertIn("--untrack-ignored",
                          plan["steps"][-1]["argv"])
            self.assertEqual(before_index,
                             (git_dir(repo) / "index").read_bytes())

    def test_untrack_ignored_rejects_strict_staging_flag_conflict(self):
        with FixtureDirectory() as tmp:
            repo, message = self.owned_fixture(Path(tmp))
            before_head = git_out(repo, "rev-parse", "HEAD")
            before_index = (git_dir(repo) / "index").read_bytes()
            proc = run_tool("--repo", str(repo), "--path", "owned.txt",
                            "--message-file", str(message),
                            "--untrack-ignored", "--strict-staging")
            payload = json.loads(proc.stdout)
            self.assertEqual(proc.returncode, 2, proc.stdout)
            self.assertEqual(payload["outcome"], "deferred")
            self.assertEqual(payload["deferred"],
                             "untrack-ignored-conflicts-strict-staging")
            self.assertIsNone(payload["committed"])
            self.assertEqual(before_head, git_out(repo, "rev-parse", "HEAD"))
            self.assertEqual(before_index,
                             (git_dir(repo) / "index").read_bytes())

    def test_untrack_ignored_refuses_nonignored_path_without_mutation(self):
        with FixtureDirectory() as tmp:
            repo, message = self.owned_fixture(Path(tmp))
            before_head = git_out(repo, "rev-parse", "HEAD")
            before_index = (git_dir(repo) / "index").read_bytes()
            before_bytes = (repo / "owned.txt").read_bytes()
            proc = run_tool("--repo", str(repo), "--path", "owned.txt",
                            "--message-file", str(message), "--untrack-ignored")
            payload = json.loads(proc.stdout)
            self.assertNotEqual(proc.returncode, 0, proc.stdout)
            self.assertEqual(payload["outcome"], "deferred")
            self.assertIsNotNone(payload["deferred"])
            self.assertIsNone(payload["committed"])
            self.assertEqual(before_head, git_out(repo, "rev-parse", "HEAD"))
            self.assertEqual(before_index,
                             (git_dir(repo) / "index").read_bytes())
            self.assertEqual(before_bytes, (repo / "owned.txt").read_bytes())

    def test_orchestrate_preserves_committed_sha_on_postcommit_failure(self):
        with FixtureDirectory() as tmp:
            repo, message = self.owned_fixture(Path(tmp))
            fake_sha = "a" * 40
            args = vibe.build_parser().parse_args([
                "--repo", str(repo), "--path", "owned.txt",
                "--message-file", str(message), "--preserve-foreign-staged",
            ])
            with mock.patch.object(gate, "commit_selected", return_value={
                "ok": False, "exit": 4, "reason": "committed-tree-changed-by-hook",
                "commit": fake_sha,
            }):
                res = vibe.orchestrate(args)
            self.assertEqual(res["outcome"], "deferred")
            self.assertEqual(res["committed"], fake_sha)
            self.assertEqual(res["deferred"], "committed-tree-changed-by-hook")

    def test_untrack_ignored_allows_untracking_ignored_pyc(self):
        with FixtureDirectory() as tmp:
            repo, message = self.owned_fixture(Path(tmp))
            pyc = repo / "scripts" / "__pycache__" / "mod.pyc"
            pyc.parent.mkdir(parents=True, exist_ok=True)
            pyc.write_bytes(b"\x00pyc")
            git(repo, "add", "-f", "--", "scripts/__pycache__/mod.pyc")
            git(repo, "commit", "-m", "seed pyc")
            (repo / ".gitignore").write_text("__pycache__/\n*.pyc\n", encoding="utf-8")
            git(repo, "add", "--", ".gitignore")
            git(repo, "commit", "-m", "ignore pyc")
            proc = run_tool("--repo", str(repo), "--path", "scripts/__pycache__/mod.pyc",
                            "--message-file", str(message), "--preserve-foreign-staged", "--untrack-ignored")
            payload = json.loads(proc.stdout)
            self.assertEqual(proc.returncode, 0, proc.stdout)
            self.assertEqual(payload["outcome"], "committed")
            self.assertTrue(pyc.is_file())


if __name__ == "__main__":
    unittest.main()
