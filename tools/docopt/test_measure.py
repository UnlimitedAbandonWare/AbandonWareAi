#!/usr/bin/env python3
"""test_measure.py - offline unittest for tools/docopt/measure.py (docopt P7).

RED->GREEN: written before implementation. stdlib unittest only.
Run: python -B -m unittest tools.docopt.test_measure
"""
import json
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from tools.docopt import measure as m


def _corpus():
    return {
        "docs/rules/WINNER.md": "cap 10 rule\ncap detail\n",
        "docs/rules/LOSER.md": "cap 3 cap 3 cap 3 cap 3\ncap 3 cap 3\n",
        "docs/old/STALE.md": "cap 1 cap 1 cap 1 cap 1 cap 1\n",
        "docs/x.bak-2026": "cap 9 cap 9 cap 9 cap 9 cap 9 cap 9\n",
        "docs/other/PLAIN.md": "nothing here\n",
    }


def _meta():
    return {
        "docs/rules/WINNER.md": {"score": 90, "mtime": 1000.0, "flags": []},
        "docs/rules/LOSER.md": {"score": 40, "mtime": 900.0, "flags": []},
        "docs/old/STALE.md": {"score": 50, "mtime": 2000.0, "flags": []},
        "docs/x.bak-2026": {"score": 60, "mtime": 3000.0, "flags": ["backup"]},
        "docs/other/PLAIN.md": {"score": 10, "mtime": 500.0, "flags": []},
    }


class TestHitAtK(unittest.TestCase):
    def test_hit_at_k(self):
        ranked = ["a.md", "docs/b.md", "c.md"]
        self.assertFalse(m.hit_at(ranked, "docs/b.md:12", 1))
        self.assertTrue(m.hit_at(ranked, "docs/b.md:12", 2))
        self.assertTrue(m.hit_at(ranked, "docs/b.md:12", 3))
        self.assertFalse(m.hit_at([], "docs/b.md", 3))

    def test_expected_line_stripped(self):
        self.assertTrue(m.hit_at(["x/y.md"], "x/y.md:99", 1))


class TestStaleTop1(unittest.TestCase):
    def test_stale_top1(self):
        excluded = {"docs/old/STALE.md", "docs/rules/LOSER.md"}
        self.assertTrue(m.stale_top1(["docs/old/STALE.md", "a.md"], excluded))
        self.assertFalse(m.stale_top1(["docs/rules/WINNER.md"], excluded))
        self.assertFalse(m.stale_top1([], excluded))


class TestTokenEst(unittest.TestCase):
    def test_est_tokens_bytes_div3(self):
        self.assertEqual(m.est_tokens(3000), 1000)
        self.assertEqual(m.est_tokens(0), 0)

    def test_first_read_tokens(self):
        meta = {
            "AGENTS.md": {"est_tokens": 100},
            "docs/agents-rules/AGENTS-INDEX.md": {"est_tokens": 50},
            "docs/agent-context-packs/RETRIEVAL-GUIDE.md": {"est_tokens": 20},
            "docs/agent-context-packs/PACK-devin.md": {"est_tokens": 10},
        }
        before, after = m.first_read_tokens(meta, ["AGENTS.md", "docs/agents-rules/AGENTS-INDEX.md"])
        self.assertEqual(before, 150)
        self.assertEqual(after, 30)


class TestNaiveRank(unittest.TestCase):
    def test_count_then_mtime(self):
        ranked = m.naive_rank(_corpus(), _meta(), ["cap"])
        # STALE(5) then LOSER(6)? counts: WINNER=1line, LOSER=2, STALE=1, bak=1 -> union lines
        paths = [p for p, _h in ranked]
        self.assertNotIn("docs/other/PLAIN.md", paths)
        self.assertEqual(len(paths), 4)

    def test_tie_break_mtime(self):
        corpus = {"a.md": "kw\n", "b.md": "kw\n"}
        meta = {"a.md": {"mtime": 1.0}, "b.md": {"mtime": 2.0}}
        ranked = m.naive_rank(corpus, meta, ["kw"])
        self.assertEqual(ranked[0][0], "b.md")


class TestGuidedRank(unittest.TestCase):
    def test_excluded_removed_and_index_boost(self):
        excluded = {"docs/old/STALE.md", "docs/rules/LOSER.md"}
        index = {"docs/rules/WINNER.md"}
        ranked = m.guided_rank(_corpus(), _meta(), ["cap"], excluded, index)
        paths = [p for p, _s in ranked]
        self.assertEqual(paths[0], "docs/rules/WINNER.md")
        self.assertNotIn("docs/old/STALE.md", paths)
        self.assertNotIn("docs/rules/LOSER.md", paths)
        self.assertNotIn("docs/x.bak-2026", paths)


class TestPackDirArg(unittest.TestCase):
    """N4: --pack-dir <dir> must make measure read packs/index from that dir."""

    def _mk_pack(self, d):
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "packs.json"), "w", encoding="utf-8") as f:
            json.dump({"sources": {"docs/rules/WINNER.md": {"why": "t"}}}, f)
        with open(os.path.join(d, "DOC-PRIORITY-INDEX.md"), "w",
                  encoding="utf-8") as f:
            f.write("| path | why |\n| --- | --- |\n"
                    "| docs/other/PLAIN.md | x |\n")

    def test_pack_dir_reads_packs_from_tmp(self):
        tmp = tempfile.mkdtemp(prefix="measure-packdir-")
        try:
            pack = os.path.join(tmp, "packs")
            self._mk_pack(pack)
            idx = m.build_index_paths(tmp, pack)
            self.assertIn("docs/rules/WINNER.md", idx)
            self.assertIn("docs/other/PLAIN.md", idx)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_run_pack_dir_kwarg(self):
        tmp = tempfile.mkdtemp(prefix="measure-run-")
        try:
            pack = os.path.join(tmp, "packs")
            self._mk_pack(pack)
            for rel in ("RETRIEVAL-GUIDE.md", "PACK-devin.md"):
                with open(os.path.join(pack, rel), "w",
                          encoding="utf-8") as f:
                    f.write("# pack\n")
            docdir = os.path.join(tmp, "docs")
            os.makedirs(docdir, exist_ok=True)
            with open(os.path.join(docdir, "A.md"), "w",
                      encoding="utf-8") as f:
                f.write("kw\n")
            inv = os.path.join(tmp, "inv.json")
            with open(inv, "w", encoding="utf-8") as f:
                json.dump({"files": [{"path": "docs/A.md", "score": 1,
                                      "flags": []}]}, f)
            gold = os.path.join(tmp, "gold.json")
            with open(gold, "w", encoding="utf-8") as f:
                json.dump({"questions": [{"id": "t1",
                                          "expected": "docs/A.md:1",
                                          "keywords": ["kw"]}]}, f)
            metrics = m.run(tmp, inv, os.path.join(tmp, "none.md"),
                            os.path.join(tmp, "none.json"), gold,
                            pack_dir=pack)
            self.assertTrue(metrics["per_question"][0]["a_hit1"])
            self.assertGreater(metrics["first_read_tokens"]["after"], 0)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class TestGoldenFile(unittest.TestCase):
    def test_golden_questions_shape(self):
        root = os.path.join(os.path.dirname(__file__), "..", "..")
        path = os.path.join(os.path.dirname(__file__), "golden_questions.json")
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        qs = data["questions"]
        self.assertGreaterEqual(len(qs), 20)
        for q in qs:
            self.assertIn(":", q["expected"])
            fp, ln = q["expected"].rsplit(":", 1)
            self.assertTrue(ln.isdigit(), q["id"])
            self.assertTrue(os.path.exists(os.path.join(root, fp.replace("/", os.sep))),
                            q["expected"])
            self.assertTrue(q["keywords"], q["id"])


if __name__ == "__main__":
    unittest.main()
