#!/usr/bin/env python3
"""test_context_pack.py - offline unittest for tools/docopt/context_pack.py (P5).

RED->GREEN: written before implementation. stdlib unittest only.
Run: python -B -m unittest tools.docopt.test_context_pack
"""
import json
import os
import re
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from tools.docopt import context_pack as cp

SECRET_PATTERNS = [
    r"(?i)api[_-]?key\s*[:=]\s*\S+",
    r"(?i)(secret|token|password|passwd)\s*[:=]\s*\S+",
    r"sk-[A-Za-z0-9]{8,}",
    r"Bearer\s+\S+",
    r"(?i)authorization\s*:\s*\S+",
]
FILE_LINE_RE = re.compile(r"[A-Za-z0-9_./-]+\.(md|yaml|yml|py|ps1|json|txt):\d+")


def _write(root, rel, text):
    p = os.path.join(root, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    return p


class ContextPackTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        self.outdir = os.path.join(self.root, "docs", "agent-context-packs")
        # docs the packs may cite
        _write(self.root, "docs/agents-rules/WINNER.md",
               "# winner doc\n\n## Section A\nbody a\n## Section B\nbody b\n")
        _write(self.root, "docs/agents-rules/LOSER.md",
               "# loser doc\nstale claim here\n")
        _write(self.root, "docs/STALE-DOC.md",
               "# stale doc\nold MAX-PUSH line\n")
        _write(self.root, "docs/agents-rules/DEMO1-X.md",
               "# x rule\nline1\nline2\nline3\nline4\nwinner line\n")
        _write(self.root, "docs/wiki/wiki-a.md", "# wiki a\nbody\n")
        # inputs: inventory + conflicts + stale
        self.inv = {
            "files": [
                {"path": "docs/agents-rules/WINNER.md", "bytes": 90, "lines": 6,
                 "sha12": "x", "tier": "T1", "est_tokens": 30, "flags": [],
                 "score": 100, "refs": 3},
                {"path": "docs/agents-rules/DEMO1-X.md", "bytes": 80, "lines": 7,
                 "sha12": "x", "tier": "T1", "est_tokens": 27, "flags": [],
                 "score": 90, "refs": 2},
                {"path": "docs/agents-rules/LOSER.md", "bytes": 50, "lines": 2,
                 "sha12": "x", "tier": "T1", "est_tokens": 16, "flags": [],
                 "score": 200, "refs": 9},
                {"path": "docs/STALE-DOC.md", "bytes": 40, "lines": 2,
                 "sha12": "x", "tier": "T2", "est_tokens": 13, "flags": [],
                 "score": 300, "refs": 5},
                {"path": "docs/wiki/wiki-a.md", "bytes": 30, "lines": 2,
                 "sha12": "x", "tier": "T2", "est_tokens": 10, "flags": [],
                 "score": 50, "refs": 1},
            ],
            "skipped": [], "summary": {},
        }
        self.inv_path = _write(self.root, "P1/inventory.json", json.dumps(self.inv))
        self.conflicts = (
            "# CONFLICTS\n"
            "DOC-TIER CONFLICT some_key:winv docs/agents-rules/DEMO1-X.md:6 > docs/agents-rules/LOSER.md:2\n"
        )
        self.conf_path = _write(self.root, "P3/CONFLICTS.md", self.conflicts)
        self.stale = [{"path": "docs/STALE-DOC.md", "line": 2, "reason": "superseded",
                       "winner": "", "proposal": "append-superseded", "text": "x"}]
        self.stale_path = _write(self.root, "P3/stale.json", json.dumps(self.stale))

    def tearDown(self):
        self.tmp.cleanup()

    def _build(self):
        return cp.build(self.root, self.inv_path, self.conf_path, self.stale_path,
                        self.outdir)

    def test_pack_size_limit(self):
        self._build()
        for name in ("PACK-devin.md", "PACK-codex.md", "PACK-grokbot.md",
                     "DOC-PRIORITY-INDEX.md"):
            size = os.path.getsize(os.path.join(self.outdir, name))
            self.assertLessEqual(size, 6000, name)

    def test_summary_lines_have_file_line(self):
        self._build()
        for name in ("PACK-devin.md", "PACK-codex.md", "PACK-grokbot.md"):
            text = open(os.path.join(self.outdir, name), encoding="utf-8").read()
            for ln in text.splitlines():
                if ln.startswith("- "):
                    self.assertRegex(ln, FILE_LINE_RE, "%s: %s" % (name, ln))

    def test_loser_and_stale_docs_excluded(self):
        self._build()
        for name in os.listdir(self.outdir):
            if not name.endswith(".md"):
                continue
            text = open(os.path.join(self.outdir, name), encoding="utf-8").read()
            self.assertNotIn("LOSER.md", text)
            self.assertNotIn("STALE-DOC.md", text)

    def test_index_categories(self):
        self._build()
        idx = open(os.path.join(self.outdir, "DOC-PRIORITY-INDEX.md"),
                   encoding="utf-8").read()
        self.assertGreaterEqual(idx.count("\n## "), 6)  # >=7 incl first ##
        for m in re.finditer(r"L(\d+)[–-]L?(\d+)", idx):
            self.assertLessEqual(int(m.group(1)), int(m.group(2)))

    def test_check_exit1_on_source_change(self):
        self._build()
        self.assertEqual(cp.check(self.root, self.outdir), [])
        # drift a source doc
        p = os.path.join(self.root, "docs", "agents-rules", "WINNER.md")
        with open(p, "a", encoding="utf-8") as f:
            f.write("drift\n")
        drifted = cp.check(self.root, self.outdir)
        self.assertTrue(any("WINNER.md" in d for d in drifted))
        rc = cp.main(["--root", self.root, "--outdir", self.outdir, "--check"])
        self.assertEqual(rc, 1)

    def test_no_secret_patterns(self):
        self._build()
        for name in os.listdir(self.outdir):
            text = open(os.path.join(self.outdir, name), encoding="utf-8",
                        errors="replace").read()
            for pat in SECRET_PATTERNS:
                self.assertFalse(re.search(pat, text), "%s in %s" % (pat, name))

    def test_packs_json_manifest(self):
        self._build()
        man = json.load(open(os.path.join(self.outdir, "packs.json"),
                             encoding="utf-8"))
        self.assertIn("sources", man)
        self.assertIn("generated_kst", man)
        for p, sha in man["sources"].items():
            self.assertEqual(len(sha), 12, p)


def _cat_of(path):
    """첫 매칭 카테고리 id — measure.cat_map 과 동일 규칙."""
    for cid, _t, pats, _kw in cp.CATEGORIES:
        if any(re.search(pt, path) for pt in pats):
            return cid
    return None


class GoldenGapCategoryTest(unittest.TestCase):
    """docopt-N1: P7 골든 미스 파일들이 기대 카테고리에 배정되는지."""

    def test_gap_paths_land_in_expected_category(self):
        exp = {
            "configs/application-rag.yml": "rag-search",
            ".agents/skills/demo1-nova-focus/SKILL.md": "mrbd-display",
            ".agents/skills/demo1-meta-display-webapp/SKILL.md": "mrbd-display",
            "docs/PRIMARY_SURFACE.md": "entry-rules",
            "docs/agents-rules/DEMO1-WORK-LEDGER.md": "entry-rules",
            "docs/agents-rules/DEMO1-EMBEDDING-API-FIRST.md": "entry-rules",
        }
        for path, cid in exp.items():
            self.assertEqual(_cat_of(path), cid, path)

    def test_rag_config_listed_in_rag_search_table(self):
        # retrieval-knob SSOT는 점수가 낮아도 rag-search 표(≤5)에 남아야 한다
        files = [
            {"path": "configs/application-rag.yml", "score": 53},
            {"path": "docs/wiki/rerank.md", "score": 69},
            {"path": "docs/wiki/retrieval.md", "score": 62},
            {"path": "docs/agents-rules/DEMO1-LOCAL-FIRST-RAG.md", "score": 92},
            {"path": "docs/agents-rules/DEMO1-GRAPH-RAG-HYBRID-SEAM.md", "score": 88},
            {"path": "docs/agents-rules/DEMO1-RAG-DEBUG-TRAIL.md", "score": 88},
            {"path": ".agents/skills/demo1-retrieval-sparse-facts/SKILL.md",
             "score": 78},
        ]
        cats = cp.pick_categories(files, set())
        listed = [it["path"] for it in cats["rag-search"]]
        self.assertIn("configs/application-rag.yml", listed)
        self.assertIn("docs/wiki/rerank.md", listed)


if __name__ == "__main__":
    unittest.main()
