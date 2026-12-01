#!/usr/bin/env python3
"""test_doc_inventory.py - offline unittest for tools/docopt/doc_inventory.py (P1).

RED->GREEN: written before implementation. stdlib unittest only.
Run: python -B -m unittest tools.docopt.test_doc_inventory
"""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from tools.docopt import doc_inventory as di


def _write(root, rel, text):
    p = os.path.join(root, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        f.write(text)
    return p


class DocInventoryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        # minimal registry so classify() works without the real one
        _write(self.root, "docs/agents-rules/doc-tier-registry.yaml",
               "docs:\n"
               "  - {pattern: 'docs/agents-rules/*.md', tier: T1, device: any, facets: rules, why: rules}\n"
               "  - {pattern: 'docs/PROJECT_STATUS.md', tier: T4, device: any, facets: log, why: status}\n")
        _write(self.root, "docs/agents-rules/RULE-A.md", "# rule A\nsee AGENTS.md\n")
        _write(self.root, "docs/PROJECT_STATUS.md", "# status\n" + "x\n" * 50)
        _write(self.root, "AGENTS.md", "# agents\nrefs RULE-A.md and AGENTS-INDEX.md\n")
        _write(self.root, "docs/agents-rules/AGENTS-INDEX.md", "# index\nRULE-A.md\n")
        _write(self.root, "docs/agents-rules/MAP.md", "# map\n")
        _write(self.root, ".agents/skills/INDEX.md", "# skills index\n")
        _write(self.root, "docs/wiki/index.md", "# wiki\n")
        _write(self.root, "docs/agents-rules/RULE-A.md.bak-old", "# stale backup\n")
        _write(self.root, "var/junk/doc.md", "# should be excluded\n")
        _write(self.root, "build/generated/doc.md", "# excluded\n")
        _write(self.root, "docs/dup/one.md", "# identical content\n")
        _write(self.root, "docs/dup/two.md", "# identical content\n")

    def tearDown(self):
        self.tmp.cleanup()

    def _scan(self):
        return di.scan(self.root)

    def test_t1_scores_above_t4(self):
        inv = {i["path"]: i for i in self._scan()["files"]}
        t1 = inv["docs/agents-rules/RULE-A.md"]
        t4 = inv["docs/PROJECT_STATUS.md"]
        self.assertEqual(t1["tier"], "T1")
        self.assertEqual(t4["tier"], "T4")
        self.assertGreater(t1["score"], t4["score"])

    def test_backup_and_pruned_dirs_excluded(self):
        paths = [i["path"] for i in self._scan()["files"]]
        self.assertFalse(any(".bak" in p for p in paths))
        self.assertFalse(any(p.startswith("var/") for p in paths))
        self.assertFalse(any(p.startswith("build/") for p in paths))
        self.assertFalse(any("node_modules" in p for p in paths))

    def test_dup_sha_flagged(self):
        inv = {i["path"]: i for i in self._scan()["files"]}
        self.assertIn("dup", inv["docs/dup/one.md"]["flags"])
        self.assertIn("dup", inv["docs/dup/two.md"]["flags"])

    def test_unreadable_dir_recorded_skipped(self):
        # simulate permission-denied dir via hook, not chmod (Windows ACL is flaky in tests)
        orig = di._walk_docs
        def boom(base):
            raise PermissionError("denied: " + base)
        di._walk_docs = boom
        try:
            res = self._scan()
        finally:
            di._walk_docs = orig
        self.assertTrue(res["skipped"])
        self.assertTrue(any("denied" in s["reason"] for s in res["skipped"]))

    def test_refs_counted_from_indexes(self):
        inv = {i["path"]: i for i in self._scan()["files"]}
        # RULE-A.md is named in AGENTS.md + AGENTS-INDEX.md => refs >= 2
        self.assertGreaterEqual(inv["docs/agents-rules/RULE-A.md"]["refs"], 2)

    def test_registry_fallback_direct_yaml(self):
        # if doc_tier_check import path fails, direct yaml.safe_load fallback must work
        reg = di.load_tier_registry(self.root)
        d = di.classify(reg, "docs/agents-rules/RULE-A.md")
        self.assertEqual(d["tier"], "T1")

    def test_output_schema(self):
        res = self._scan()
        for f in res["files"]:
            for k in ("path", "bytes", "lines", "mtime_kst", "sha12", "tier",
                      "refs", "est_tokens", "flags", "score", "why"):
                self.assertIn(k, f)


if __name__ == "__main__":
    unittest.main()
