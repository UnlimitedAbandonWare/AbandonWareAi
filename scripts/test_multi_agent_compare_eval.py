#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Tests for scripts/multi_agent_compare_eval.py (stdlib unittest, network 0).

Run: python -B -m unittest scripts.test_multi_agent_compare_eval -v
"""
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "multi_agent_compare_eval", ROOT / "scripts" / "multi_agent_compare_eval.py"
)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


def _res(aid, text, status="OK", latency=100, urls=(), reason=None):
    return {
        "agentId": aid,
        "status": status,
        "text": text,
        "citations": [{"title": "t", "url": u, "source": "s"} for u in urls],
        "provider": "p",
        "model": "m",
        "latencyMs": latency,
        "reasonCode": reason,
        "trace": {},
    }


class TestSimilarity(unittest.TestCase):
    def test_identical_texts_similarity_one(self):
        rep = m.compare([
            _res("a", "인구는 오천만 명이다"),
            _res("b", "인구는 오천만 명이다"),
        ])
        self.assertAlmostEqual(rep["pairwise"]["a"]["b"], 1.0)
        self.assertAlmostEqual(rep["consensus"]["a"], 1.0)

    def test_disjoint_texts_similarity_zero(self):
        rep = m.compare([_res("a", "aaaaaaaaaa"), _res("b", "zzzzzzzzzz")])
        self.assertEqual(rep["pairwise"]["a"]["b"], 0.0)


class TestCitations(unittest.TestCase):
    def test_common_citation_urls_normalized(self):
        rep = m.compare([
            _res("a", "x", urls=["https://EX.com/Page/", "https://only-a.example/1"]),
            _res("b", "y", urls=["https://ex.com/Page", "https://only-b.example/2"]),
        ])
        common = rep["citations"]["common"]
        self.assertIn("https://ex.com/Page", common)
        self.assertEqual(rep["citations"]["holders"]["https://ex.com/Page"], ["a", "b"])
        self.assertEqual(rep["citations"]["shared_count"]["a"], 1)


class TestNumberConflicts(unittest.TestCase):
    def test_contradictory_numbers_detected(self):
        rep = m.compare([
            _res("a", "한국 인구는 5200만 명이다"),
            _res("b", "한국 인구는 4800만 명이다"),
        ])
        keys = [c["key"] for c in rep["conflicts"]]
        self.assertTrue(any(k.startswith("인구는") for k in keys), keys)
        conflict = next(c for c in rep["conflicts"] if c["key"].startswith("인구는"))
        self.assertEqual(conflict["values"]["a"], "5200")
        self.assertEqual(conflict["values"]["b"], "4800")

    def test_same_numbers_no_conflict(self):
        rep = m.compare([
            _res("a", "인구는 5200만 명이다"),
            _res("b", "인구는 5,200만 명이다"),
        ])
        self.assertEqual(rep["conflicts"], [])


class TestLatencyAndMerge(unittest.TestCase):
    def test_latency_ranking_ascending(self):
        rep = m.compare([
            _res("slow", "x", latency=300),
            _res("fast", "y", latency=100),
            _res("mid", "z", latency=200),
        ])
        self.assertEqual(rep["latencyRank"]["fast"], 1)
        self.assertEqual(rep["latencyRank"]["mid"], 2)
        self.assertEqual(rep["latencyRank"]["slow"], 3)

    def test_merge_order_prefers_fast_consensus(self):
        a = _res("a", "동일한 핵심 답변 텍스트입니다", latency=100,
                 urls=["https://u1.example/1"])
        b = _res("b", "동일한 핵심 답변 텍스트입니다", latency=900,
                 urls=["https://u2.example/2"])
        c = _res("c", "완전히 다른 내용 xyz qrs tuv", latency=500,
                 urls=["https://u3.example/3"])
        rep = m.compare([a, b, c])
        self.assertEqual(rep["merge"]["order"][0], "a")
        self.assertEqual(rep["merge"]["order"][-1], "c")

    def test_failed_agent_excluded_from_merge(self):
        rep = m.compare([
            _res("a", "ok answer"),
            _res("bad", "", status="FAILED", reason="TIMEOUT"),
            _res("skip", "", status="SKIPPED", reason="DISABLED"),
        ])
        self.assertEqual(rep["merge"]["order"], ["a"])
        self.assertIn("bad", rep["merge"]["excluded"])
        self.assertIn("skip", rep["merge"]["excluded"])
        self.assertEqual(rep["okCount"], 1)


class TestIoAndEdges(unittest.TestCase):
    def test_load_results_object_and_list(self):
        with tempfile.TemporaryDirectory() as td:
            p1 = Path(td) / "one.json"
            p2 = Path(td) / "many.json"
            p1.write_text(json.dumps(_res("a", "x")), encoding="utf-8")
            p2.write_text(json.dumps([_res("b", "y"), _res("c", "z")]), encoding="utf-8")
            out = m.load_results([str(p1), str(p2)])
        self.assertEqual(len(out), 3)

    def test_main_writes_report_file(self):
        with tempfile.TemporaryDirectory() as td:
            f1 = Path(td) / "a.json"
            f2 = Path(td) / "b.json"
            out = Path(td) / "report.md"
            f1.write_text(json.dumps(_res("a", "same text", latency=50)), encoding="utf-8")
            f2.write_text(json.dumps(_res("b", "same text", latency=80)), encoding="utf-8")
            rc = m.main([str(f1), str(f2), "--out", str(out)])
            body = out.read_text(encoding="utf-8")
        self.assertEqual(rc, 0)
        self.assertIn("recommended merge order", body)
        self.assertIn("inputs: 2", body)


if __name__ == "__main__":
    unittest.main()
