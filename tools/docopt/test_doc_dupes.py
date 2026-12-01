#!/usr/bin/env python3
"""test_doc_dupes.py - P3 RED->GREEN fixtures for tools.docopt.doc_dupes."""
import unittest

from tools.docopt import doc_dupes as dd


def f(path, sha="a" * 12, tier="T2", mtime="2026-10-01T00:00:00+09:00",
      bytes_=100, refs=0, flags=None):
    return {"path": path, "sha12": sha, "tier": tier, "mtime_kst": mtime,
            "bytes": bytes_, "refs": refs, "flags": flags or []}


class TestExactDupes(unittest.TestCase):
    def test_same_sha_groups(self):
        files = [f("docs/a.md", sha="deadbeef0001"), f("docs/b.md", sha="deadbeef0001"),
                 f("docs/c.md", sha="cafe00000002")]
        groups = dd.exact_dupes(files)
        self.assertEqual(len(groups), 1)
        self.assertEqual(sorted(groups[0]), ["docs/a.md", "docs/b.md"])

    def test_no_dupes(self):
        groups = dd.exact_dupes([f("docs/a.md"), f("docs/b.md", sha="0" * 12)])
        self.assertEqual(groups, [])


class TestNearDupes(unittest.TestCase):
    BASE = "the quick brown fox jumps over the lazy dog near the river bank today"

    def test_jaccard_threshold(self):
        same = self.BASE
        near = self.BASE + " extra tail"
        far = "completely unrelated content about build scripts and gradle tasks"
        s_base = dd.shingles(dd.normalize(same))
        s_near = dd.shingles(dd.normalize(near))
        s_far = dd.shingles(dd.normalize(far))
        self.assertGreaterEqual(dd.jaccard(s_base, s_near), 0.8)
        self.assertLess(dd.jaccard(s_base, s_far), 0.8)


class TestConflicts(unittest.TestCase):
    def test_key_value_conflict(self):
        # 'Devin 1개' vs 'Devin 최대 3' 같은 키 값 충돌
        text_a = "- 동시 실행: Devin 1개 세션만 허용한다"
        text_b = "- 동시 실행: Devin 최대 3개 세션까지 허용한다"
        va = dd.extract_key_values(text_a)
        vb = dd.extract_key_values(text_b)
        self.assertIn("devin_concurrent", va)
        self.assertIn("devin_concurrent", vb)
        self.assertNotEqual(va["devin_concurrent"][0][1], vb["devin_concurrent"][0][1])

    def test_t1_beats_t4(self):
        e_t1 = {"path": "docs/agents-rules/R.md", "line": 10, "tier": "T1",
                "mtime_kst": "2026-10-01T00:00:00+09:00", "refs": 0, "value": "3"}
        e_t4 = {"path": "docs/reports/old.md", "line": 5, "tier": "T4",
                "mtime_kst": "2026-10-17T00:00:00+09:00", "refs": 50, "value": "1"}
        self.assertIs(dd.pick_winner([e_t1, e_t4]), e_t1)

    def test_same_tier_newest_wins(self):
        e_old = {"path": "docs/x/a.md", "line": 1, "tier": "T2",
                 "mtime_kst": "2026-09-01T00:00:00+09:00", "refs": 0, "value": "1"}
        e_new = {"path": "docs/x/b.md", "line": 2, "tier": "T2",
                 "mtime_kst": "2026-10-10T00:00:00+09:00", "refs": 0, "value": "3"}
        self.assertIs(dd.pick_winner([e_old, e_new]), e_new)


class TestBakAndStale(unittest.TestCase):
    def test_bak_residue(self):
        files = [f("docs/agents-rules/X.md.bak-foo", bytes_=200, flags=["backup"]),
                 f("docs/agents-rules/Y.md", bytes_=300)]
        n, total = dd.bak_residue(files)
        self.assertEqual((n, total), (1, 200))

    def test_stale_phrase(self):
        hits = dd.stale_phrase_hits("역할: Devin 1개 세션만 허용\nMAX-PUSH 모드로 동작", "docs/x.md")
        kinds = {h["phrase"] for h in hits}
        self.assertIn("Devin 1개", kinds)
        self.assertIn("MAX-PUSH", kinds)


if __name__ == "__main__":
    unittest.main()
