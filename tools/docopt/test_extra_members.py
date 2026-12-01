#!/usr/bin/env python3
"""test_extra_members.py - live test for the N3 extra-index-membership rule.

Same cases as data/agent-handoff/devin-docopt-n3-7f2a91c4/test_context_pack.STAGED.py
but imports the LIVE tools.docopt.context_pack (N3 applied live 2026-10-18 18:12).
Run: python -B -m unittest tools.docopt.test_extra_members
"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from tools.docopt import context_pack as cp


def _write(root, rel, text):
    p = os.path.join(root, rel.replace("/", os.sep))
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        f.write(text)


class ExtraMembersTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="cplive-")
        r = self.tmp
        # 권위 문서: HIGHAUTH (score>=90), LOWAUTH (score<90)
        _write(r, "docs/HIGHAUTH.md", "# hi\n")
        _write(r, "docs/LOWAUTH.md", "# lo\n")
        _write(r, "docs/UNCLASX.md", "# un\n")
        _write(r, "docs/LOSERD.md", "# excluded\n")
        for i in range(8):
            _write(r, "docs/citer%d.md" % i,
                   "HIGHAUTH 와 LOWAUTH 를 가리킨다\n")
        # hub 경로의 인용은 세지 않는다
        _write(r, "docs/reports/HUBONLY.md", "HIGHAUTH 언급\n")
        self.files = [
            {"path": "docs/HIGHAUTH.md", "score": 95, "flags": []},
            {"path": "docs/LOWAUTH.md", "score": 50, "flags": []},
            {"path": "docs/UNCLASX.md", "score": 30, "flags": ["unclassified"]},
            {"path": "docs/LOSERD.md", "score": 95, "flags": []},
            {"path": "docs/reports/HUBONLY.md", "score": 10, "flags": []},
        ] + [{"path": "docs/citer%d.md" % i, "score": 1, "flags": []}
             for i in range(8)]

    def test_authority_and_unclassified_included(self):
        ex = cp.extra_members(self.files, set(), self.tmp)
        self.assertIn("docs/HIGHAUTH.md", ex)   # nh>=7 & score>=90
        self.assertIn("docs/UNCLASX.md", ex)    # unclassified flag

    def test_low_score_and_excluded_rejected(self):
        ex = cp.extra_members(self.files, {"docs/LOSERD.md"}, self.tmp)
        self.assertNotIn("docs/LOWAUTH.md", ex)   # cited but score<90
        self.assertNotIn("docs/LOSERD.md", ex)    # loser/stale 제외 유지

    def test_hub_citation_not_counted(self):
        # HIGHAUTH 는 reports/HUBONLY 의 인용 없이도 8건만 센다 (hub 제외 검증)
        counts, _ = cp.inbound_cite_counts(
            [f["path"] for f in self.files], self.tmp)
        self.assertEqual(counts.get("HIGHAUTH"), 8)


if __name__ == "__main__":
    unittest.main()
