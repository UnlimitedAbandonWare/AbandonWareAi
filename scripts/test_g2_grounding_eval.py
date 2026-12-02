"""Offline behavioral fixtures for the G2 scenario evaluator.

Run: python -B -m pytest scripts/test_g2_grounding_eval.py -q
"""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
SPEC = importlib.util.find_spec("g2_grounding_eval")
if SPEC is not None:
    import g2_grounding_eval as evaluator
else:
    evaluator = None


class GroundingEvaluationTests(unittest.TestCase):
    """Assert metrics, missingness and privacy using synthetic records only."""

    def setUp(self) -> None:
        self.assertIsNotNone(evaluator, "G2 offline evaluation implementation is missing")

    def test_clean_answer_and_latency_percentiles(self) -> None:
        rows = [{"content": "서울은 대한민국의 수도입니다.", "elapsed_ms": value}
                for value in (100, 200, 300, 400, 500)]
        result = evaluator.evaluate(rows)
        self.assertEqual(result["rule_compliance"]["rate"], 1.0)
        self.assertEqual(result["latency_ms"]["p50"], 300)
        self.assertEqual(result["latency_ms"]["p95"], 480)

    def test_url_domains_citations_sources_and_eight_lines_fail(self) -> None:
        bad_answers = ["확인 https://example.org/x", "www.example.org", "example.com",
                       "자료 [1]", "출처: 자료", "\n".join(["한 줄"] * 8), "답" * 321]
        for answer in bad_answers:
            with self.subTest(answer_kind=bad_answers.index(answer)):
                result = evaluator.evaluate([{"content": answer}])
                self.assertEqual(result["rule_compliance"]["rate"], 0.0)

    def test_openai_response_shape_and_zero_evidence_are_observed(self) -> None:
        row = {"response": {"choices": [{"message": {"content": "핵심 답변입니다."}}]},
               "server": {"evidenceCounts": {"brave": 0, "graph-rag": 0},
                          "usedEvidenceIds": []}, "latency_ms": 25000}
        result = evaluator.evaluate([row])
        self.assertEqual(result["evidence_used"]["observed"], 1)
        self.assertEqual(result["evidence_used"]["rate"], 0.0)
        self.assertEqual(result["over_25s"]["count"], 0)

    def test_unknown_fields_do_not_become_zero_or_success(self) -> None:
        result = evaluator.evaluate([{"query_id": "graph-01"}])
        for metric in ("rule_compliance", "evidence_used", "fallback", "timeout", "over_25s"):
            self.assertIsNone(result[metric]["rate"])
            self.assertEqual(result[metric]["observed"], 0)
        self.assertIsNone(result["latency_ms"]["p50"])
        self.assertIsNone(result["groundedness"]["mean"])

    def test_counts_are_presence_proxy_not_a_semantic_grounding_claim(self) -> None:
        rows = [{"content": "답입니다.", "evidence_counts": {"brave": 2, "graph-rag": 1}},
                {"content": "답입니다.", "evidenceCounts": {"brave": 0}},
                {"content": "답입니다."}]
        result = evaluator.evaluate(rows)
        self.assertEqual(result["evidence_used"]["observed"], 2)
        self.assertEqual(result["evidence_used"]["rate"], 0.5)
        self.assertIn("proxy", result["evidence_used"]["interpretation"])
        self.assertIsNone(result["groundedness"]["mean"])

    def test_korean_ngram_overlap_requires_evidence_text(self) -> None:
        rows = [{"content": "서울은 대한민국 수도", "evidence": [
                    {"snippet": "서울은 대한민국 수도"}]},
                {"content": "바다와 고래", "evidence": [{"snippet": "서울은 수도"}]}]
        result = evaluator.evaluate(rows)
        self.assertEqual(result["groundedness"]["observed"], 2)
        self.assertAlmostEqual(result["groundedness"]["mean"], 0.5)
        self.assertEqual(result["groundedness"]["method"], "normalized_character_trigram_recall")

    def test_fallback_timeout_and_budget_violation_denominators(self) -> None:
        rows = [{"content": "잠시 후 다시 시도해 주세요.", "elapsed_ms": 25001,
                 "fallbackReason": "generation_timeout", "timed_out": True},
                {"content": "답입니다.", "elapsed_ms": 100, "fallbackReason": None,
                 "timed_out": False}, {}]
        result = evaluator.evaluate(rows)
        for metric in ("fallback", "timeout", "over_25s"):
            self.assertEqual(result[metric]["observed"], 2)
            self.assertEqual(result[metric]["rate"], 0.5)

    def test_invalid_latency_and_counts_remain_unobserved(self) -> None:
        for bad in (-1, True, "NaN", "infinity", {"private": "value"}):
            row = {"elapsed_ms": bad, "evidence_used_count": bad}
            result = evaluator.evaluate([row])
            self.assertEqual(result["latency_ms"]["observed"], 0)
            self.assertEqual(result["evidence_used"]["observed"], 0)

    def test_output_never_copies_answer_evidence_or_request_secrets(self) -> None:
        sentinel = "PRIVATE_SENTINEL_NEVER_COPY"
        row = {"content": sentinel, "query": sentinel, "Authorization": sentinel,
               "evidence": [{"snippet": sentinel}], "fallbackReason": sentinel,
               "query_id": sentinel}
        result = evaluator.evaluate([row])
        self.assertNotIn(sentinel, json.dumps(result))
        self.assertNotIn(sentinel, evaluator.korean_table(result))

    def test_jsonl_errors_are_counted_without_copying_line_contents(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "scenarios.jsonl"
            source.write_text('{"content":"핵심 답"}\nPRIVATE_BROKEN\n[]\n\n', encoding="utf-8")
            rows, diagnostics = evaluator.load_jsonl(source)
        self.assertEqual(len(rows), 1)
        self.assertEqual(diagnostics["invalid_lines"], 2)
        self.assertNotIn("PRIVATE_BROKEN", json.dumps(diagnostics))

    def test_empty_input_has_no_false_success(self) -> None:
        result = evaluator.evaluate([])
        self.assertEqual(result["status"], "NO_DATA")
        self.assertEqual(result["record_count"], 0)
        self.assertIsNone(result["rule_compliance"]["rate"])

    def test_runner_schema_excludes_summary_meta_shape_and_skipped_rows(self) -> None:
        answer = "짧은 답변입니다."
        rows = [{"type": "call", "scenario": "query", "shape": "even", "http": 200,
                 "ms": 75, "contentPreview": answer, "contentLen": len(answer),
                 "lineCount": 1, "urlInText": False, "citationMarkers": 0, "fallback": False},
                {"type": "call", "scenario": "query", "skipped": "max-calls", "ms": 0},
                {"type": "call", "scenario": "meta_baseline", "shape": "display", "ms": 900},
                {"type": "call", "scenario": "unauth_shape", "shape": "even", "ms": 800},
                {"type": "summary", "schemaVersion": "awx.g2-agent-scenario.v1", "rowCount": 4}]
        result = evaluator.evaluate(rows)
        self.assertEqual(result["record_count"], 1)
        self.assertEqual(result["latency_ms"]["p50"], 75)
        self.assertEqual(result["rule_compliance"]["rate"], 1.0)
        self.assertEqual(result["excluded"]["summary"], 1)
        self.assertEqual(result["excluded"]["skipped"], 1)
        self.assertEqual(result["auxiliary_cohorts"]["meta_baseline"]["record_count"], 1)
        self.assertEqual(result["auxiliary_cohorts"]["g2_shape"]["record_count"], 1)

    def test_truncated_runner_preview_cannot_prove_full_compliance(self) -> None:
        row = {"type": "call", "scenario": "query", "ms": 100, "http": 200,
               "contentPreview": "안전한 답" * 24, "contentLen": 200, "lineCount": 2,
               "urlInText": False, "citationMarkers": 0, "fallback": False}
        result = evaluator.evaluate([row])
        self.assertIsNone(result["rule_compliance"]["rate"])
        self.assertEqual(result["reported_rule_compliance"]["rate"], 1.0)
        row["urlInText"] = True
        self.assertEqual(evaluator.evaluate([row])["rule_compliance"]["rate"], 0.0)

    def test_runner_transport_timeout_and_non_timeout_http(self) -> None:
        rows = [{"scenario": "query", "http": None, "ms": 30001,
                 "error": "transport:URLError", "errorDetail": "TimeoutError"},
                {"scenario": "query", "http": 403, "ms": 12, "classified": "forbidden_or_csrf"}]
        result = evaluator.evaluate(rows)
        self.assertEqual(result["timeout"]["rate"], 0.5)
        self.assertEqual(result["http_success"]["rate"], 0.0)

    def test_evidence_counts_retrieved_is_not_used(self) -> None:
        result = evaluator.evaluate([{"evidenceCounts": {"retrieved": 9}}])
        self.assertIsNone(result["evidence_used"]["rate"])

    def test_no_target_queries_does_not_use_meta_for_g2_pass(self) -> None:
        result = evaluator.evaluate([{"scenario": "meta_baseline", "ms": 10, "content": "4"}])
        self.assertEqual(result["status"], "NO_DATA")
        self.assertEqual(result["record_count"], 0)
        self.assertIsNone(result["rule_compliance"]["rate"])

    def test_cli_writes_json_and_korean_table_offline(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, output = root / "fixture.jsonl", root / "EVAL.json"
            source.write_text('{"content":"핵심 답", "elapsed_ms":10}\n', encoding="utf-8")
            stream = io.StringIO()
            with contextlib.redirect_stdout(stream):
                code = evaluator.main(["--input", str(source), "--output", str(output)])
            self.assertEqual(code, 0)
            self.assertIn("규칙 준수", stream.getvalue())
            self.assertEqual(json.loads(output.read_text(encoding="utf-8"))["record_count"], 1)
            table = output.with_name("EVAL_TABLE.md")
            self.assertIn("규칙 준수", table.read_text(encoding="utf-8"))

    def test_cli_isolates_selftests_from_other_scenario_artifacts(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            synthetic = root / "scenario-selftest-token.jsonl"
            actual = root / "scenario-live-notoken.jsonl"
            synthetic.write_text('{"scenario":"query","content":"합성 답변"}\n', encoding="utf-8")
            actual.write_text('{"scenario":"unauth_shape","content":"형식 확인"}\n', encoding="utf-8")
            output = root / "EVAL.json"
            with contextlib.redirect_stdout(io.StringIO()):
                code = evaluator.main(["--input", str(synthetic), "--input", str(actual), "--output", str(output)])
            result = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(code, 1)
            self.assertEqual(result["record_count"], 0)
            self.assertEqual(result["input_evaluations"][0]["kind"], "synthetic")
            self.assertEqual(result["input_evaluations"][0]["evaluation"]["record_count"], 1)

    def test_query_set_has_four_in_each_category(self) -> None:
        path = Path(__file__).resolve().parents[1] / "data/agent-handoff/t369u/c-grounding-eval/queries_ko.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(len(data["queries"]), 12)
        self.assertEqual(len({row["id"] for row in data["queries"]}), 12)
        for category in ("web_news", "factual", "project_graph"):
            self.assertEqual(sum(row["category"] == category for row in data["queries"]), 4)
        self.assertTrue(all(row["expected_evidence_type"] for row in data["queries"]))


if __name__ == "__main__":
    unittest.main()
