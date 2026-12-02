"""Unit tests for scripts/even_g2_quality/metrics.py (stdlib unittest).

Usage: python -B -m unittest scripts/even_g2_quality/metrics_test.py -v
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

try:
    from scripts.even_g2_quality import metrics
except ImportError:  # direct file execution: python scripts/even_g2_quality/metrics_test.py
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import metrics

SPOKEN = "비 오는 날에는 실내 전시가 좋아요. 조용한 북카페도 추천드려요."


class CountTests(unittest.TestCase):
    def test_chars_lines_sentences(self):
        result = metrics.score_turn([], "질문", SPOKEN, {})
        self.assertEqual(result["chars"], len(SPOKEN))
        self.assertEqual(result["line_count"], 1)
        self.assertEqual(result["sentence_count"], 2)

    def test_multiline_line_count(self):
        result = metrics.score_turn([], "q", "첫째 줄이에요.\n둘째 줄이에요.\n셋째 줄이에요.", {})
        self.assertEqual(result["line_count"], 3)


class DisplayTests(unittest.TestCase):
    def test_default_limits_when_file_absent(self):
        limits, source = metrics.load_limits(Path("even3-d07-limits-not-present.json"))
        self.assertEqual((limits, source), (dict(metrics.DEFAULT_LIMITS), "default"))

    def test_file_limits_override(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "limits.json"
            path.write_text(json.dumps({"max_chars_per_line": 40, "max_lines": 5}), encoding="utf-8")
            limits, source = metrics.load_limits(path)
        self.assertEqual((limits["max_chars_per_line"], limits["max_lines"], source), (40, 5, "file"))

    def test_invalid_limits_file_keeps_default(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "limits.json"
            path.write_text("not json", encoding="utf-8")
            self.assertEqual(metrics.load_limits(path)[1], "default")

    def test_short_answer_fits_display(self):
        result = metrics.score_turn([], "q", SPOKEN, {})
        self.assertTrue(result["display"]["fits"])
        self.assertIn(result["display"]["limits_source"], ("default", "file"))

    def test_wrapped_overflow_does_not_fit(self):
        result = metrics.score_turn([], "q", "a" * 200, {})
        self.assertEqual(result["display_lines"], -(-200 // result["display"]["limits"]["max_chars_per_line"]))
        self.assertFalse(result["display"]["fits"])
        self.assertEqual(result["display"]["lines_over_limit"], 1)

    def test_wide_korean_cells(self):
        result = metrics.score_turn([], "q", "가" * 24, {})
        self.assertEqual(result["display"]["max_line_cells"], 48)
        self.assertEqual(result["display_lines"], -(-48 // result["display"]["limits"]["max_chars_per_line"]))


class SurfaceTests(unittest.TestCase):
    def test_has_url(self):
        self.assertTrue(metrics.score_turn([], "q", "자세한 건 https://example.com 참고해요.", {})["has_url"])

    def test_no_url(self):
        self.assertFalse(metrics.score_turn([], "q", SPOKEN, {})["has_url"])

    def test_has_markdown(self):
        self.assertTrue(metrics.score_turn([], "q", "**굵게** 강조해요.", {})["has_markdown"])

    def test_has_citation_number(self):
        self.assertTrue(metrics.score_turn([], "q", "문서 [1]에 따르면 그래요.", {})["has_citation_number"])

    def test_has_bullets(self):
        self.assertTrue(metrics.score_turn([], "q", "- 첫째\n- 둘째", {})["has_bullets"])


class FallbackTests(unittest.TestCase):
    def test_meta_fallback_reason(self):
        result = metrics.score_turn([], "q", SPOKEN, {"fallback": "generation_unconfirmed"})
        self.assertTrue(result["fallback"]["detected"])
        self.assertEqual(result["fallback"]["reason"], "generation_unconfirmed")

    def test_fallback_none_not_detected(self):
        result = metrics.score_turn([], "q", SPOKEN, {"fallback": "none"})
        self.assertFalse(result["fallback"]["detected"])
        self.assertIsNone(result["fallback"]["reason"])

    def test_snippet_like_signals(self):
        result = metrics.score_turn([], "q", "문서 발췌 ... 원문 그대로 ... 붙여넣기", {})
        self.assertTrue(result["fallback"]["snippet_like"])
        self.assertIn("ellipsis", result["fallback"]["snippet_signals"])
        self.assertTrue(result["fallback"]["detected"])


class RepetitionTests(unittest.TestCase):
    def test_identical_previous_is_max_jaccard(self):
        result = metrics.score_turn([SPOKEN], "q", SPOKEN, {})
        self.assertEqual(result["repetition"]["jaccard_max"], 1.0)

    def test_disjoint_previous_is_zero(self):
        result = metrics.score_turn(["완전히 다른 단어 목록"], "q", SPOKEN, {})
        self.assertEqual(result["repetition"]["jaccard_max"], 0.0)

    def test_no_previous_is_zero(self):
        result = metrics.score_turn([], "q", SPOKEN, {})
        self.assertEqual(result["repetition"]["jaccard_max"], 0.0)
        self.assertEqual(result["repetition"]["prev_count"], 0)


class KeywordTests(unittest.TestCase):
    def test_partial_coverage(self):
        meta = {"expect_keywords": ["실내", "전시", "바다", "산"]}
        result = metrics.score_turn([], "q", SPOKEN, meta)
        self.assertEqual(result["keywords"]["coverage"], 0.5)
        self.assertEqual(sorted(result["keywords"]["missing"]), ["바다", "산"])

    def test_absent_keywords_coverage_none(self):
        result = metrics.score_turn([], "q", SPOKEN, {})
        self.assertIsNone(result["keywords"]["coverage"])
        self.assertEqual(result["keywords"]["expected"], [])


class SpokenStyleTests(unittest.TestCase):
    def test_polite_ending_ok(self):
        result = metrics.score_turn([], "q", SPOKEN, {})
        self.assertTrue(result["spoken_style"]["polite_ending"])
        self.assertTrue(result["spoken_style"]["ok"])

    def test_bullet_list_not_spoken(self):
        result = metrics.score_turn([], "q", "- 첫째\n- 둘째\n- 셋째", {})
        self.assertFalse(result["spoken_style"]["ok"])
        self.assertFalse(result["spoken_style"]["no_bullets"])


class EmptyRefusalTests(unittest.TestCase):
    def test_empty_answer(self):
        result = metrics.score_turn([], "q", "   ", {})
        self.assertTrue(result["is_empty"])
        self.assertFalse(result["spoken_style"]["ok"])

    def test_refusal_detected(self):
        result = metrics.score_turn([], "q", "죄송하지만 해당 정보는 알 수 없어요.", {})
        self.assertTrue(result["is_refusal"])
        self.assertTrue(result["refusal_signals"])


class RunTests(unittest.TestCase):
    def test_score_run_aggregate(self):
        turns = [{"user": "첫 질문", "answer": SPOKEN, "expect_keywords": ["실내"]},
                 {"user": "후속", "answer": SPOKEN, "fallback": "generation_unconfirmed"}]
        result = metrics.score_run(turns)
        self.assertEqual(result["schemaVersion"], "awx.even3.metrics.v1")
        self.assertEqual(result["aggregate"]["turns"], 2)
        self.assertEqual(result["turns"][1]["repetition"]["jaccard_max"], 1.0)
        self.assertEqual(result["aggregate"]["fallback_rate"], 0.5)
        self.assertEqual(result["aggregate"]["keyword_coverage_mean"], 1.0)
        self.assertEqual(result["aggregate"]["empty_count"], 0)

    def test_compute_metrics_contract_json_serializable(self):
        extension = metrics.compute_metrics(SPOKEN)
        json.dumps(extension, allow_nan=False)
        self.assertEqual(extension["chars"], len(SPOKEN))
        self.assertEqual(extension["sentence_count"], 2)


if __name__ == "__main__":
    unittest.main()
