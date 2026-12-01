# -*- coding: utf-8 -*-
"""test_source_rank.py — docopt P4 RED/GREEN (offline, stdlib unittest).

fixture(지시서 W1):
 1) 'X.java:123 무엇'        -> repo-fact 의도, 1순위 repo-inventory, 외부 0
 2) 'gemini api 최신 모델 이름' -> api-spec, 캐시 미스면 web-official 1회
 3) 같은 쿼리 TTL 안 재질문   -> cache hit, 외부 0
 4) 상한 도달                 -> STOP_CAP
 5) 401/403/429 기록 정보원   -> 같은 실행에서 재시도 안 함
"""
import json
import tempfile
import unittest
from pathlib import Path

from tools.docopt import source_rank as sr

ROOT = Path(__file__).resolve().parents[2]


def make_ranker(cache_dir, cap=3):
    cache_file = Path(cache_dir) / "search-cache.jsonl"
    return sr.SourceRanker(root=ROOT, cache_file=cache_file, external_cap=cap)


class TestSourceRank(unittest.TestCase):
    def test_repo_fact_intent_internal_only(self):
        with tempfile.TemporaryDirectory() as d:
            r = make_ranker(d)
            plan = r.plan("X.java:123 무엇")
            self.assertEqual(plan["intent"], "repo-fact")
            self.assertEqual(plan["steps"][0]["source"], "repo-inventory")
            self.assertEqual(plan["external_calls"], 0)
            self.assertTrue(all(not s.get("external") for s in plan["steps"]))

    def test_api_spec_cache_miss_web_official(self):
        with tempfile.TemporaryDirectory() as d:
            r = make_ranker(d)
            plan = r.plan("gemini api 최신 모델 이름")
            self.assertEqual(plan["intent"], "api-spec")
            self.assertEqual(plan["cache"], "miss")
            ext = [s for s in plan["steps"] if s.get("external")]
            self.assertEqual(ext[0]["source"], "web-official")
            self.assertEqual(ext[0]["cap"], 1)
            self.assertIn("site:", ext[0]["query"])
            self.assertEqual(plan["external_calls"], 1)

    def test_same_query_within_ttl_cache_hit(self):
        with tempfile.TemporaryDirectory() as d:
            r = make_ranker(d)
            q = "gemini api 최신 모델 이름"
            r.cache_put(q, intent="api-spec", url="https://ai.google.dev/x",
                        summary="카드", source="web-official")
            plan = r.plan(q)
            self.assertEqual(plan["cache"], "hit")
            self.assertEqual(plan["external_calls"], 0)

    def test_cap_reached_stop_cap(self):
        with tempfile.TemporaryDirectory() as d:
            r = make_ranker(d, cap=1)
            p1 = r.plan("gemini api 최신 모델 이름")
            self.assertEqual(p1.get("stop_reason"), None)
            p2 = r.plan("openai api endpoint 스펙")
            self.assertEqual(p2.get("stop_reason"), "STOP_CAP")
            self.assertEqual(p2["external_calls"], 0)

    def test_recorded_error_source_no_retry_same_run(self):
        with tempfile.TemporaryDirectory() as d:
            r = make_ranker(d)
            for status in (401, 403, 429):
                r2 = make_ranker(d)
                r2.record_error("web-official", status)
                plan = r2.plan("gemini api 최신 모델 이름")
                ext_sources = [s["source"] for s in plan["steps"] if s.get("external")]
                self.assertNotIn("web-official", ext_sources)
                self.assertIn("web-official", plan["blocked"])
            self.assertEqual(r.failed, {})

    def test_replay_counts_external(self):
        with tempfile.TemporaryDirectory() as d:
            r = make_ranker(d)
            samples = Path(d) / "q.jsonl"
            rows = [
                {"q": "X.java:123 무엇"},
                {"q": "gemini api 최신 모델 이름"},
                {"q": "gemini api 최신 모델 이름"},
            ]
            samples.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in rows),
                               encoding="utf-8")
            rep = r.replay(samples)
            self.assertEqual(rep["queries"], 3)
            self.assertEqual(rep["before_external"], 3)
            self.assertLess(rep["after_external"], rep["before_external"])
            self.assertGreaterEqual(rep["cache_hits"], 1)


if __name__ == "__main__":
    unittest.main()
