"""Actual CLI and existing PS1 lease boundaries in disposable synthetic roots."""
import difflib
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1] if Path(__file__).parent.name == "scripts" else Path(__file__).resolve().parents[5]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT))
from scripts import test_scoped_blocker_recovery as fixtures
import agent_scope_lease as scope

WRITER = Path(os.environ.get("STARDUST_SAFE_APPLY", str(ROOT / "scripts/safe_apply_patch.py")))
spec = importlib.util.spec_from_file_location("safe_apply_candidate", WRITER)
writer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(writer)


class SafeApplyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="safe-apply-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        shutil.copytree(Path(fixtures._empty_git_template().name) / ".git", self.root / ".git")
        subprocess.run([writer.find_git(None), "-C", str(self.root), "config", "core.autocrlf", "false"],
                       check=True, capture_output=True)
        (self.root / "__patch_drop__").mkdir()
        self.file = self.root / "main/a.txt"
        self.file.parent.mkdir()
        self.file.write_bytes(b"before\n")
        self.diff = self.root / "fixture.diff"
        self.manifest = self.root / "targets.json"
        self.context = []
        self.make_patch({"main/a.txt": (b"before\n", b"after\n")})

    def make_patch(self, changes):
        sections = []
        for rel, (before, after) in changes.items():
            section = "diff --git a/%s b/%s\n" % (rel, rel)
            if before is None:
                section += "new file mode 100644\n"
            elif after is None:
                section += "deleted file mode 100644\n"
            section += "".join(difflib.unified_diff((before or b"").decode().splitlines(True),
                               (after or b"").decode().splitlines(True),
                               fromfile="a/" + rel if before is not None else "/dev/null",
                               tofile="b/" + rel if after is not None else "/dev/null", n=50))
            sections.append(section)
        self.diff.write_text("".join(sections), encoding="utf-8")

    def lease(self, targets=("main/a.txt",)):
        rows = []
        for rel in targets:
            path = self.root / rel
            rows.append({"path": rel, "sha256": hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None})
        self.manifest.write_text(json.dumps({"targets": rows}), encoding="utf-8")
        result = scope.run_ps(self.root, "begin", topic="fixture", owner="fixture-owner",
                              manifest=self.manifest, want_json=True)
        self.assertEqual(result.returncode, 0, result.stdout[-500:])
        receipt = scope.parse_json_lines(result.stdout)
        self.lease_path = self.root / "__patch_drop__/source-edit-locks/fixture.lock/lease.json"
        self.context = ["--base-manifest", str(self.manifest), "--source-lease",
                        "__patch_drop__/source-edit-locks/fixture.lock/lease.json", "--source-owner",
                        "fixture-owner", "--source-fingerprint", receipt["fingerprint"]]
        def release():
            if self.lease_path.is_file():
                raw = self.lease_path.read_bytes()
                row = json.loads(raw)
                scope.run_ps(self.root, "end", topic="fixture", owner=row["ownerId"],
                             fingerprint=hashlib.sha256(raw).hexdigest())
        self.addCleanup(release)

    def args(self, *extra):
        return ["--repo", str(self.root), "--patch", str(self.diff), "--json", *self.context, *extra]

    def invoke(self, *extra):
        env = dict(os.environ)
        env["PYTHONPATH"] = str(ROOT / "scripts")
        result = subprocess.run([sys.executable, "-B", str(WRITER), *self.args(*extra)],
                                capture_output=True, text=True, timeout=30, env=env)
        return result.returncode, json.loads(result.stdout)

    def in_process(self):
        import io
        output = io.StringIO()
        with patch("sys.stdout", output):
            code = writer.main(self.args())
        return code, json.loads(output.getvalue())

    def test_unleased_source_rejected(self):
        code, result = self.invoke()
        self.assertNotEqual(code, 0, result)
        self.assertFalse(result["applied"])
        self.assertEqual(self.file.read_bytes(), b"before\n")

    def test_check_only_needs_no_lease_and_never_writes(self):
        code, result = self.invoke("--check-only")
        self.assertEqual(code, 0, result)
        self.assertTrue(result["checkOnly"])
        self.assertFalse(result["applied"])
        self.assertEqual(self.file.read_bytes(), b"before\n")

    def test_missing_patch_preserves_usage_error_exit(self):
        self.diff.unlink()
        code, result = self.invoke("--check-only")
        self.assertEqual(code, 2, result)
        self.assertFalse(result["applied"])
        self.assertEqual(self.file.read_bytes(), b"before\n")

    def test_owned_cli_apply_keeps_lease_and_index(self):
        self.lease()
        lease_before = self.lease_path.read_bytes()
        index = self.root / ".git/index"
        index_before = index.read_bytes() if index.is_file() else None
        code, result = self.invoke()
        self.assertEqual(code, 0, result)
        self.assertTrue(result["applied"])
        self.assertEqual(self.file.read_bytes(), b"after\n")
        self.assertEqual(self.lease_path.read_bytes(), lease_before)
        self.assertEqual(index.read_bytes() if index.is_file() else None, index_before)

    def test_owned_apply_honors_local_git_eol_without_index_write(self):
        subprocess.run([writer.find_git(None), "-C", str(self.root), "config", "core.autocrlf", "true"],
                       check=True, capture_output=True)
        self.lease()
        code, result = self.invoke()
        self.assertEqual(code, 0, result)
        self.assertEqual(self.file.read_bytes(), b"after\r\n")

    def test_foreign_owner_rejected(self):
        self.lease()
        self.context[self.context.index("--source-owner") + 1] = "different-synthetic-owner"
        code, result = self.invoke()
        self.assertNotEqual(code, 0, result)
        self.assertEqual(self.file.read_bytes(), b"before\n")

    def test_old_fingerprint_rejected(self):
        self.lease()
        self.context[-1] = "0" * 64
        code, result = self.invoke()
        self.assertNotEqual(code, 0, result)
        self.assertEqual(self.file.read_bytes(), b"before\n")

    def test_preimage_drift_rejected(self):
        self.lease()
        self.file.write_bytes(b"foreign-before-call\n")
        code, result = self.invoke()
        self.assertNotEqual(code, 0, result)
        self.assertEqual(self.file.read_bytes(), b"foreign-before-call\n")

    def test_manifest_extra_protected_path_never_reaches_ps1_reader(self):
        self.lease()
        data = json.loads(self.manifest.read_text())
        data["targets"].append({"path": ".env.synthetic-private", "sha256": None})
        self.manifest.write_text(json.dumps(data))
        with patch.object(writer.scope, "run_ps", side_effect=AssertionError("protected manifest reached authority reader")):
            code, result = self.in_process()
        self.assertNotEqual(code, 0, result)
        self.assertEqual(self.file.read_bytes(), b"before\n")

    def test_malformed_lease_returns_json_rejection(self):
        self.lease()
        original = self.lease_path.read_bytes()
        try:
            self.lease_path.write_bytes(b"[]")
            self.context[-1] = hashlib.sha256(b"[]").hexdigest()
            code, result = self.invoke()
            self.assertNotEqual(code, 0, result)
            self.assertFalse(result["applied"])
            self.assertEqual(self.file.read_bytes(), b"before\n")
        finally:
            self.lease_path.write_bytes(original)

    def test_preview_uses_uncommitted_worktree_attributes(self):
        (self.root / ".gitattributes").write_bytes(b"main/*.txt text eol=crlf\n")
        self.lease()
        code, result = self.invoke()
        self.assertEqual(code, 0, result)
        self.assertEqual(self.file.read_bytes(), b"after\r\n")

    def test_create_and_delete_use_declared_null_pins(self):
        self.make_patch({"main/a.txt": (b"before\n", None), "main/new.txt": (None, b"created\n")})
        self.lease(("main/a.txt", "main/new.txt"))
        code, result = self.invoke()
        self.assertEqual(code, 0, result)
        self.assertFalse(self.file.exists())
        self.assertEqual((self.root / "main/new.txt").read_bytes(), b"created\n")

    def test_rename_requires_both_sides_and_preserves_bytes(self):
        self.diff.write_text("diff --git a/main/a.txt b/main/renamed.txt\n"
                             "similarity index 100%\nrename from main/a.txt\nrename to main/renamed.txt\n", encoding="utf-8")
        self.lease(("main/a.txt", "main/renamed.txt"))
        code, result = self.invoke()
        self.assertEqual(code, 0, result)
        self.assertFalse(self.file.exists())
        self.assertEqual((self.root / "main/renamed.txt").read_bytes(), b"before\n")

    def test_rename_undeclared_source_rejected(self):
        self.diff.write_text("diff --git a/main/a.txt b/main/renamed.txt\n"
                             "similarity index 100%\nrename from main/a.txt\nrename to main/renamed.txt\n", encoding="utf-8")
        self.lease(("main/renamed.txt",))
        code, result = self.invoke()
        self.assertNotEqual(code, 0, result)
        self.assertEqual(self.file.read_bytes(), b"before\n")
        self.assertFalse((self.root / "main/renamed.txt").exists())

    def two_files(self):
        (self.root / "main/b.txt").write_bytes(b"second-before\n")
        self.make_patch({"main/a.txt": (b"before\n", b"after\n"),
                         "main/b.txt": (b"second-before\n", b"second-after\n")})
        self.lease(("main/a.txt", "main/b.txt"))

    def test_failed_second_apply_restores_only_our_first_write(self):
        self.two_files()
        original = writer.section_apply
        calls = []
        def failing(git, repo, text):
            if Path(repo) == self.root:
                calls.append(True)
                if len(calls) == 2:
                    return 1, "synthetic failure"
            return original(git, repo, text)
        with patch.object(writer, "section_apply", side_effect=failing):
            code, result = self.in_process()
        self.assertEqual(code, 3, result)
        self.assertEqual(result["restoredTargets"], ["main/a.txt"])
        self.assertEqual(self.file.read_bytes(), b"before\n")
        self.assertEqual((self.root / "main/b.txt").read_bytes(), b"second-before\n")

    def test_rollback_preserves_later_foreign_bytes(self):
        self.two_files()
        original = writer.section_apply
        calls = []
        def failing(git, repo, text):
            if Path(repo) == self.root:
                calls.append(True)
                if len(calls) == 2:
                    self.file.write_bytes(b"foreign-later\n")
                    return 1, "synthetic failure"
            return original(git, repo, text)
        with patch.object(writer, "section_apply", side_effect=failing):
            code, result = self.in_process()
        self.assertNotEqual(code, 0, result)
        self.assertEqual(self.file.read_bytes(), b"foreign-later\n")
        self.assertIn("main/a.txt", result["rollbackDeferred"])

    def test_ownership_loss_defers_rollback_and_further_writes(self):
        self.two_files()
        original = writer.section_apply
        calls = []
        def losing(git, repo, text):
            if Path(repo) == self.root:
                calls.append(True)
                if len(calls) == 2:
                    row = json.loads(self.lease_path.read_text())
                    row["ownerId"] = "synthetic-new-owner"
                    self.lease_path.write_text(json.dumps(row))
                    return 1, "synthetic loss"
            return original(git, repo, text)
        with patch.object(writer, "section_apply", side_effect=losing):
            code, result = self.in_process()
        self.assertNotEqual(code, 0, result)
        self.assertEqual(self.file.read_bytes(), b"after\n")
        self.assertEqual((self.root / "main/b.txt").read_bytes(), b"second-before\n")
        self.assertIn("main/a.txt", result["rollbackDeferred"])

    def test_three_way_preserves_existing_foreign_hunk(self):
        base = b"".join(("line-%d\n" % i).encode() for i in range(20))
        patched = base.replace(b"line-0\n", b"patch-first\n")
        current = base.replace(b"line-19\n", b"foreign-last\n")
        self.file.write_bytes(current)
        self.make_patch({"main/a.txt": (base, patched)})
        old = subprocess.check_output([writer.find_git(None), "-C", str(self.root), "hash-object", "-w", "--stdin"], input=base).decode().strip()
        text = self.diff.read_text()
        self.diff.write_text(text.replace("--- a/", "index " + old + ".." + "1" * 40 + "\n--- a/", 1))
        self.lease()
        code, result = self.invoke()
        self.assertEqual(code, 0, result)
        self.assertEqual(result["methods"]["main/a.txt"], "3way")
        self.assertEqual(self.file.read_bytes(), patched.replace(b"line-19\n", b"foreign-last\n"))

    def test_protected_target_and_traversal_rejected_before_read(self):
        for name in (".env.synthetic-private", "../outside.txt", ".GIT/config"):
            with self.subTest(path=name):
                self.make_patch({name: (b"before\n", b"after\n")})
                code, result = self.invoke("--check-only")
                self.assertNotEqual(code, 0, result)
                self.assertFalse(result["applied"])

    def test_protected_manifest_input_is_never_read_in_check_only(self):
        protected = self.root / ".env.synthetic-private"
        protected.write_bytes(b'{"targets":[]}')
        self.context = ["--base-manifest", str(protected), "--check-only"]
        original, reads = Path.open, []
        def observed(path, *args, **kwargs):
            if path == protected:
                reads.append(True)
            return original(path, *args, **kwargs)
        with patch.object(Path, "open", observed):
            code, result = self.in_process()
        self.assertEqual(reads, [], "protected manifest was consumed")
        self.assertNotEqual(code, 0, result)
        self.assertEqual(self.file.read_bytes(), b"before\n")

    def test_protected_patch_input_is_never_read(self):
        protected = self.root / ".env.synthetic-private"
        protected.write_bytes(self.diff.read_bytes())
        self.diff = protected
        self.context = ["--check-only"]
        original, reads = Path.open, []
        def observed(path, *args, **kwargs):
            if path == protected:
                reads.append(True)
            return original(path, *args, **kwargs)
        with patch.object(Path, "open", observed):
            code, result = self.in_process()
        self.assertEqual(reads, [], "protected patch was consumed")
        self.assertNotEqual(code, 0, result)

    def test_exit_zero_with_denied_guard_receipt_is_rejected(self):
        from types import SimpleNamespace
        self.lease()
        denied = SimpleNamespace(returncode=0, stdout='{"allowed":false,"operation":"worktree-edit","repositoryWideHold":false}', stderr="")
        with patch.object(writer.scope, "run_ps", return_value=denied):
            code, result = self.in_process()
        self.assertNotEqual(code, 0, result)
        self.assertEqual(self.file.read_bytes(), b"before\n")

    def test_markdown_artifact_keeps_existing_lease_free_policy(self):
        path = self.root / "docs/note.md"
        path.parent.mkdir()
        path.write_bytes(b"before\n")
        self.make_patch({"docs/note.md": (b"before\n", b"after\n")})
        code, result = self.invoke()
        self.assertEqual(code, 0, result)
        self.assertEqual(path.read_bytes(), b"after\n")


    def _plain_pair(self, first="main/a.txt", new_source=False):
        """Build a standard multi-file unified diff entirely inside this disposable root."""
        for name in ([first] if new_source else [first, "main/b.txt"]):
            target = self.root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b"before\n")
        self.make_patch({first: (b"before\n", b"after\n"),
                         "main/b.txt": (None if new_source else b"before\n", b"after\n")})
        self.diff.write_text("".join(line for line in self.diff.read_text(encoding="utf-8").splitlines(True)
                                     if not line.startswith(("diff --git ", "new file mode "))), encoding="utf-8")

    def test_plain_artifact_prefix_rejects_unleased_existing_source(self):
        self._plain_pair("docs/synthetic.md")
        code, result = self.invoke()
        self.assertNotEqual(code, 0, result)
        self.assertEqual((self.root / "docs/synthetic.md").read_bytes(), b"before\n")
        self.assertEqual((self.root / "main/b.txt").read_bytes(), b"before\n")

    def test_plain_artifact_prefix_rejects_unleased_source_creation(self):
        self._plain_pair("docs/synthetic.md", new_source=True)
        code, result = self.invoke()
        self.assertNotEqual(code, 0, result)
        self.assertEqual((self.root / "docs/synthetic.md").read_bytes(), b"before\n")
        self.assertFalse((self.root / "main/b.txt").exists())

    def test_plain_first_lease_does_not_cover_second_source(self):
        self._plain_pair()
        self.lease(("main/a.txt",))
        code, result = self.invoke()
        self.assertNotEqual(code, 0, result)
        self.assertEqual(self.file.read_bytes(), b"before\n")
        self.assertEqual((self.root / "main/b.txt").read_bytes(), b"before\n")

    def test_plain_owned_two_source_patch_reports_all_targets(self):
        self._plain_pair()
        self.lease(("main/a.txt", "main/b.txt"))
        code, result = self.invoke()
        self.assertEqual(code, 0, result)
        self.assertEqual(set(result["targets"]), {"main/a.txt", "main/b.txt"})
        self.assertEqual(set(result["postSha256"]), {"main/a.txt", "main/b.txt"})
        self.assertEqual(self.file.read_bytes(), b"after\n")
        self.assertEqual((self.root / "main/b.txt").read_bytes(), b"after\n")

    def test_plain_check_only_reports_all_targets_without_mutation(self):
        self._plain_pair()
        code, result = self.invoke("--check-only")
        self.assertEqual(code, 0, result)
        self.assertEqual(set(result["targets"]), {"main/a.txt", "main/b.txt"})
        self.assertEqual(self.file.read_bytes(), b"before\n")
        self.assertEqual((self.root / "main/b.txt").read_bytes(), b"before\n")

    def test_plain_owned_patch_may_create_declared_second_source(self):
        self._plain_pair(new_source=True)
        self.lease(("main/a.txt", "main/b.txt"))
        code, result = self.invoke()
        self.assertEqual(code, 0, result)
        self.assertEqual(set(result["targets"]), {"main/a.txt", "main/b.txt"})
        self.assertEqual(self.file.read_bytes(), b"after\n")
        self.assertEqual((self.root / "main/b.txt").read_bytes(), b"after\n")

    def test_plain_hunk_header_like_body_stays_content(self):
        before, after = b"-- a/not-a-file\n", b"++ b/not-a-file\n"
        self.file.write_bytes(before)
        self.make_patch({"main/a.txt": (before, after)})
        self.diff.write_text("".join(line for line in self.diff.read_text(encoding="utf-8").splitlines(True)
                                     if not line.startswith("diff --git ")), encoding="utf-8")
        self.lease()
        code, result = self.invoke()
        self.assertEqual(code, 0, result)
        self.assertEqual(result["targets"], ["main/a.txt"])
        self.assertEqual(self.file.read_bytes(), after)

    def test_git_inventory_catches_hidden_target_if_section_splitter_fails(self):
        self._plain_pair("docs/synthetic.md", new_source=True)
        with patch.object(writer, "_file_parts", return_value=[self.diff.read_text(encoding="utf-8")]):
            code, result = self.in_process()
        self.assertEqual(code, 6, result)
        self.assertEqual(result["error"], "diff-inventory-target-mismatch")
        self.assertEqual((self.root / "docs/synthetic.md").read_bytes(), b"before\n")
        self.assertFalse((self.root / "main/b.txt").exists())

    def test_strict_base_is_default_when_source_lease_passed(self):
        self.lease()
        (self.root / "extra.txt").write_bytes(b"live\n")
        code, result = self.invoke("--base", "extra.txt=" + "0" * 64)
        self.assertEqual(code, 5, result)
        self.assertFalse(result["applied"])
        self.assertTrue(result["staleBase"])
        self.assertEqual(self.file.read_bytes(), b"before\n")

    def test_base_drift_without_lease_stays_warning_only(self):
        self.context = ["--base", "main/a.txt=" + "0" * 64]
        code, result = self.invoke("--check-only")
        self.assertEqual(code, 0, result)
        self.assertTrue(result["staleBase"])
        self.assertEqual(self.file.read_bytes(), b"before\n")

    def test_git_calls_strip_ambient_git_env(self):
        captured = []
        original = subprocess.run
        def spy(*args, **kwargs):
            if kwargs.get("env") is not None:
                captured.append(kwargs["env"])
            return original(*args, **kwargs)
        with patch.dict(os.environ, {"GIT_DIR": "C:/bogus",
                                     "GIT_INDEX_FILE": "C:/bogus-index"}), \
                patch.object(writer.subprocess, "run", side_effect=spy):
            self.in_process()
        self.assertTrue(captured)
        for env in captured:
            self.assertNotIn("GIT_DIR", env)
            self.assertNotIn("GIT_INDEX_FILE", env)
            self.assertEqual("0", env["GIT_TERMINAL_PROMPT"])

    def test_find_git_falls_back_to_known_install_locations(self):
        with patch.dict(os.environ, {}, clear=True), \
                patch.object(writer.shutil, "which", return_value=None):
            got = writer.find_git(None)
        expected = next((c for c in (r"C:\Program Files\Git\cmd\git.exe",
                                     r"F:\git\cmd\git.exe")
                         if Path(c).is_file()), None)
        self.assertEqual(expected, got)


if __name__ == "__main__":
    unittest.main()
