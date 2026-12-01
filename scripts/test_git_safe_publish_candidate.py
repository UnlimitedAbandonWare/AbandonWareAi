"""Verify candidate blob identity, publication guards and Git isolation."""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from git_safe_publish_candidate import TARGET, CandidateError, build_candidate, existing_ref


class SafePublishCandidateTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.git("init", "-q")
        self.git("config", "user.name", "Candidate Test")
        self.git("config", "user.email", "candidate@example.invalid")
        self.git("remote", "add", "origin", "https://" + TARGET)
        self.put("README.md", "baseline")
        self.base = self.commit("Base")
        self.git("update-ref", "refs/remotes/origin/main", self.base)
        self.put("README.md", "approved text")
        self.put("Excluded.md", "not approved")
        self.source = self.commit("Source")
        self.blob = self.git("rev-parse", self.source + ":README.md")
        self.ref = "refs/publish-candidates/local-test"

    def git(self, *args):
        result = subprocess.run(["git", *args], cwd=self.root, capture_output=True, check=True)
        return result.stdout.decode("ascii").strip()

    def put(self, name, text):
        target = self.root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")

    def commit(self, message):
        self.git("add", "-A")
        self.git("commit", "-qm", message)
        return self.git("rev-parse", "HEAD")

    def test_exact_blob_and_parent_with_foreign_staged_and_dirty_worktree(self):
        self.put("foreign.txt", "foreign staged")
        self.git("add", "foreign.txt")
        self.put("README.md", "dirty worktree text")
        index = self.root / ".git" / "index"
        original_index = index.read_bytes()
        ignored_index = self.root / "ignored-index"
        receipt = {}
        with patch.dict(os.environ, {"GIT_INDEX_FILE": str(ignored_index)}):
            build_candidate(self.root, "origin/main", self.source, "local-test",
                            {"README.md": self.blob}, receipt)
        oid = receipt["candidateSha"]
        self.assertEqual(self.git("rev-list", "--parents", "-n", "1", oid), f"{oid} {self.base}")
        self.assertEqual(self.git("diff", "--name-only", self.base, oid), "README.md")
        self.assertEqual(self.git("rev-parse", oid + ":README.md"), self.blob)
        self.assertEqual(self.git("rev-parse", "HEAD"), self.source)
        self.assertEqual(self.git("rev-parse", self.ref), oid)
        self.assertEqual(index.read_bytes(), original_index)
        self.assertFalse(ignored_index.exists())
        self.assertEqual((self.root / "README.md").read_text(), "dirty worktree text")
        self.assertEqual(receipt["publishReview"]["verdict"], "CLEAN")
        self.assertTrue(receipt["publishReview"]["remoteTargetVerified"])

    def test_inherited_blocker_prevents_ref_creation(self):
        self.put("opaque.bin", "\0 opaque")
        dirty_base = self.commit("Unpublishable base")
        self.put("README.md", "replacement")
        source = self.commit("Reviewed change")
        blob = self.git("rev-parse", source + ":README.md")
        receipt = {}
        with self.assertRaisesRegex(CandidateError, "publish-review-did-not-pass"):
            build_candidate(self.root, dirty_base, source, "local-test", {"README.md": blob}, receipt)
        self.assertEqual(receipt["publishReview"]["inheritedTreeFindingCount"], 1)
        self.assertEqual(receipt["publishReview"]["historyFindingCount"], 0)
        self.assertIsNone(existing_ref(self.root, self.ref))

    def test_wrong_blob_oid_rejected(self):
        with self.assertRaisesRegex(CandidateError, "approved-blob-mismatch"):
            build_candidate(self.root, self.base, self.source, "local-test", {"README.md": "1" * 40}, {})
        self.assertIsNone(existing_ref(self.root, self.ref))

    def test_selected_opaque_blob_rejected_before_candidate_commit(self):
        self.put("opaque.bin", "\0 opaque")
        source = self.commit("Unreviewable asset")
        blob = self.git("rev-parse", source + ":opaque.bin")
        receipt = {}
        with self.assertRaisesRegex(CandidateError, "approved-blob-failed-guard"):
            build_candidate(self.root, self.base, source, "local-test", {"opaque.bin": blob}, receipt)
        self.assertNotIn("candidateSha", receipt)
        self.assertIsNone(existing_ref(self.root, self.ref))

    def test_conflicting_existing_ref_keeps_original_target(self):
        self.git("update-ref", self.ref, self.source)
        with self.assertRaisesRegex(CandidateError, "candidate-ref-already-exists"):
            build_candidate(self.root, self.base, self.source, "local-test", {"README.md": self.blob}, {})
        self.assertEqual(existing_ref(self.root, self.ref), self.source)


if __name__ == "__main__":
    unittest.main()
