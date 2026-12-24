#!/usr/bin/env python3
"""Focused tests for scripts/bench_github_memory_synergy.py."""
from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = REPO_ROOT / "scripts"
for p in (str(REPO_ROOT), str(SCRIPTS)):
    if p not in sys.path:
        sys.path.insert(0, p)

import bench_github_memory_synergy as bench  # noqa: E402


class BenchGithubMemorySynergyTests(unittest.TestCase):
    def test_catalog_order_survives_tied_topics_without_inventing_dates(self):
        from orch import know
        import dev_knowledge_catalog as catalog
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            path = root / catalog.DEFAULT_CATALOG_REL
            path.parent.mkdir(parents=True)
            path.write_text("{}", encoding="utf-8")
            entries = [dict(id=key, score=10, sourceFreshness="current",
                            period="2026-12") for key in ("A", "Z")]
            with patch.object(catalog, "query_catalog", return_value={"entries": entries}):
                rows = know.lookup(root, "sensor")
            self.assertEqual([row["id"] for row in rows], ["A", "Z"])
            self.assertIsNone(rows[0]["verifiedAt"])

    def test_supplemental_questions_are_scored_separately(self):
        result = bench.eval_patch_memory()
        self.assertEqual((len(bench.EVAL_CASES), len(bench.HOLDOUT_CODEX_CASES)), (12, 8))
        self.assertEqual(result["queryCount"], 16)
        self.assertEqual(len(set(row["id"] for row in result["cases"])), 16)
        self.assertEqual(result["falseReuse"], 0)
        self.assertTrue(all(row["payloadBytes"] <= 1800 for row in result["cases"]))

    def test_live_benchmark_and_compare_schema(self):
        rep = bench.run_benchmark(REPO_ROOT)
        self.assertEqual(rep["schemaVersion"], bench.SCHEMA)
        self.assertEqual(rep["queryCount"], 12)
        res = rep["results"]
        self.assertGreaterEqual(res["dev_knowledge_catalog"]["top1Accuracy"], 0.9)
        self.assertGreaterEqual(res["dev_knowledge_catalog_conditional"]["top1Accuracy"], 0.9)
        self.assertLess(res["dev_knowledge_catalog_conditional"]["fastPathWarmAvgMs"], 50.0)
        self.assertLess(res["dev_knowledge_catalog_conditional"]["warmAvgMs"], res["git_experience_recall"]["warmAvgMs"] * 0.25)
        self.assertEqual(res["dev_knowledge_catalog_conditional"]["staleOverCurrentCount"], 0)
        self.assertGreaterEqual(res["orch_know"]["top1Accuracy"], 0.9)
        self.assertGreaterEqual(res["dot_memory_boost"]["top1Accuracy"], 0.9)
        self.assertEqual(res["dot_memory_boost"]["staleOverCurrentCount"], 0)
        for row in res.values():
            self.assertLessEqual(row["maxPayloadBytes"], 1800)

        holdout = rep.get("holdoutCodex") or {}
        self.assertEqual(holdout.get("queryCount"), 8)
        self.assertGreaterEqual(holdout.get("top1Accuracy", 0.0), 0.875)
        self.assertEqual(holdout.get("escalationAccuracy"), 1.0)
        self.assertLess(holdout.get("fastPathAvgMs", 9999.0), 50.0)
        self.assertLessEqual(holdout.get("maxPayloadBytes", 9999), 1850)

        with tempfile.TemporaryDirectory() as td:
            before_p = Path(td) / "before.json"
            after_p = Path(td) / "after.json"
            comp_p = Path(td) / "comp.json"
            before_p.write_text(json.dumps(rep), encoding="utf-8")
            rc = bench.main([
                "--root", str(REPO_ROOT),
                "--before", str(before_p),
                "--output", str(after_p),
                "--compare-out", str(comp_p),
            ])
            self.assertEqual(rc, 0)
            comp = json.loads(comp_p.read_text(encoding="utf-8"))
            self.assertEqual(comp["schemaVersion"], "awx.github-memory-synergy-compare.v1")
            self.assertIn("dev_knowledge_catalog", comp["tools"])


if __name__ == "__main__":
    unittest.main()
