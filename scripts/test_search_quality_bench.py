#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_search_quality_bench -- uaw-06 벤치 채점기 유닛테스트 (네트워크 없음).

실행: python -B -m unittest scripts.test_search_quality_bench -v
"""
from __future__ import annotations

import datetime as dt
import io
import json
import os
import sys
import tempfile
import unittest
import urllib.error

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import search_quality_bench as bench  # noqa: E402

TODAY = dt.date(2026, 11, 12)


class ReviewedPairTest(unittest.TestCase):
    def setUp(self):
        self.question = {"id": "OFF01", "query": "JEP?", "must": ["number", "status"]}
        self.row = {
            "id": "OFF01", "queryHash": bench.sha12("JEP?"),
            "modelUsed": "chatgpt-oauth:gpt-6.2-sol", "controlsSha256": "a" * 64,
            "requestHash": "b" * 12, "httpStatus": 200, "elapsedMs": 100,
            "firstValidMs": 40, "factGrades": ["SUPPORTED", "SUPPORTED"],
            "citationGrade": "PASS", "unsupportedClaimCount": 0,
            "seriousRegression": False,
        }

    def compare(self, changes=None, questions=None):
        peer = dict(self.row, requestHash="c" * 12, elapsedMs=80)
        peer.update(changes or {})
        return bench.compare_reviewed(
            [self.row], [peer], questions or [self.question],
            "chatgpt-oauth:gpt-6.2-sol",
        )

    def test_matched_reviewed_pair(self):
        out = self.compare()
        self.assertTrue(out["comparisonEligible"])
        self.assertTrue(out["qualityGatePassed"])
        self.assertEqual(out["baseline"]["elapsed"]["p50Ms"], 100)
        self.assertEqual(out["candidate"]["elapsed"]["p50Ms"], 80)

    def test_missing_question_in_both_arms(self):
        out = self.compare(questions=[self.question, dict(self.question, id="OFF02")])
        self.assertFalse(out["comparisonEligible"])
        self.assertEqual(out["expectedCount"], 2)
        self.assertEqual(out["issues"], [{"id": "OFF02", "reason": "missing_pair"}])

    def test_unmatched_controls_and_model_do_not_yield_timing(self):
        for change, reason in (
            ({"modelUsed": "chatgpt-oauth:gpt-5.6-sol"}, "model_mismatch"),
            ({"controlsSha256": "b" * 64}, "controls_mismatch"),
            ({"requestHash": ""}, "missing_request_receipt"),
            ({"factGrades": ["SUPPORTED"]}, "missing_quality_grade"),
        ):
            with self.subTest(reason=reason):
                out = self.compare(change)
                self.assertFalse(out["comparisonEligible"])
                self.assertEqual(out["issues"][0]["reason"], reason)
                self.assertIsNone(out["candidate"]["elapsed"]["p50Ms"])

    def test_speedup_does_not_pass_with_fact_or_citation_loss(self):
        out = self.compare({"factGrades": ["SUPPORTED", "MISSING"], "citationGrade": "FAIL"})
        self.assertTrue(out["comparisonEligible"])
        self.assertFalse(out["qualityGatePassed"])
        self.assertEqual(out["baseline"]["requiredFacts"], {"supported": 2, "total": 2})
        self.assertEqual(out["candidate"]["requiredFacts"], {"supported": 1, "total": 2})

    def test_two_held_replies_are_comparable_but_candidate_quality_fails(self):
        self.row.update(factGrades=["MISSING", "MISSING"], citationGrade="FAIL",
                        firstValidMs=None)
        out = self.compare()
        self.assertTrue(out["comparisonEligible"])
        self.assertFalse(out["qualityGatePassed"])
        self.assertIsNone(out["candidate"]["firstValid"]["p50Ms"])

    def test_held_reply_cannot_report_first_valid_text(self):
        out = self.compare({"factGrades": ["MISSING", "MISSING"], "firstValidMs": 1,
                            "citationGrade": "FAIL"})
        self.assertFalse(out["comparisonEligible"])
        self.assertEqual(out["issues"][0]["reason"], "invalid_timing")

    def test_receipt_reused_across_cases_is_rejected(self):
        next_question = dict(self.question, id="OFF02")
        out = bench.compare_reviewed(
            [self.row, dict(self.row, id="OFF02")],
            [dict(self.row, requestHash="c" * 12),
             dict(self.row, id="OFF02", requestHash="d" * 12)],
            [self.question, next_question], self.row["modelUsed"],
        )
        self.assertFalse(out["comparisonEligible"])
        self.assertEqual({issue["reason"] for issue in out["issues"]}, {"receipt_reused"})


def _q(**over):
    row = {"id": "t-01", "category": "news", "query": "질문",
           "expect_domains": ["yna.co.kr"], "expect_keywords": ["금리"],
           "freshness_days": 30}
    row.update(over)
    return row


class QueryLoadTest(unittest.TestCase):
    def _write(self, text):
        handle = tempfile.NamedTemporaryFile(
            "w", suffix=".jsonl", delete=False, encoding="utf-8")
        handle.write(text)
        handle.close()
        self.addCleanup(os.unlink, handle.name)
        return handle.name

    def test_load_valid(self):
        path = self._write(json.dumps(_q(), ensure_ascii=False) + "\n")
        rows = bench.load_queries(path)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["id"], "t-01")

    def test_duplicate_id_rejected(self):
        line = json.dumps(_q(), ensure_ascii=False) + "\n"
        with self.assertRaises(ValueError):
            bench.load_queries(self._write(line + line))

    def test_bad_category_rejected(self):
        with self.assertRaises(ValueError):
            bench.load_queries(self._write(
                json.dumps(_q(category="sports")) + "\n"))

    def test_blank_lines_and_comments_skipped(self):
        path = self._write("\n# comment\n" + json.dumps(_q()) + "\n")
        self.assertEqual(len(bench.load_queries(path)), 1)

    def test_default_queries_file_has_30(self):
        rows = bench.load_queries(bench.DEFAULT_QUERIES)
        counts = {c: 0 for c in bench.CATEGORIES}
        for row in rows:
            counts[row["category"]] += 1
        self.assertEqual(len(rows), 30)
        self.assertEqual(counts,
                         {"news": 10, "product": 5, "local": 5,
                          "tech": 5, "game": 5})


class ScoringTest(unittest.TestCase):
    def test_full_marks(self):
        result = {"httpStatus": 200,
                  "content": "한국은행이 2026-11-10 금리를 발표. https://yna.co.kr/a",
                  "citations": ["https://yna.co.kr/a", "https://yna.co.kr/b",
                                "https://kbs.co.kr/c"]}
        row = bench.score_row(_q(), result, TODAY)
        self.assertEqual(row["score"], 1.0)
        self.assertEqual(row["citationCount"], 3)
        self.assertEqual(row["domainHit"], 1)
        self.assertTrue(row["freshnessOk"])

    def test_empty_answer_scores_low(self):
        row = bench.score_row(_q(), {"httpStatus": 200, "content": ""}, TODAY)
        self.assertEqual(row["score"], 0.0)
        self.assertFalse(row["ok"])

    def test_domain_hit_via_evidence_source(self):
        result = {"content": "금리 동결",
                  "evidence": [{"source": "https://www.yna.co.kr/view/1"}],
                  "citations": ["https://www.yna.co.kr/view/1"]}
        row = bench.score_row(_q(), result, TODAY)
        self.assertEqual(row["domainHit"], 1)

    def test_stale_date_fails_freshness(self):
        result = {"content": "금리는 2020-01-05 에 결정됐다",
                  "citations": ["https://yna.co.kr/a"]}
        row = bench.score_row(_q(), result, TODAY)
        self.assertFalse(row["freshnessOk"])

    def test_relative_fresh_hint(self):
        result = {"content": "오늘 발표된 금리", "citations": []}
        self.assertEqual(
            bench.freshness_score(result["content"], 30, TODAY), 1.0)

    def test_no_freshness_gate(self):
        self.assertEqual(bench.freshness_score("아무 텍스트", None, TODAY), 1.0)

    def test_keyword_partial(self):
        query = _q(expect_keywords=["금리", "인하"])
        row = bench.score_row(query, {"content": "금리 발표"}, TODAY)
        self.assertEqual(row["keywordScore"], 0.5)


class HelpersTest(unittest.TestCase):
    def test_extract_urls_strips_punct(self):
        urls = bench.extract_urls("참고 https://a.b/c. 그리고 http://d.e/f)")
        self.assertEqual(urls, ["https://a.b/c", "http://d.e/f"])

    def test_collect_citations_dedup(self):
        payload = {"content": "본문 https://x.y/1",
                   "evidence": [{"source": "https://x.y/1"},
                                {"source": "https://z.w/2"},
                                {"source": "not-a-url"}]}
        self.assertEqual(bench.collect_citations(payload),
                         ["https://x.y/1", "https://z.w/2"])

    def test_extract_dates_korean(self):
        dates = bench.extract_dates("2026년 11월 3일과 2025-12-31")
        self.assertIn(dt.date(2026, 11, 3), dates)
        self.assertIn(dt.date(2025, 12, 31), dates)


class FakeResponse:
    def __init__(self, payload, status=200):
        self._raw = json.dumps(payload).encode("utf-8")
        self.status = status

    def read(self, *a, **k):
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeOpener:
    """urllib opener 대역. 응답 큐를 소비하고 요청을 기록한다."""

    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.requests = []

    def open(self, request, timeout=None):
        self.requests.append(request)
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


class LiveRunTest(unittest.TestCase):
    def test_live_collects_content_and_citations(self):
        payload = {"content": "금리 인하 https://yna.co.kr/a",
                   "modelUsed": "m1", "ragUsed": False,
                   "evidence": [{"source": "https://yna.co.kr/a"}]}
        opener = FakeOpener([FakeResponse(payload)])
        run = bench.run_live("http://127.0.0.1:18180", [_q()], 1, 5.0, 0.0,
                             opener=opener)
        self.assertFalse(run["blocked"])
        self.assertEqual(run["sentCount"], 1)
        row = run["rows"][0]
        self.assertEqual(row["httpStatus"], 200)
        self.assertIn("https://yna.co.kr/a", row["citations"])
        body = json.loads(opener.requests[0].data.decode("utf-8"))
        self.assertEqual(body["message"], "질문")
        self.assertTrue(body["useWebSearch"])

    def test_429_stops_without_retry(self):
        err = urllib.error.HTTPError(
            "u", 429, "rate", {}, io.BytesIO(b"{}"))
        opener = FakeOpener([err, FakeResponse({"content": "x"})])
        run = bench.run_live("http://127.0.0.1:18180",
                             [_q(id="a"), _q(id="b")], 2, 5.0, 0.0,
                             opener=opener)
        self.assertTrue(run["blocked"])
        self.assertEqual(run["sentCount"], 1)
        self.assertEqual(run["rows"][0]["error"], "HTTP_429")

    def test_transport_error_continues(self):
        outcomes = [urllib.error.URLError("down"),
                    FakeResponse({"content": "ok"})]
        opener = FakeOpener(outcomes)
        run = bench.run_live("http://127.0.0.1:18180",
                             [_q(id="a"), _q(id="b")], 2, 5.0, 0.0,
                             opener=opener)
        self.assertFalse(run["blocked"])
        self.assertEqual(run["sentCount"], 2)


class OfflineAndCompareTest(unittest.TestCase):
    def _timed(self, qid, elapsed, **over):
        row = {"id": qid, "httpStatus": 200, "elapsedMs": elapsed,
               "content": "2026-11-12 금리 https://yna.co.kr/a",
               "citations": ["https://yna.co.kr/a"]}
        row.update(over)
        return row

    def test_compare_reports_paired_latency_and_nearest_rank_p95(self):
        queries = [_q(id=str(i)) for i in range(20)]
        before = [self._timed(str(i), (i + 1) * 100) for i in range(20)]
        after = [self._timed(str(i), (i + 1) * 50) for i in reversed(range(20))]
        out = bench.compare(before, after, queries, TODAY)
        self.assertIn("latency", out)
        latency = out["latency"]
        self.assertTrue(latency["comparisonEligible"])
        self.assertEqual(latency["pairedCount"], 20)
        self.assertEqual(latency["eligibleCount"], 20)
        self.assertEqual(latency["baseline"], {"p50Ms": 1050.0, "p95Ms": 1900.0})
        self.assertEqual(latency["candidate"], {"p50Ms": 525.0, "p95Ms": 950.0})
        self.assertEqual(latency["p95DeltaMs"], -950.0)

    def test_fast_failures_and_quality_regressions_are_not_speedups(self):
        queries = [_q(id=str(i)) for i in range(6)]
        before = [self._timed(str(i), 1000) for i in range(6)]
        after = [self._timed("0", 1, httpStatus=500),
                 self._timed("1", 1, error="TimeoutError"),
                 self._timed("2", 1, content="", citations=[]),
                 self._timed("3", 1, content="금리", citations=[]),
                 self._timed("4", 1, content="2020-01-01 금리 https://yna.co.kr/a"),
                 self._timed("5", 500)]
        out = bench.compare(before, after, queries, TODAY)
        self.assertIn("latency", out)
        latency = out["latency"]
        self.assertFalse(latency["comparisonEligible"])
        self.assertEqual(latency["eligibleCount"], 1)
        self.assertEqual(latency["excludedCount"], 5)
        self.assertEqual(latency["candidate"]["p95Ms"], 500.0)

    def test_invalid_timings_are_excluded_and_zero_is_valid(self):
        invalid = [None, -1, float("nan"), float("inf"), True, "12", 10 ** 400]
        queries = [_q(id=str(i)) for i in range(len(invalid) + 1)]
        before = [self._timed(str(i), 100) for i in range(len(queries))]
        after = [self._timed(str(i), value) for i, value in enumerate(invalid)]
        after.append(self._timed(str(len(invalid)), 0))
        out = bench.compare(before, after, queries, TODAY)
        self.assertIn("latency", out)
        self.assertEqual(out["latency"]["eligibleCount"], 1)
        self.assertFalse(out["latency"]["comparisonEligible"])
        self.assertEqual(out["latency"]["candidate"]["p50Ms"], 0.0)
        json.dumps(out, allow_nan=False)

    def test_finite_extreme_latencies_keep_statistics_and_json_finite(self):
        queries = [_q(id="a"), _q(id="b")]
        before = [self._timed(q["id"], 1e308) for q in queries]
        after = [self._timed(q["id"], 5e307) for q in queries]
        out = bench.compare(before, after, queries, TODAY)
        self.assertTrue(out["latency"]["comparisonEligible"])
        self.assertEqual(out["latency"]["baseline"]["p50Ms"], 1e308)
        json.dumps(out, allow_nan=False)

    def test_missing_duplicate_unknown_and_changed_queries_block_comparison(self):
        queries = [_q(id="a"), _q(id="b")]
        fixtures = [
            ([self._timed("a", 100)], [self._timed("b", 1)]),
            ([self._timed("a", 100)] * 2, [self._timed("a", 1)]),
            ([self._timed("a", 100)], [self._timed("a", 1), self._timed("x", 1)]),
            ([self._timed("a", 100, query="질문")],
             [self._timed("a", 1, query="다른 질문")]),
        ]
        for before, after in fixtures:
            with self.subTest(before=before, after=after):
                out = bench.compare(before, after, queries, TODAY)
                self.assertIn("latency", out)
                self.assertFalse(out["latency"]["comparisonEligible"])

    def test_no_paired_latency_is_unknown_instead_of_zero(self):
        out = bench.compare([], [], [_q()], TODAY)
        self.assertIn("latency", out)
        self.assertFalse(out["latency"]["comparisonEligible"])
        self.assertEqual(out["latency"]["eligibleCount"], 0)
        self.assertIsNone(out["latency"]["baseline"]["p95Ms"])
        self.assertIsNone(out["latency"]["p95DeltaMs"])

    def test_score_results_and_compare(self):
        queries = [_q(id="a"), _q(id="b")]
        before = [{"id": "a", "httpStatus": 200, "content": ""},
                  {"id": "b", "httpStatus": 200, "content": "금리"}]
        after = [{"id": "a", "httpStatus": 200,
                  "content": "2026-11-01 금리 https://yna.co.kr/x"},
                 {"id": "b", "httpStatus": 200, "content": "금리"}]
        out = bench.compare(before, after, queries, TODAY)
        self.assertEqual(out["improved"], 1)
        self.assertGreater(out["meanDelta"], 0)
        scored = bench.score_results(queries, after, TODAY)
        self.assertEqual(scored["overall"]["n"], 2)
        self.assertIn("news", scored["perCategory"])

    def test_load_results_accepts_jsonl_and_doc(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "r.jsonl")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write('{"id":"a"}\n{"id":"b"}\n')
            self.assertEqual(len(bench.load_results(path)), 2)
            with open(path, "w", encoding="utf-8") as handle:
                json.dump({"rows": [{"id": "a"}]}, handle)
            self.assertEqual(len(bench.load_results(path)), 1)


if __name__ == "__main__":
    unittest.main()
