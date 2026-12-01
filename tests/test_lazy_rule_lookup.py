"""Tests for scripts/lazy_rule_lookup.py (quick index over coding rules).

Covers: QUICK_SUMMARY.json stays under 2KB and parses, --query length finds
the common-length rule, AND/case-insensitive matching, --file target-glob
and src matching, and CLI exit code 0 on a successful query.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import lazy_rule_lookup as lrl  # noqa: E402


class LazyRuleLookupTest(unittest.TestCase):
    def test_summary_loads_and_is_under_2kb(self):
        self.assertLessEqual(lrl.SUMMARY.stat().st_size, 2048)
        rules, err = lrl.load_rules()
        self.assertIsNone(err)
        self.assertGreaterEqual(len(rules), 5)

    def test_query_length_matches_common_length_rule(self):
        rules, _ = lrl.load_rules()
        hits = lrl.match_query(rules, "length")
        self.assertTrue(any(r["id"] == "common-length" for r in hits))

    def test_query_case_insensitive_and_anded(self):
        rules, _ = lrl.load_rules()
        hits = lrl.match_query(rules, "LEASE sha")
        self.assertTrue(any(r["id"] == "common-lease" for r in hits))
        self.assertEqual(lrl.match_query(rules, "zzz-no-such-term"), [])

    def test_file_lookup_by_target_glob_and_src(self):
        rules, _ = lrl.load_rules()
        hits = lrl.match_file(rules, "main/java/com/x/ChatService.java")
        self.assertTrue(any(r["id"] == "java-spring" for r in hits))
        self.assertTrue(any(r["cat"] == "common" for r in hits))
        hits = lrl.match_file(rules, "common.md")
        self.assertTrue(all(r["cat"] == "common" for r in hits))
        self.assertGreaterEqual(len(hits), 4)

    def test_cli_query_exits_zero(self):
        self.assertEqual(lrl.main(["--query", "length", "--json"]), 0)


if __name__ == "__main__":
    unittest.main()
