# -*- coding: utf-8 -*-
"""uaw-15: search_decision_audit 미러 + cases.jsonl 단위 테스트.

실행: python -B -m unittest scripts.test_search_decision_audit -v
미러는 SearchDecisionService.java AUTO 분기의 규칙을 따른다. 여기서 기대하는
값은 Java 소스(java:133-179)를 읽고 수작업으로 고정한 것이다.
"""

import os
import unittest

from scripts import search_decision_audit as audit

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CASES = os.path.join(ROOT, "data", "eval", "search-decision", "cases.jsonl")


class TestCasesFile(unittest.TestCase):
    def test_loads_40_cases_25_15_split(self):
        cases = audit.load_cases(CASES)
        self.assertEqual(40, len(cases))
        self.assertEqual(25, sum(1 for c in cases if c["expect_search"]))
        self.assertEqual(15, sum(1 for c in cases if not c["expect_search"]))
        self.assertEqual(40, len({c["id"] for c in cases}))


class TestMirror(unittest.TestCase):
    def decide(self, q):
        return audit.simulate_decision(q)

    def test_arithmetic_suppressed(self):
        self.assertFalse(self.decide("3 + 5는?")["shouldSearch"])
        self.assertFalse(self.decide("12 곱하기 8은 얼마야?")["shouldSearch"])

    def test_recency_light(self):
        for q in ("오늘 주요 뉴스 알려줘", "최신 AI 동향", "What is the latest Python version?",
                  "current price of bitcoin"):
            d = self.decide(q)
            self.assertTrue(d["shouldSearch"], q)
            self.assertEqual("LIGHT", d["depth"], q)

    def test_comparative_deep(self):
        d = self.decide("GPT-5 vs Claude 성능 비교")
        self.assertTrue(d["shouldSearch"])
        self.assertEqual("DEEP", d["depth"])

    def test_factcheck_deep(self):
        d = self.decide("이 주장 웹에서 검색해서 팩트체크해줘")
        self.assertTrue(d["shouldSearch"])
        self.assertEqual("DEEP", d["depth"])

    def test_session_context_suppressed(self):
        self.assertFalse(self.decide("방금 추천한 맛집 다시 알려줘")["shouldSearch"])
        self.assertFalse(self.decide("아까 물어봤던 게 뭐야?")["shouldSearch"])

    def test_local_update_context_suppressed(self):
        self.assertFalse(self.decide("update my profile")["shouldSearch"])
        self.assertFalse(self.decide("update local config")["shouldSearch"])
        self.assertFalse(self.decide("current session state 보여줘")["shouldSearch"])

    def test_search_prohibition(self):
        self.assertFalse(self.decide("검색하지 말고 그냥 알려줘")["shouldSearch"])

    def test_general_question_light(self):
        d = self.decide("광합성은 어떻게 일어나?")
        self.assertTrue(d["shouldSearch"])
        self.assertEqual("LIGHT", d["depth"])

    def test_no_marker_no_search(self):
        self.assertFalse(self.decide("마크다운 표 문법 설명해줘")["shouldSearch"])

    def test_infer_general_off(self):
        # inferSearchFromGeneralQuestion=false 면 '?' 만으로는 발동하지 않는다.
        self.assertFalse(audit.simulate_decision("광합성은 어떻게 일어나?",
                                                 infer_general=False)["shouldSearch"])


class TestAudit(unittest.TestCase):
    def test_audit_reports_known_misjudgments(self):
        report = audit.audit_cases(audit.load_cases(CASES))
        self.assertEqual(40, report["total"])
        # 코드 읽기로 확정된 오판(미러 == Java 규칙이어야 하는 지점)
        self.assertIn("S23", report["false_negatives"])   # 미국 대선 결과 알려줘
        self.assertIn("S24", report["false_negatives"])   # 프리미어리그 순위표
        self.assertIn("S25", report["false_negatives"])   # 내일 서울 날씨
        self.assertIn("N12", report["false_positives"])   # 오늘 점심 뭐 먹지
        self.assertIn("N13", report["false_positives"])   # 지금 몇 시야?
        self.assertIn("N14", report["false_positives"])   # 코드 리뷰 좀 해줘
        self.assertEqual(6, report["mismatch_count"])
        self.assertAlmostEqual(0.15, report["mismatch_rate"])


if __name__ == "__main__":
    unittest.main()
