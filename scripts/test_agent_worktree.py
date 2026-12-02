"""Exercise managed worktrees using isolated Git indexes and existing read-only objects."""
from contextlib import nullcontext
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parent))
from agent_worktree import WorktreeError, Worktrees, _canon_relpath, main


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

    def export_new_file(self, rel="payload-target.txt", content=b"worker payload\n"):
        target = Path(self.create()["path"]) / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
        return self.manager.export_patch("codex", "sol", [rel], self.directory / "export")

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

    def test_export_rejects_out_of_scope_dirty_change(self):
        target = Path(self.create()["path"]) / self.fixture_file
        original = target.read_bytes()
        changed = original + b"\n# out-of-scope\n"
        target.write_bytes(changed)
        with self.assertRaisesRegex(WorktreeError, "scope-drift"):
            self.manager.export_patch("codex", "sol", ["scripts/only-allowed.py"], self.directory / "export")
        self.assertEqual(target.read_bytes(), changed)
        self.assertFalse((self.directory / "export" / "manifest.json").exists())

    def test_tampered_payload_is_rejected_before_apply(self):
        exported = self.export_new_file()
        payload = Path(exported["manifest"]).parent / "files" / "payload-target.txt"
        payload.write_bytes(b"tampered payload\n")
        backup = self.directory / "backup"
        for dry_run in (True, False):
            with self.subTest(dry_run=dry_run), self.assertRaisesRegex(WorktreeError, "payload-hash-mismatch"):
                self.manager.apply_patch(exported["manifest"], backup, dry_run=dry_run)
        self.assertFalse((self.repo / "payload-target.txt").exists())
        self.assertFalse(backup.exists())

    def test_shifted_canonical_head_is_rejected_before_apply(self):
        exported = self.export_new_file()
        (self.repo / "shift.txt").write_bytes(b"shift\n")
        self.git(self.repo, "add", "--sparse", "shift.txt")
        self.git(self.repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "shift")
        backup = self.directory / "backup"
        for dry_run in (True, False):
            with self.subTest(dry_run=dry_run), self.assertRaisesRegex(WorktreeError, "canonical-base-changed"):
                self.manager.apply_patch(exported["manifest"], backup, dry_run=dry_run)
        self.assertFalse((self.repo / "payload-target.txt").exists())
        self.assertFalse(backup.exists())

    def test_foreign_staged_target_change_is_rejected_and_preserved(self):
        self.git(self.repo, "read-tree", "-mu", "HEAD")
        canonical = self.repo / self.fixture_file
        original = canonical.read_bytes()
        worktree_file = Path(self.create()["path"]) / self.fixture_file
        worktree_file.write_bytes(original + b"\n# worker postimage\n")
        exported = self.manager.export_patch("codex", "sol", [self.fixture_file], self.directory / "export")
        foreign = original + b"\n# foreign staged\n"
        canonical.write_bytes(foreign)
        self.git(self.repo, "add", "--sparse", self.fixture_file)
        canonical.write_bytes(original)
        self.assertEqual(self.git(self.repo, "diff", "--cached", "--name-only"), self.fixture_file)
        lease = nullcontext({"released": True})
        with patch("agent_worktree._canonical_source_lease", return_value=lease), \
                self.assertRaisesRegex(WorktreeError, "canonical-index-changed"):
            self.manager.apply_patch(exported["manifest"], self.directory / "backup")
        self.assertEqual(canonical.read_bytes(), original)
        self.assertEqual(self.git(self.repo, "diff", "--cached", "--name-only"), self.fixture_file)

    def test_foreign_staged_addition_is_rejected_and_preserved(self):
        self.git(self.repo, "read-tree", "-mu", "HEAD")
        rel = "created-target.txt"
        exported = self.export_new_file(rel)
        canonical = self.repo / rel
        canonical.write_bytes(b"foreign staged\n")
        self.git(self.repo, "add", "--sparse", rel)
        canonical.unlink()
        self.assertEqual(self.git(self.repo, "diff", "--cached", "--name-only"), rel)
        with patch("agent_worktree._canonical_source_lease", return_value=nullcontext({"released": True})), \
                self.assertRaisesRegex(WorktreeError, "canonical-index-changed"):
            self.manager.apply_patch(exported["manifest"], self.directory / "backup")
        self.assertFalse(canonical.exists())
        self.assertEqual(self.git(self.repo, "diff", "--cached", "--name-only"), rel)

    def test_export_rejects_reparse_target_path(self):
        rel = "payload-target.txt"
        target = Path(self.create()["path"]) / rel
        target.write_bytes(b"worker payload\n")
        with patch("agent_worktree._is_reparse", side_effect=lambda path: path == target), \
                self.assertRaisesRegex(WorktreeError, "reparse-path"):
            self.manager.export_patch("codex", "sol", [rel], self.directory / "export")

    def test_apply_rejects_reparse_payload_path(self):
        exported = self.export_new_file()
        payload = Path(exported["manifest"]).parent / "files" / "payload-target.txt"
        with patch("agent_worktree._is_reparse", side_effect=lambda path: path == payload), \
                self.assertRaisesRegex(WorktreeError, "reparse-path"):
            self.manager.apply_patch(exported["manifest"], self.directory / "backup", dry_run=True)

    def test_export_rejects_payload_copy_mismatch(self):
        rel = "payload-target.txt"
        target = Path(self.create()["path"]) / rel
        target.write_bytes(b"worker payload\n")
        copy_file = shutil.copy2

        def corrupt_copy(src, dst):
            copied = copy_file(src, dst)
            if Path(src) == target:
                Path(dst).write_bytes(b"corrupted payload\n")
            return copied

        with patch("agent_worktree.shutil.copy2", side_effect=corrupt_copy), \
                self.assertRaisesRegex(WorktreeError, "payload-copy-mismatch"):
            self.manager.export_patch("codex", "sol", [rel], self.directory / "export")

    def test_delete_postimage_foreign_directory_is_preserved(self):
        self.git(self.repo, "read-tree", "-mu", "HEAD")
        canonical = self.repo / self.fixture_file
        worktree_file = Path(self.create()["path"]) / self.fixture_file
        worktree_file.unlink()
        exported = self.manager.export_patch("codex", "sol", [self.fixture_file], self.directory / "export")
        self.assertEqual(exported["files"][0]["action"], "delete")
        real_unlink = Path.unlink

        def unlink_then_replace(path, *args, **kwargs):
            real_unlink(path, *args, **kwargs)
            if path == canonical:
                path.mkdir()

        with patch("agent_worktree._canonical_source_lease", return_value=nullcontext({"released": True})), \
                patch.object(Path, "unlink", autospec=True, side_effect=unlink_then_replace), \
                self.assertRaisesRegex(WorktreeError, "canonical-rollback-incomplete"):
            self.manager.apply_patch(exported["manifest"], self.directory / "backup")
        self.assertTrue(canonical.is_dir())

    def test_unrelated_foreign_dirty_and_staging_are_preserved(self):
        self.git(self.repo, "read-tree", "-mu", "HEAD")
        canonical = self.repo / self.fixture_file
        original = canonical.read_bytes()
        worktree_file = Path(self.create()["path"]) / self.fixture_file
        worktree_file.write_bytes(original + b"\n# worker postimage\n")
        exported = self.manager.export_patch("codex", "sol", [self.fixture_file], self.directory / "export")
        staged = self.repo / "staged-keep.txt"
        staged.write_bytes(b"keep staged\n")
        self.git(self.repo, "add", "--sparse", "staged-keep.txt")
        staged.write_bytes(b"keep staged\nkeep dirty\n")
        with patch("agent_worktree._canonical_source_lease", return_value=nullcontext({"released": True})):
            applied = self.manager.apply_patch(exported["manifest"], self.directory / "backup")
        self.assertEqual(applied["status"], "APPLIED")
        self.assertEqual(self.git(self.repo, "diff", "--cached", "--name-only"), "staged-keep.txt")
        self.assertEqual(staged.read_bytes(), b"keep staged\nkeep dirty\n")

    def test_create_target_with_foreign_directory_is_preimage_rejected(self):
        exported = self.export_new_file("created-target.txt")
        occupied = self.repo / "created-target.txt"
        occupied.mkdir()
        with patch("agent_worktree._canonical_source_lease", return_value=nullcontext({"released": True})), \
                self.assertRaisesRegex(WorktreeError, "canonical-preimage-changed"):
            self.manager.apply_patch(exported["manifest"], self.directory / "backup")
        self.assertTrue(occupied.is_dir())

    def test_canon_relpath_rejects_windows_path_confusion(self):
        for raw in ("C:drive-relative.txt", "NUL", "dir/CON", "dir/NUL.txt",
                    r"dir\trailing.", "dir/trailing ", "dir/bad:stream"):
            with self.subTest(raw=raw), self.assertRaisesRegex(WorktreeError, "invalid-allowed-path"):
                _canon_relpath(raw)
        self.assertEqual(_canon_relpath("MixedCase/한글-ß.txt"), "MixedCase/한글-ß.txt")

    def test_manifest_file_outside_allowed_paths_is_rejected(self):
        exported = self.export_new_file("allowed.txt", b"allowed payload\n")
        m_file = Path(exported["manifest"])
        manifest = json.loads(m_file.read_text(encoding="utf-8"))
        foreign_bytes = b"foreign payload\n"
        (m_file.parent / "files" / "foreign.txt").write_bytes(foreign_bytes)
        manifest["files"].append({
            "path": "foreign.txt",
            "action": "create",
            "canonicalDivergedAtExport": False,
            "canonicalPreimageSha256": None,
            "worktreePostimageSha256": hashlib.sha256(foreign_bytes).hexdigest(),
        })
        m_file.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        for dry_run in (True, False):
            with self.subTest(dry_run=dry_run), self.assertRaisesRegex(WorktreeError, "patch-path-out-of-scope"):
                self.manager.apply_patch(m_file, self.directory / "backup", dry_run=dry_run)
        self.assertFalse((self.repo / "foreign.txt").exists())
        self.assertFalse((self.repo / "allowed.txt").exists())

    def test_unicode_and_mixed_case_payload_round_trips(self):
        rel = "MixedCase/한글-ß.txt"
        content = "unicode payload 한글\n".encode("utf-8")
        exported = self.export_new_file(rel, content)
        self.assertTrue((Path(exported["manifest"]).parent / "files" / rel).is_file())
        with patch("agent_worktree._canonical_source_lease", return_value=nullcontext({"released": True})):
            applied = self.manager.apply_patch(exported["manifest"], self.directory / "backup")
        self.assertEqual(applied["status"], "APPLIED")
        self.assertEqual((self.repo / rel).read_bytes(), content)

    def test_second_file_drift_rolls_back_self_postimage(self):
        self.git(self.repo, "read-tree", "-mu", "HEAD")
        first = self.repo / self.fixture_file
        original = first.read_bytes()
        worktree = Path(self.create()["path"])
        (worktree / self.fixture_file).write_bytes(original + b"\n# first postimage\n")
        second = "zz_rollback_target.txt"
        (worktree / second).write_bytes(b"worker bytes\n")
        exported = self.manager.export_patch("codex", "sol", [self.fixture_file, second], self.directory / "export")
        copy_file = shutil.copy2

        def concurrent_change(src, dst):
            copied = copy_file(src, dst)
            if Path(src).name == second:
                (self.repo / second).write_bytes(b"external bytes\n")
            return copied

        with patch("agent_worktree._canonical_source_lease", return_value=nullcontext({"released": True})), \
                patch("agent_worktree.shutil.copy2", side_effect=concurrent_change), \
                self.assertRaisesRegex(WorktreeError, "canonical-preimage-changed:" + second):
            self.manager.apply_patch(exported["manifest"], self.directory / "backup")
        self.assertEqual(first.read_bytes(), original)
        self.assertEqual((self.repo / second).read_bytes(), b"external bytes\n")

    def test_rollback_preserves_foreign_modified_postimage(self):
        self.git(self.repo, "read-tree", "-mu", "HEAD")
        canonical = self.repo / self.fixture_file
        original = canonical.read_bytes()
        worktree_file = Path(self.create()["path"]) / self.fixture_file
        worktree_file.write_bytes(original + b"\n# worker postimage\n")
        exported = self.manager.export_patch("codex", "sol", [self.fixture_file], self.directory / "export")
        replace = os.replace

        def foreign_after_replace(src, dst):
            replace(src, dst)
            if Path(dst) == canonical:
                canonical.write_bytes(b"foreign concurrent bytes\n")

        with patch("agent_worktree._canonical_source_lease", return_value=nullcontext({"released": True})), \
                patch("agent_worktree.os.replace", side_effect=foreign_after_replace), \
                self.assertRaisesRegex(WorktreeError, "canonical-rollback-incomplete"):
            self.manager.apply_patch(exported["manifest"], self.directory / "backup")
        self.assertEqual(canonical.read_bytes(), b"foreign concurrent bytes\n")
        self.assertEqual((self.directory / "backup" / self.fixture_file).read_bytes(), original)

    def test_cli_list_and_invalid_input_return_codes(self):
        with patch("agent_worktree.Worktrees", return_value=self.manager):
            self.assertEqual(main(["list"]), 0)
            self.assertEqual(main(["new", "../outside", "sol"]), 1)


if __name__ == "__main__":
    unittest.main()
