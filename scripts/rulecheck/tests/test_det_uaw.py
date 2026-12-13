"""Counterexamples for the shared UAW review, independent of the working copy."""
import hashlib
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/rulecheck"))
from scripts.rulecheck.detectors import det_uaw as check


class DesignTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.path = "scripts/flow.py"
        self.source = self.root / self.path
        self.source.parent.mkdir()
        self.source.write_bytes(b"def step(): pass\n")
        self.sha = hashlib.sha256(self.source.read_bytes()).hexdigest()
        self.record = f"UAW_DRIFT|core|{self.path}|def step(|{self.sha}|caller"
        self.doc = ("[uaw:current-source-map] BodeClamp verifiedSupport=null\n"
                    "[uaw:drift-review] see [uaw:current-source-map] 현재 검토 범위 1행\n" + self.record + "\n")
        self.file = self.root / "UAW.txt"
        self.file.write_text(self.doc, "utf-8")
        self.rule = SimpleNamespace(id="NOVA-BODE-CLAMP", source_line=1, source_file="UAW.txt")

    def audit(self):
        return check.audit(self.root, {self.rule.id: self.rule}, {self.rule.id: ("BodeClamp",)})

    def test_mutations(self):
        self.assertFalse(self.audit()["issues"])
        for code, old, new in [
            ("anchors", "[uaw:current-source-map] Bode", "[uaw:other] Bode"),
            ("grammar", self.record, "UAW_DRIFT|broken"),
            ("coverage", self.record, ""),
            ("drift", self.sha, "0" * 64),
            ("catalog", "BodeClamp", "unrelated"),
            ("tests", "see", "MissingSuiteTest"),
            ("contracts", "verifiedSupport=null", "verifiedSupport=true"),
            ("grammar", self.record, self.record + "\n" + self.record),
            ("drift", "def step(", "def missing("),
            ("grammar", self.path, "../private.py"),
        ]:
            with self.subTest(code=code, mutation=new[:30]):
                self.file.write_text(self.doc.replace(old, new), "utf-8")
                self.assertIn(code, self.audit()["issues"])

    def test_source_only_change_and_reference_move(self):
        self.source.write_bytes(b"def step(): return 1\n")
        self.assertIn("drift", self.audit()["issues"])
        self.file.write_text("intro\n" + self.doc, "utf-8")
        self.assertIn("catalog", self.audit()["issues"])
        self.rule.source_line = 2
        self.assertNotIn("catalog", self.audit()["issues"])

    def test_protected_targets_rejected_before_source_read(self):
        for path in ("credentials.json", "scripts/tokens.json", "../other.py", "scripts/a:stream"):
            self.file.write_text(self.doc.replace(self.path, path), "utf-8")
            with patch.object(check.pack, "_drift", side_effect=AssertionError("unsafe read")):
                self.assertIn("grammar", self.audit()["issues"])

    def test_drift_uses_only_the_validated_document(self):
        read = check.pack._read
        requests = []

        def changing_read(root, path):
            requests.append(path)
            if path == "UAW.txt" and requests.count(path) > 1:
                return self.doc.replace(self.path, "tokens.json").encode()
            self.assertIn(path, {"UAW.txt", self.path})
            return read(root, path)

        with patch.object(check.pack, "_read", changing_read):
            self.assertFalse(self.audit()["issues"])
        self.assertEqual(requests, ["UAW.txt", self.path])

    def test_rulecheck_advisory_scope(self):
        with patch.dict("os.environ", RULECHECK_ROOT=str(self.root)):
            for path in (self.path, "UAW.txt", "scripts/rulecheck/rules_catalog.yaml", "unrelated.py"):
                changed = SimpleNamespace(path=path, new_text=self.doc)
                findings = check.detect([changed])
                self.assertEqual(len(findings), int(path != "unrelated.py"))
                self.assertTrue(all(f.severity == "INFO" for f in findings))
