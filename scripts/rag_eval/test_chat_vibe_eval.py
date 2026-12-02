#!/usr/bin/env python3
"""Focused tests for chat_vibe_eval.py: fusion arithmetic, citation linkage,
latency percentiles, empty/starvation classification, and stream extraction."""
import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import chat_vibe_eval as CVE  # noqa: E402


def rrf_row(rank, terms, base=None, final=None):
    base = sum(term["score"] for term in terms) if base is None else base
    return {
        "rank": rank,
        "baseScore": base,
        "finalScore": base if final is None else final,
        "terms": terms,
    }


def synthetic_fusion():
    inputs = [["a", "b"], ["b", "c"]]
    output = [key for key, _score in CVE.rrf_fuse(inputs, top_k=3)]
    terms = [
        {"inputList": 1, "inputRank": 2, "score": 1.0 / 62.0},
        {"inputList": 2, "inputRank": 1, "score": 1.0 / 61.0},
    ]
    return {
        "method": "RRF",
        "nonemptyInputs": 2,
        "outputCount": len(output),
        "k": 60,
        "inputs": inputs,
        "output": output,
        "scoreBreakdown": [rrf_row(1, terms)],
    }


class TestRrfFusionMath(unittest.TestCase):
    def test_rrf_fuse_weighted_order_and_lane_dedup(self):
        inputs = [["x", "y", "y"], ["z", "x"]]
        ranked = CVE.rrf_fuse(inputs, k=60, weights=[2.0, 1.0])
        scores = dict(ranked)
        self.assertEqual(ranked[0][0], "x")
        self.assertAlmostEqual(scores["x"], (2.0 / 61.0) + (1.0 / 62.0), places=12)
        self.assertAlmostEqual(scores["y"], 2.0 / 62.0, places=12)

    def test_rrf_fuse_tie_keeps_first_seen_order(self):
        ranked = CVE.rrf_fuse([["a", "b"], ["b", "a"]], k=60)
        self.assertEqual([key for key, _score in ranked], ["a", "b"])

    def test_plain_breakdown_accepts_rrf_math(self):
        terms = [
            {"inputList": 1, "inputRank": 1, "score": 1.0 / 61.0},
            {"inputList": 2, "inputRank": 2, "score": 1.0 / 62.0},
        ]
        fusion = {
            "method": "RRF",
            "nonemptyInputs": 2,
            "outputCount": 1,
            "scoreBreakdown": [rrf_row(1, terms)],
        }
        result = CVE.evaluate_fusion(fusion)
        self.assertTrue(result["consistent"])
        self.assertEqual(result["breakdownRowsOk"], 1)
        self.assertEqual(result["breakdownRowsWithTerms"], 1)

    def test_weighted_breakdown_uses_explicit_weights(self):
        terms = [
            {"inputList": 1, "inputRank": 1, "score": 2.0 / 61.0},
            {"inputList": 2, "inputRank": 1, "score": 1.0 / 61.0},
        ]
        fusion = {
            "method": "WEIGHTED_RRF",
            "nonemptyInputs": 2,
            "outputCount": 1,
            "weights": [2.0, 1.0],
            "scoreBreakdown": [rrf_row(1, terms)],
        }
        result = CVE.evaluate_fusion(fusion)
        self.assertTrue(result["consistent"])
        self.assertEqual(result["weightedTermsChecked"], 1)

    def test_breakdown_flags_bad_base_sum(self):
        terms = [{"inputList": 1, "inputRank": 1, "score": 1.0 / 61.0}]
        fusion = {
            "method": "RRF",
            "nonemptyInputs": 1,
            "outputCount": 1,
            "scoreBreakdown": [rrf_row(1, terms, base=0.5)],
        }
        result = CVE.evaluate_fusion(fusion)
        self.assertFalse(result["consistent"])
        self.assertEqual(result["errors"]["base_score_sum_mismatch"], 1)

    def test_recomputed_order_mismatch_is_violation(self):
        fusion = synthetic_fusion()
        fusion["output"] = list(reversed(fusion["output"]))
        result = CVE.evaluate_fusion(fusion)
        self.assertFalse(result["consistent"])
        self.assertEqual(result["errors"]["recomputed_order_mismatch"], 1)

    def test_plain_rrf_final_score_must_match_base_score(self):
        terms = [{"inputList": 1, "inputRank": 1, "score": 1.0 / 61.0}]
        fusion = {
            "method": "RRF",
            "nonemptyInputs": 1,
            "outputCount": 1,
            "scoreBreakdown": [rrf_row(1, terms, final=0.25)],
        }
        result = CVE.evaluate_fusion(fusion)
        self.assertFalse(result["consistent"])
        self.assertEqual(result["errors"]["final_base_score_mismatch"], 1)

    def test_counts_can_be_inferred_from_synthetic_input_output_rows(self):
        fusion = synthetic_fusion()
        del fusion["nonemptyInputs"]
        del fusion["outputCount"]
        result = CVE.evaluate_fusion(fusion)
        self.assertTrue(result["consistent"])
        self.assertTrue(result["recomputeMatch"])


class TestCitationAndLatency(unittest.TestCase):
    def test_percentile_interpolates(self):
        self.assertEqual(CVE.percentile([100, 200, 300, 400], 0.50), 250.0)
        self.assertEqual(CVE.percentile([100, 200, 300, 400], 0.95), 385.0)
        self.assertIsNone(CVE.percentile([], 0.95))

    def test_citation_marker_linkage_counts_unmatched_marker(self):
        raw = {
            "data": "grounded answer [1] plus gap [3]",
            "evidence": [
                {"marker": "[1]", "source": "https://example.test/a"},
            ],
        }
        norm = CVE.normalize_trace(raw)
        info = CVE.citation_info(norm)
        self.assertEqual(info["total"], 2)
        self.assertEqual(info["matched"], 1)
        self.assertAlmostEqual(info["coverage"], 0.5)

    def test_explicit_citation_counts_are_weighted(self):
        raw = {"citations": {"total": 4, "cited": 3}}
        info = CVE.citation_info(CVE.normalize_trace(raw))
        self.assertTrue(info["weighted"])
        self.assertAlmostEqual(info["coverage"], 0.75)

    def test_execution_trace_server_elapsed_is_latency(self):
        norm = CVE.normalize_trace({"executionTrace": {"facts": {"serverElapsedMs": 321}}})
        self.assertEqual(norm["latencyMs"], 321.0)
        self.assertEqual(norm["latencyKey"], "serverElapsedMs")

    def test_pipeline_phase_latencies_sum_when_total_missing(self):
        norm = CVE.normalize_trace({"executionTrace": {"facts": {
            "rag.pipeline.preparation.latencyMs": 10,
            "rag.pipeline.generation.latencyMs": 30,
        }}})
        self.assertEqual(norm["latencyMs"], 40.0)
        self.assertEqual(norm["latencyKey"], "executionTrace.facts.rag.pipeline.latencyMs.sum")


class TestEmptyStarvation(unittest.TestCase):
    def vector_row(self, outcome, kept):
        return {
            "executionId": "123e4567-e89b-42d3-a456-426614174000",
            "outcome": outcome,
            "storeAttempts": 1,
            "storeResponses": 1 if outcome != "NOT_RUN" else 0,
            "rawMatchCount": kept,
            "keptCount": kept,
            "bindingVerified": True,
        }

    def test_nonempty_input_with_zero_fusion_output_is_starved(self):
        raw = {
            "pipelineSnapshot": {
                "vectorRetrievals": [self.vector_row("OK", 2)],
                "retrievalFusion": {"method": "RRF", "nonemptyInputs": 1, "outputCount": 0},
            }
        }
        self.assertEqual(CVE.classify_empty_starvation(CVE.normalize_trace(raw)), "starved")

    def test_zero_input_lanes_are_empty_not_starved(self):
        raw = {
            "pipelineSnapshot": {
                "vectorRetrievals": [self.vector_row("ZERO", 0)],
                "retrievalFusion": {"method": "RRF", "nonemptyInputs": 0, "outputCount": 0},
            }
        }
        self.assertEqual(CVE.classify_empty_starvation(CVE.normalize_trace(raw)), "empty")

    def test_not_run_retrieval_is_skipped_not_empty(self):
        row = self.vector_row("NOT_RUN", 0)
        row["storeAttempts"] = 0
        raw = {
            "pipelineSnapshot": {
                "vectorRetrievals": [row],
                "retrievalFusion": {"method": "RRF", "nonemptyInputs": 0, "outputCount": 0},
            }
        }
        self.assertEqual(CVE.classify_empty_starvation(CVE.normalize_trace(raw)), "skipped")

    def test_error_retrieval_is_not_misclassified_as_empty(self):
        raw = {
            "pipelineSnapshot": {
                "vectorRetrievals": [self.vector_row("ERROR", 0)],
                "retrievalFusion": {"method": "RRF", "nonemptyInputs": 0, "outputCount": 0},
            }
        }
        self.assertEqual(CVE.classify_empty_starvation(CVE.normalize_trace(raw)), "error")


class TestStreamExtractionAndSummary(unittest.TestCase):
    def stream_events(self):
        fusion = synthetic_fusion()
        return [
            {
                "type": "trace",
                "traceTurnId": 7,
                "latencyMs": 120,
                "pipelineSnapshot": {
                    "traceTurnId": 7,
                    "citationCoverage": 0.75,
                    "vectorRetrievals": [{
                        "executionId": "123e4567-e89b-42d3-a456-426614174000",
                        "outcome": "OK",
                        "storeAttempts": 1,
                        "storeResponses": 1,
                        "rawMatchCount": 2,
                        "keptCount": 2,
                        "bindingVerified": True,
                    }],
                    "retrievalFusion": fusion,
                },
            },
            {
                "type": "final",
                "data": "answer [1]",
                "evidence": [{"marker": "[1]", "source": "https://example.test/evidence"}],
            },
        ]

    def test_stream_events_merge_to_one_trace(self):
        traces = CVE.extract_traces({"events": self.stream_events()})
        self.assertEqual(len(traces), 1)
        self.assertIn("pipelineSnapshot", traces[0])
        self.assertEqual(traces[0]["data"], "answer [1]")

    def test_summary_core_metrics(self):
        traces = CVE.extract_traces({"events": self.stream_events()})
        summary = CVE.evaluate_traces(traces, input_info={"files": 1, "documents": 1, "traces": 1})
        self.assertEqual(summary["traces"], 1)
        self.assertEqual(summary["fusion"]["consistent"], 1)
        self.assertEqual(summary["fusion"]["consistencyRatio"], 1.0)
        self.assertEqual(summary["fusion"]["recomputedTraces"], 1)
        self.assertEqual(summary["fusion"]["recomputedMatch"], 1)
        self.assertEqual(summary["citations"]["meanCoverage"], 0.75)
        self.assertEqual(summary["latencyMs"]["count"], 1)
        self.assertEqual(summary["latencyMs"]["p50"], 120.0)
        self.assertEqual(summary["empty"]["nonempty"], 1)
        self.assertEqual(summary["empty"]["starvationRate"], 0.0)
        self.assertAlmostEqual(summary["attribution"]["meanCompleteness"], 0.95)
        self.assertEqual(summary["attribution"]["componentRates"]["vectorBinding"], 1.0)

    def test_sparse_trace_is_not_counted_as_complete_attribution(self):
        summary = CVE.evaluate_traces([{"traceId": "sparse"}])
        self.assertLess(summary["attribution"]["meanCompleteness"], 0.5)
        self.assertEqual(summary["attribution"]["complete"], 0)
        self.assertEqual(summary["attribution"]["componentRates"]["vectorBinding"], 0.0)
        self.assertEqual(summary["attribution"]["componentRates"]["fusionProvenance"], 0.0)

    def test_jsonl_exported_events_are_grouped_before_evaluation(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "stream.jsonl"
            path.write_text("".join(json.dumps(event) + "\n" for event in self.stream_events()), encoding="utf-8")
            traces, info = CVE.load_traces([str(path)])
        self.assertEqual(info["documents"], 2)
        self.assertEqual(info["traces"], 1)
        self.assertEqual(len(traces), 1)
        self.assertEqual(traces[0][0]["data"], "answer [1]")

    def test_jsonl_snapshot_traces_without_event_type_stay_separate(self):
        rows = [
            {"traceId": "trace-a", "pipelineSnapshot": {"citationCoverage": 1.0}},
            {"traceId": "trace-b", "pipelineSnapshot": {"citationCoverage": 0.5}},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "traces.jsonl"
            path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
            traces, info = CVE.load_traces([str(path)])
        self.assertEqual(info["traces"], 2)
        self.assertEqual(len(traces), 2)

    def test_cli_prints_compact_json(self):
        fixture = {"traces": [{
            "traceId": "synthetic-1",
            "latencyMs": 42,
            "fusion": synthetic_fusion(),
            "citations": {"total": 2, "cited": 2},
        }]}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "fixture.json"
            path.write_text(json.dumps(fixture), encoding="utf-8")
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                exit_code = CVE.main([str(path)])
        self.assertEqual(exit_code, 0)
        line = stdout.getvalue().strip()
        self.assertNotIn("\n", line)
        summary = json.loads(line)
        self.assertEqual(summary["schema"], "chat-vibe-eval/v1")
        self.assertEqual(summary["traces"], 1)
        self.assertEqual(summary["citations"]["weightedCoverage"], 1.0)
        self.assertEqual(summary["latencyMs"]["p95"], 42.0)


if __name__ == "__main__":
    unittest.main()
