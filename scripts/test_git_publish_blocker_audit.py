"""Test exact, redacted finding replay against synthetic Git trees."""

import json
from pathlib import Path
import subprocess
import tempfile
import unittest

from git_publish_blocker_audit import BINARY, PRIVATE, REAL, SYNTHETIC, audit


class PublishBlockerAuditTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.git("init", "-q")
        self.git("config", "user.name", "Blocker Test")
        self.git("config", "user.email", "blocker@example.invalid")
        self.put("README.md", b"approved")
        self.base = self.commit("Base")

    def git(self, *args):
        output = subprocess.run(["git", *args], cwd=self.root, capture_output=True, check=True).stdout
        return output.decode("ascii").strip()

    def commit(self, message):
        self.git("add", ".")
        self.git("commit", "-qm", message)
        return self.git("rev-parse", "HEAD")

    def put(self, path, body):
        file = self.root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(body)

    def test_history_version_survives_deletion_and_tree_records_stay_redacted(self):
        private = "uploads/chat/synthetic.json"
        self.put(private, b"private payload")
        first = self.commit("Add synthetic private path")
        (self.root / private).unlink()
        self.put("Asset.bin", b"\0 opaque bytes")
        value = b"z83Bqw9f4Am6" * 3
        self.put("scripts/test_accidental.py", b"\n" + b"api" + b"Key = " + repr(value).encode()[1:])
        self.put("App.java", b"String api" + b"Key = configuration.getConfiguredValue();")
        self.put("src/test/ClassifierTest.java", b"String x = \"api" + b"Key=fixture-only-fake-marker\";")
        head = self.commit("Exercise finding classes")
        result = audit(self.root, self.base, head, 5, 4)
        self.assertTrue(result["realSecretFound"])
        found = {row["path"]: row for row in result["historyScan"]}
        self.assertEqual(found[private]["classification"], PRIVATE)
        self.assertEqual(found[private]["commitSha"], first)
        self.assertEqual(found["Asset.bin"]["classification"], BINARY)
        self.assertEqual(found["App.java"]["classification"], SYNTHETIC)
        self.assertEqual(found["src/test/ClassifierTest.java"]["classification"], SYNTHETIC)
        self.assertEqual(found["scripts/test_accidental.py"]["classification"], REAL)
        self.assertEqual(found["scripts/test_accidental.py"]["lineNumbers"], [2])
        self.assertEqual(set(found[private]), {"path", "commitSha", "ruleId", "lineNumbers", "classification"})
        serialized = json.dumps(result)
        self.assertNotIn(value.decode(), serialized)
        self.assertNotIn("private payload", serialized)

    def test_expected_count_mismatch_fails_closed(self):
        with self.assertRaisesRegex(ValueError, "finding-count-mismatch"):
            audit(self.root, self.base, self.base, 1, 0)


if __name__ == "__main__":
    unittest.main()
