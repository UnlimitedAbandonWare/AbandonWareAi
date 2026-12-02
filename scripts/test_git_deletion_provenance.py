"""Exercise archive, move, replacement and unresolved deletion evidence."""

import json
from pathlib import Path
import subprocess
import tempfile
import unittest

from git_deletion_provenance import ARCHIVED, CAMPAIGNS, MOVED, UNCONFIRMED, build_report


class DeletionProvenanceTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name) / "repo"
        self.root.mkdir()
        self.archives = Path(folder.name) / "archives"
        self.git("init", "-q")
        self.git("config", "user.name", "Provenance Test")
        self.git("config", "user.email", "provenance@example.invalid")
        for name in ("docs/archived.txt", "docs/moved.txt", "docs/replaced.txt", "docs/unknown.txt"):
            self.put(self.root, name, name.encode())
        self.git("add", "--", "docs")
        self.git("commit", "-qm", "Seed tracked paths")

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.root, capture_output=True, check=True).stdout

    @staticmethod
    def put(root, path, body):
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(body)
        return target

    def test_all_evidence_classes_include_staged_and_unstaged_deletes(self):
        campaign = self.archives / CAMPAIGNS[0]
        member = self.put(campaign, "archive/docs/archived.txt", b"archived workspace version")
        manifest = {"sourceRoot": str(self.root), "files": [
            {"repoRelativePath": "docs/archived.txt", "archivedTo": str(member),
             "sizeBytes": member.stat().st_size},
        ]}
        self.put(campaign, "RESTORE-INDEX.json", json.dumps(manifest).encode())
        self.put(self.root, "other/renamed.txt", b"docs/moved.txt")
        self.git("rm", "--", "docs/replaced.txt")
        self.put(self.root, "docs/replaced.txt", b"new contents")
        for leaf in ("archived.txt", "moved.txt", "unknown.txt"):
            (self.root / "docs" / leaf).unlink()
        report = build_report(self.root, self.archives)
        self.assertEqual(report["totals"], {ARCHIVED: 1, MOVED: 2, UNCONFIRMED: 1})
        self.assertEqual(report["byTopDirectory"]["docs"], report["totals"])
        rows = {row["path"]: row for row in report["deletions"]}
        self.assertEqual(rows["docs/moved.txt"]["evidence"]["worktreePath"], "other/renamed.txt")
        self.assertEqual(rows["docs/replaced.txt"]["evidence"]["kind"], "untracked-same-path-replacement")
        self.assertIsNone(rows["docs/unknown.txt"]["evidence"])
        self.assertFalse((self.root / "docs/archived.txt").exists())

    def test_archive_suffix_requires_full_path_and_corroborating_size(self):
        campaign = self.archives / CAMPAIGNS[1]
        self.put(campaign, "phase-2/docs/archived.txt", b"docs/archived.txt")
        self.put(campaign, "phase-2/other/unknown.txt", b"docs/unknown.txt")
        self.put(campaign, "phase-2/docs/moved.txt", b"wrong size")
        for leaf in ("archived.txt", "moved.txt", "unknown.txt"):
            (self.root / "docs" / leaf).unlink()
        report = build_report(self.root, self.archives)
        self.assertEqual(report["totals"], {ARCHIVED: 1, MOVED: 0, UNCONFIRMED: 2})


if __name__ == "__main__":
    unittest.main()
