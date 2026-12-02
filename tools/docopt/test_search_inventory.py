#!/usr/bin/env python3
"""test_search_inventory.py - offline tests for tools.docopt.search_inventory.

docopt package P2 (ledger data/agent-handoff/devin-docopt-6c7db31a).
Fixtures only; zero network. Run: python -B -m unittest tools.docopt.test_search_inventory
"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

# [WHY 2026-10-25] repo-root bootstrap: run from tools/docopt or any non-root
# cwd puts only that dir on sys.path, so the tools.docopt import below fails;
# insert the checkout root first (test_log_redact.py convention).
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from tools.docopt import search_inventory as si


FIXTURE_YML = """search:
  rrf:
    k: 60
    weights:
      ocr: 1.0
      bing: 0.84
  reranker:
    enabled: true
    topN: 70
naver:
  search:
    timeout-ms: 1200
probe:
  search:
    enabled: false
"""

FIXTURE_SCRIPT = '''"""demo_hook.py - fake websearch hook.

search "<q>" [--state-dir dir]
sub: run, check
"""
import argparse

STATE_DIR = "data/agent-state/demo"
LOG_CAP_BYTES = 204800

def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="action")
    sub.add_parser("run")
    sub.add_parser("check")
    p = sub.add_parser("search")
    p.add_argument("--state-dir", default=None)
'''

FIXTURE_SKILL = """---
name: demo1-fake-search
description: Use when faking search skills.
---
# body
"""


class TestYamlExtraction(unittest.TestCase):
    def test_search_keys_from_yml(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = os.path.join(td, "configs")
            os.makedirs(cfg)
            with open(os.path.join(cfg, "application-rag.yml"), "w", encoding="utf-8") as f:
                f.write(FIXTURE_YML)
            recs = si._scan_rag_yml(td)
            keys = {r["id"] for r in recs}
            self.assertIn("ragyml:search.rrf.k", keys)
            self.assertIn("ragyml:search.reranker.topN", keys)
            self.assertIn("ragyml:naver.search.timeout-ms", keys)
            row = next(r for r in recs if r["id"] == "ragyml:search.rrf.k")
            self.assertEqual(row["kind"], "rag-config")
            self.assertTrue(row["evidence"].startswith("configs/application-rag.yml:"))


class TestScriptParsing(unittest.TestCase):
    def test_docstring_subcommands_and_paths(self):
        with tempfile.TemporaryDirectory() as td:
            sp = os.path.join(td, "scripts")
            os.makedirs(sp)
            p = os.path.join(sp, "demo_hook.py")
            with open(p, "w", encoding="utf-8") as f:
                f.write(FIXTURE_SCRIPT)
            info = si._parse_script(p)
            self.assertIn("run", info["subcommands"])
            self.assertIn("check", info["subcommands"])
            self.assertIn("search", info["subcommands"])
            self.assertIn("--state-dir", info["options"])
            outs = " ".join(info["output_paths"])
            self.assertIn("data/agent-state/demo", outs)


class TestOverlapGrouping(unittest.TestCase):
    def test_two_citation_hooks_grouped(self):
        recs = [
            {"id": "script:agy_websearch_hook", "kind": "repo-internal",
             "cost_class": "free", "caps": "", "output": "", "owner": "",
             "role": "citation-gate hook", "evidence": "scripts/a.py:1"},
            {"id": "script:grok_websearch_hook", "kind": "repo-internal",
             "cost_class": "free", "caps": "", "output": "", "owner": "",
             "role": "citation-gate hook", "evidence": "scripts/g.py:1"},
            {"id": "script:other", "kind": "repo-internal",
             "cost_class": "free", "caps": "", "output": "", "owner": "",
             "role": "installer", "evidence": "scripts/o.py:1"},
        ]
        groups = si._overlap_groups(recs)
        flat = {g: sorted(m) for g, m in groups.items()}
        self.assertIn("citation-gate hook", flat)
        self.assertEqual(flat["citation-gate hook"],
                         ["script:agy_websearch_hook", "script:grok_websearch_hook"])
        self.assertNotIn("installer", flat)  # single member = not an overlap


class TestSecretMask(unittest.TestCase):
    def test_mask_query_samples(self):
        # [WHY 2026-10-25] canary secrets built by concatenation so this file
        # carries no literal credential bytes (test_log_redact.py convention).
        line = ("search " + "sk-" + "ABCDEFGHIJKLMNOP1234"
                + " key=" + "AIza" + "Sy1234567890abcdef"
                + " " + "ghp_" + "toktoktok")
        masked = si.mask_secrets(line)
        self.assertNotIn("sk-ABCDEFG", masked)
        self.assertNotIn("AIzaSy12345", masked)
        self.assertNotIn("ghp_toktoktok", masked)


class TestRealRepoScan(unittest.TestCase):
    def test_scan_repo_min_sources(self):
        root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
        if not os.path.isfile(os.path.join(root, "configs", "api-routing.yaml")):
            self.skipTest("not at repo root")
        res = si.scan(root)
        self.assertGreaterEqual(len(res["sources"]), 15)
        for r in res["sources"]:
            self.assertTrue(r.get("evidence"), r["id"])
            self.assertTrue(r.get("cost_class"), r["id"])
            self.assertIn(":" in r["evidence"] and r["evidence"].rsplit(":", 1)[1].isdigit(),
                          [True], r["id"])


if __name__ == "__main__":
    unittest.main()
