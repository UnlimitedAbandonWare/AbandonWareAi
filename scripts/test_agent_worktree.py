"""Exercise managed worktrees using isolated Git indexes and existing read-only objects."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parent))
from agent_worktree import WorktreeError, Worktrees, main


class ManagedWorktreeTests(unittest.TestCase):
    """Use a sparse synthetic repository without commits, fetches or provider calls."""

    @classmethod
    def setUpClass(cls):
        source = Path(__file__).resolve().parents[1]
        cls.source_objects = Path(cls.git(source, "rev-parse", "--path-format=absolute", "--git-common-dir")) / "objects"
        cls.base = cls.git(source, "rev-parse", "HEAD")
        leaves = cls.git(source, "ls-tree", "--name-only", "HEAD").splitlines()
        cls.fixture_file = next(name for name in ("README.md", ".gitignore", "build.gradle.kts") if name in leaves)

    @staticmethod
    def git(repo, *args):
        result = subprocess.run(["git", "-C", str(repo), *args], capture_output=True,
                                text=True, encoding="utf-8", check=True)
        return result.stdout.strip()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="awx-u05-worktree-")
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name).resolve()
        self.repo = self.directory / "repo"
        self.repo.mkdir()
        self.git(self.repo, "init", "--quiet")
        # Borrow immutable objects; every ref, index and filesystem mutation is local.
        (self.repo / ".git/objects/info/alternates").write_text(str(self.source_objects).replace("\\", "/") + "\n", encoding="utf-8", newline="\n")
        self.git(self.repo, "update-ref", "refs/heads/main", self.base)
        self.git(self.repo, "symbolic-ref", "HEAD", "refs/heads/main")
        self.git(self.repo, "config", "core.sparseCheckout", "true")
        (self.repo / ".git/info/sparse-checkout").write_text(f"/{self.fixture_file}\n", encoding="utf-8", newline="\n")
        self.manager = Worktrees(self.repo, self.directory / "agents")

    def create(self, agent="codex", role="sol"):
        return self.manager.new(agent, role)

    def test_create_list_and_idempotent_reuse(self):
        first = self.create()
        self.assertEqual(first["status"], "CREATED")
        target = Path(first["path"])
        self.assertEqual(target, self.directory / "agents/codex-sol")
        self.assertEqual(self.git(target, "branch", "--show-current"), "codex/agent/codex-sol")
        self.assertEqual(self.git(target, "rev-parse", "HEAD"), self.base)
        self.assertEqual(self.git(target, "status", "--porcelain"), "")
        self.assertEqual(self.create()["status"], "REUSED")
        self.assertEqual(len(self.manager.list()["worktrees"]), 1)

    def test_remove_retains_branch_and_can_reattach(self):
        row = self.create()
        self.assertEqual(self.manager.remove("codex", "sol")["status"], "REMOVED")
        self.assertFalse(Path(row["path"]).exists())
        self.assertEqual(self.git(self.repo, "rev-parse", row["branch"]), self.base)
        self.assertEqual(self.create()["status"], "CREATED")
        self.assertEqual(self.manager.list()["worktrees"][0]["state"], "ACTIVE")

    def test_untracked_and_staged_changes_refuse_remove(self):
        row = self.create()
        target = Path(row["path"])
        file = target / "owned-fixture.txt"
        file.write_text("keep me\n", encoding="utf-8")
        with self.assertRaisesRegex(WorktreeError, "dirty-worktree"):
            self.manager.remove("codex", "sol")
        self.git(target, "add", "--sparse", "--", "owned-fixture.txt")
        with self.assertRaisesRegex(WorktreeError, "dirty-worktree"):
            self.manager.remove("codex", "sol")
        self.assertEqual(file.read_text(encoding="utf-8"), "keep me\n")

    def test_tracked_deletion_refuses_remove(self):
        target = Path(self.create()["path"])
        (target / self.fixture_file).unlink()
        with self.assertRaisesRegex(WorktreeError, "dirty-worktree"):
            self.manager.remove("codex", "sol")

    def test_ignored_files_also_refuse_remove(self):
        target = Path(self.create()["path"])
        info = self.repo / ".git/info/exclude"
        with info.open("a", encoding="utf-8") as stream:
            stream.write("\nprivate-u05-fixture/\n")
        private = target / "private-u05-fixture"
        private.mkdir()
        (private / "keep.txt").write_text("private fixture", encoding="utf-8")
        with self.assertRaisesRegex(WorktreeError, "dirty-worktree"):
            self.manager.remove("codex", "sol")
        self.assertTrue(private.is_dir())

    def test_foreign_owner_record_refuses_remove(self):
        self.create()
        record = self.manager.registry / "codex-sol.json"
        data = json.loads(record.read_text(encoding="utf-8"))
        data["owner"] = "another-os-user"
        record.write_text(json.dumps(data), encoding="utf-8")
        with self.assertRaisesRegex(WorktreeError, "ownership-mismatch"):
            self.manager.remove("codex", "sol")

    def test_foreign_agent_record_refuses_reuse(self):
        self.create("a-b", "c")
        with self.assertRaisesRegex(WorktreeError, "ownership-mismatch"):
            self.create("a", "b-c")

    def test_unowned_directory_and_branch_refuse_create(self):
        self.manager.root.mkdir()
        target = self.manager.root / "codex-sol"
        target.mkdir()
        with self.assertRaisesRegex(WorktreeError, "unowned-path"):
            self.create()
        target.rmdir()
        self.git(self.repo, "branch", "codex/agent/codex-sol", self.base)
        with self.assertRaisesRegex(WorktreeError, "unowned-branch"):
            self.create()

    def test_no_record_never_removes_existing_tree(self):
        target = Path(self.create()["path"])
        (self.manager.registry / "codex-sol.json").unlink()
        with self.assertRaisesRegex(WorktreeError, "ownership-record-missing"):
            self.manager.remove("codex", "sol")
        self.assertTrue(target.is_dir())

    def test_branch_switch_refuses_remove(self):
        target = Path(self.create()["path"])
        self.git(target, "symbolic-ref", "HEAD", "refs/heads/main")
        with self.assertRaisesRegex(WorktreeError, "branch-mismatch"):
            self.manager.remove("codex", "sol")

    def test_locked_worktree_refuses_remove(self):
        target = Path(self.create()["path"])
        self.git(self.repo, "worktree", "lock", "--reason", "synthetic-owner", str(target))
        with self.assertRaisesRegex(WorktreeError, "locked-worktree"):
            self.manager.remove("codex", "sol")

    def test_invalid_names_have_no_worktree_side_effects(self):
        for name in ("../outside", "--force", "a/b", "", "a b", "a" * 65):
            with self.subTest(name=name), self.assertRaises(WorktreeError):
                self.create(name)
        self.assertFalse(self.manager.root.exists())

    def test_root_inside_repository_is_refused(self):
        with self.assertRaisesRegex(WorktreeError, "unsafe-root"):
            Worktrees(self.repo, self.repo / "agents")

    def test_tool_can_run_from_a_managed_worktree(self):
        target = Path(self.create()["path"])
        sibling = Worktrees(target, self.manager.root)
        self.assertEqual(sibling.new("devin", "harness")["status"], "CREATED")
        self.assertEqual(len(sibling.list()["worktrees"]), 2)
        with self.assertRaisesRegex(WorktreeError, "executing-worktree"):
            sibling.remove("codex", "sol")

    def test_preexisting_temp_record_is_preserved(self):
        identity = self.manager._identity("codex", "sol")
        self.manager.registry.mkdir()
        record = self.manager._record_path(identity)
        import os
        temp = record.with_suffix(f".{os.getpid()}.tmp")
        temp.write_text("another writer", encoding="utf-8")
        with self.assertRaises(FileExistsError):
            self.manager._save(identity, identity)
        self.assertEqual(temp.read_text(encoding="utf-8"), "another writer")

    def test_main_index_lock_does_not_block_create(self):
        # worktree add takes no main-index lock, so a lingering one only
        # reports — and is never touched.
        lock = self.repo / ".git/index.lock"
        lock.write_text("synthetic owner", encoding="utf-8")
        self.assertEqual(self.create()["status"], "CREATED")
        self.assertEqual(lock.read_text(encoding="utf-8"), "synthetic owner")

    def test_worktree_index_lock_blocks_create_until_timeout(self):
        admin = self.repo / ".git/worktrees/codex-sol"
        admin.mkdir(parents=True)
        lock = admin / "index.lock"
        lock.write_text("synthetic owner", encoding="utf-8")
        with patch("agent_worktree.time.monotonic", side_effect=[0, 601]), self.assertRaisesRegex(WorktreeError, "index-lock-timeout"):
            self.create()
        self.assertEqual(lock.read_text(encoding="utf-8"), "synthetic owner")

    def test_worktree_index_lock_blocks_remove_until_timeout(self):
        row = self.create()
        index = Path(self.git(Path(row["path"]), "rev-parse", "--path-format=absolute", "--git-path", "index"))
        lock = Path(str(index) + ".lock")
        lock.write_text("synthetic owner", encoding="utf-8")
        with patch("agent_worktree.time.monotonic", side_effect=[0, 601]), self.assertRaisesRegex(WorktreeError, "index-lock-timeout"):
            self.manager.remove("codex", "sol")
        self.assertEqual(lock.read_text(encoding="utf-8"), "synthetic owner")

    def test_aged_manager_lock_with_unknown_owner_is_retained(self):
        self.manager.registry.mkdir()
        lock = self.manager.registry / "manager.lock"
        lock.write_text("synthetic owner", encoding="utf-8")
        old = time.time() - 7200
        os.utime(lock, (old, old))
        with self.assertRaisesRegex(WorktreeError, "manager-busy"):
            self.create()
        self.assertEqual(lock.read_text(encoding="utf-8"), "synthetic owner")

    def test_aged_manager_lock_with_live_legacy_pid_is_retained(self):
        self.manager.registry.mkdir()
        lock = self.manager.registry / "manager.lock"
        lock.write_text(str(os.getpid()), encoding="utf-8")
        old = time.time() - 7200
        os.utime(lock, (old, old))
        with self.assertRaisesRegex(WorktreeError, "manager-busy"):
            self.create()
        self.assertEqual(lock.read_text(encoding="utf-8"), str(os.getpid()))

    def save_failed_record(self):
        identity = self.manager._identity("codex", "sol")
        self.manager.registry.mkdir(exist_ok=True)
        self.manager._save(identity, {**identity, "base": self.base,
                                      "state": "FAILED"})
        return identity

    def test_failed_record_retries_creation(self):
        self.save_failed_record()
        self.assertEqual(self.create()["status"], "CREATED")

    def test_failed_record_with_retained_branch_reattaches(self):
        self.git(self.repo, "branch", "codex/agent/codex-sol", self.base)
        self.save_failed_record()
        result = self.create()
        self.assertEqual(result["status"], "CREATED")
        self.assertEqual(self.git(Path(result["path"]), "branch", "--show-current"),
                         "codex/agent/codex-sol")

    def test_failed_record_adopts_registered_live_tree(self):
        self.create()
        identity = self.manager._identity("codex", "sol")
        record = self.manager._read_record(identity)
        record["state"] = "FAILED"
        self.manager._save(identity, record)
        self.assertEqual(self.create()["status"], "REUSED")

    def test_failed_record_empty_leftover_is_reclaimed(self):
        identity = self.save_failed_record()
        Path(identity["path"]).mkdir(parents=True)
        self.assertEqual(self.create()["status"], "CREATED")

    def test_failed_record_nonempty_leftover_refuses(self):
        identity = self.save_failed_record()
        stray = Path(identity["path"])
        stray.mkdir(parents=True)
        (stray / "left.txt").write_text("x", encoding="utf-8")
        with self.assertRaisesRegex(WorktreeError, "failed-leftover-path"):
            self.create()
        self.assertTrue((stray / "left.txt").exists())

    def test_repair_subcommand_prunes_failed_record(self):
        self.save_failed_record()
        result = self.manager.repair("codex", "sol")
        self.assertEqual(result["status"], "REPAIRED-REMOVED")
        self.assertTrue(result["repairPruned"])
        with self.assertRaisesRegex(WorktreeError, "nothing-to-repair"):
            self.manager.repair("codex", "sol")

    def test_list_and_reused_report_base_vs_head_drift(self):
        self.create()
        row = self.manager.list()["worktrees"][0]
        self.assertEqual(row["baseBehindHead"], 0)
        self.assertEqual(row["baseVsHead"], "current")
        (self.repo / self.fixture_file).write_bytes(b"drift\n")
        self.git(self.repo, "add", self.fixture_file)
        self.git(self.repo, "-c", "user.name=t", "-c", "user.email=t@t",
                 "commit", "-qm", "drift")
        row = self.manager.list()["worktrees"][0]
        self.assertEqual(row["baseBehindHead"], 1)
        self.assertEqual(row["baseVsHead"], "behind")
        reused = self.create()
        self.assertEqual(reused["status"], "REUSED")
        self.assertEqual(reused["baseBehindHead"], 1)

    def test_git_calls_strip_ambient_env_and_use_no_optional_locks(self):
        captured = {}
        original = subprocess.run
        def spy(*args, **kwargs):
            captured["argv"] = args[0]
            captured["env"] = kwargs.get("env")
            return original(*args, **kwargs)
        with patch.dict(os.environ, {"GIT_DIR": "x", "GIT_INDEX_FILE": "y"}), \
                patch("agent_worktree.subprocess.run", side_effect=spy):
            self.manager._git("version")
        self.assertNotIn("GIT_DIR", captured["env"])
        self.assertNotIn("GIT_INDEX_FILE", captured["env"])
        self.assertEqual("0", captured["env"]["GIT_OPTIONAL_LOCKS"])
        self.assertIn("--no-optional-locks", captured["argv"])

    def test_manager_lock_is_never_deleted_by_another_request(self):
        self.manager.registry.mkdir()
        lock = self.manager.registry / "manager.lock"
        lock.write_text("synthetic owner", encoding="utf-8")
        with self.assertRaisesRegex(WorktreeError, "manager-busy"):
            self.create()
        self.assertEqual(lock.read_text(encoding="utf-8"), "synthetic owner")

    def test_record_path_tampering_refuses_remove(self):
        self.create()
        record = self.manager.registry / "codex-sol.json"
        data = json.loads(record.read_text(encoding="utf-8"))
        data["path"] = str(self.directory / "foreign")
        record.write_text(json.dumps(data), encoding="utf-8")
        with self.assertRaisesRegex(WorktreeError, "ownership-mismatch"):
            self.manager.remove("codex", "sol")

    def test_reparse_component_refused_before_git_mutation(self):
        # Portable unit probe; Windows junction behavior is checked separately.
        with patch("agent_worktree._is_reparse", side_effect=lambda p: p == self.manager.root):
            self.manager.root.mkdir()
            with self.assertRaisesRegex(WorktreeError, "reparse-path"):
                self.create()

    def test_failed_git_add_is_not_reported_created(self):
        original = self.manager._git
        def fail_add(*args, **kwargs):
            if args[:2] == ("worktree", "add"):
                raise WorktreeError("git-failed:worktree:128")
            return original(*args, **kwargs)
        with patch.object(self.manager, "_git", side_effect=fail_add), self.assertRaises(WorktreeError):
            self.create()
        record = json.loads((self.manager.registry / "codex-sol.json").read_text(encoding="utf-8"))
        self.assertEqual(record["state"], "FAILED")

    def test_cli_list_and_invalid_input_return_codes(self):
        with patch("agent_worktree.Worktrees", return_value=self.manager):
            self.assertEqual(main(["list"]), 0)
            self.assertEqual(main(["new", "../outside", "sol"]), 1)


if __name__ == "__main__":
    unittest.main()
