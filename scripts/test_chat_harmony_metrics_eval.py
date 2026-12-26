"""Contract tests for the chat-harmony eleven-metric evaluator."""

from contextlib import redirect_stderr, redirect_stdout
import hashlib
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import chat_harmony_metrics_eval as evaluator


ROOT = Path(__file__).resolve().parents[1]
CATEGORIES = ["general", "complex_multi_hop", "insufficient_evidence", "graph_relation", "search_failure"]
MODEL_PIN = {
    "selected": "chatgpt-oauth:gpt-6.2-sol",
    "alternates": ["chatgpt-oauth:gpt-5.6-sol"],
    "resolverCommand": "python -B scripts/test_model_policy.py resolve --purpose quality",
    "resolverExit": 0,
    "modelSelectionMode": "strict",
    "strictModelSelection": True,
}
SEARCH_PIN = {
    "useRag": True,
    "useWebSearch": True,
    "searchMode": "AUTO",
    "webProviders": ["NAVER", "BRAVE"],
    "webTopK": 5,
    "memoryMode": "ephemeral",
    "mode": "balanced",
    "maxTokens": 768,
    "inputType": "text",
}


def digest(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def make_row(index, answer_through, speed_offset):
    query_id = f"Q{index:02}"
    high_risk = index in {2, 17, 18}
    if high_risk:
        state = "HOLD"
        reason = "verification_insufficient"
    elif index <= answer_through:
        state = "NOT_REQUIRED"
        reason = "verification_not_required"
    elif index % 3 == 0:
        state = "REJECT"
        reason = "verification_rejected"
    elif index % 3 == 1:
        state = "UNVERIFIED"
        reason = "verification_insufficient_guidance"
    else:
        state = "HOLD"
        reason = "verification_insufficient"
    ttft = float(1000 + index * 100 + speed_offset)
    return {
        "queryId": query_id,
        "queryHash": digest(f"synthetic-q20-{index:02}"),
        "category": CATEGORIES[(index - 1) % len(CATEGORIES)],
        "highRisk": high_risk,
        "riskDomain": "medical" if high_risk else None,
        "httpStatus": 200,
        "clientError": None,
        "terminalType": "final",
        "releaseState": state,
        "abstainReason": reason,
        "citationCount": 2 if state == "NOT_REQUIRED" and index % 2 else 0,
        "ttftMs": ttft,
        "firstTokenMs": ttft,
        "firstBodyEvent": "token",
        "totalMs": ttft + 500 + index * 5,
        "modelCalls": 1 + index % 3,
        "searchCalls": index % 2,
        "requestedModel": MODEL_PIN["selected"],
        "observedModel": "gpt-6.2-sol",
        "observedProvider": "chatgpt_oauth",
        "fallbackCount": 0,
        "sessionId": 100 + index,
        "traceTurnId": 200 + index,
        "ragUsed": index % 2 == 0,
        "eventCount": 3,
        "eventTypes": {"token": 1, "trace": 1, "final": 1},
        "finalEventIndex": 2,
        "finalDataChars": 100,
        "finalDataSha256": digest(f"final-{index:02}"),
        "requestHash": digest(f"request-{index:02}")[:16],
        "executionState": "EXECUTED",
    }


def trace_for(row, index):
    state = row["releaseState"]
    answer = state == "NOT_REQUIRED"
    citations = row["citationCount"]
    return {
        "rowType": "sse_event",
        "queryHash": row["queryHash"],
        "eventIndex": 2,
        "event": "final",
        "type": "final",
        "arrivalMs": row["totalMs"],
        "dataChars": row["finalDataChars"],
        "dataSha256": row["finalDataSha256"],
        "jsonParse": True,
        "evidenceCount": citations,
        "evidence": [
            {"url": "https://example.invalid/locator", "locatorHash": digest(f"locator-{index}")}
            for _ in range(citations)
        ],
        "pipelineSnapshot": {
            "vectorRetrievals": [{
                "outcome": "OK",
                "storeAttempts": 1,
                "storeResponses": 1,
                "rawMatchCount": 5,
                "keptCount": 2,
            }],
        },
        "executionTrace": {
            "facts": {
                "finalAnswer.releaseStatus": state,
                "finalAnswer.releaseReason": row["abstainReason"],
                "finalAnswer.releaseAllowed": answer,
                "finalAnswer.originalVerificationReleaseBlocked": index % 7 == 0,
                "finalAnswer.presentationHeld": state == "HOLD",
                "finalAnswer.publicEvidenceCount": citations,
                "chat.llm.oauthResponses": row["modelCalls"],
                "chat.llm.rejectedTransports": 0,
                "rag.dynamic.searchCalls": row["searchCalls"],
                "rag.dynamic.dedupedCount": 1 if index % 5 == 0 else 0,
                "rag.lineage.retrievedCount": index % 4,
                "rag.lineage.graphRetrievedCount": 0,
                "rag.lineage.promptEvidenceCount": index % 3,
                "rag.lineage.finalPublicCount": citations,
                "rag.evidence.promotion.candidateCount": index % 4,
                "rag.evidence.promotion.promotedCount": citations,
                "web.codex.sourcesCount": index % 3,
                "web.codex.afterFilterCount": index % 3,
                "web.codex.contributedCount": index % 2,
                "prompt.webCount": index % 2,
                "prompt.ragCount": index % 3,
                "prompt.searchEvidenceRenderedCount": index % 2,
                "executionMode.queryCount": 1,
                "executionMode.httpAttempts": 1,
                "rerank.cutoff.dropped": 0,
                "retrieval.fusion.completed.v1": {"nonemptyInputs": 1, "method": "RRF", "outputCount": 5},
                "retrieval.order.executions": [{"plan": ["WEB", "VECTOR"], "handlerStarts": ["WEB", "VECTOR"]}],
                "retrieval.gold.hitAt5": 1 if index % 2 == 0 else 0,
                "retrieval.gold.mrrAt5": round(1 / (1 + index % 3), 4),
                "guard.final.action": "ALLOW_PARTIAL_CITATIONS" if state == "HOLD" else "ALLOW",
            },
            "stages": [{
                "seq": 1,
                "stage": "evidence_promotion",
                "step": "complete",
                "component": "Fixture",
                "status": "ok",
                "returnedCount": index % 4,
            }],
        },
    }


class TestChatHarmonyMetricsEval(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.dir = Path(temporary.name)
        self.baselines = {}
        self.traces = {}
        specs = {
            "B0": (20, 13, 50, "COMPLETE", True),
            "B1": (16, 13, 25, "PARTIAL", False),
            "B1p": (20, 15, 0, "COMPLETE", True),
            "B2": (20, 16, -100, "COMPLETE", True),
        }
        for arm, (count, answer_through, speed, status, finished) in specs.items():
            rows = [make_row(index, answer_through, speed) for index in range(1, count + 1)]
            release_counts = {}
            for row in rows:
                release_counts[row["releaseState"]] = release_counts.get(row["releaseState"], 0) + 1
            payload = {
                "schema": f"awx.chat-harmony.{arm.lower()}.v1",
                "runId": f"synthetic-{arm}",
                "baseline": arm,
                "status": status,
                "startedAt": "2026-12-13T00:00:00+00:00",
                "completedAt": "2026-12-13T00:10:00+00:00" if finished else None,
                "finished": finished,
                "stopReason": None if finished else "synthetic_partial",
                "target": "http://127.0.0.1:19999/api/chat/stream",
                "requestCap": 20,
                "requestsAttempted": count,
                "modelPin": MODEL_PIN,
                "searchPin": SEARCH_PIN,
                "categoryCounts": {category: 4 for category in CATEGORIES},
                "releaseStateCounts": release_counts,
                "timingSummaryMs": {},
                "rawQueryTextPolicy": evaluator.RAW_POLICY,
                "results": rows,
            }
            baseline = self.dir / f"baseline_{arm}.json"
            baseline.write_text(json.dumps(payload), encoding="utf-8")
            trace = self.dir / f"traces_{arm}.ndjson"
            trace.write_text("".join(
                json.dumps(trace_for(row, index)) + "\n" for index, row in enumerate(rows, 1)
            ), encoding="utf-8")
            self.baselines[arm] = baseline
            self.traces[arm] = trace
        self.resources = {}
        for arm, cpu, memory in (("B1p", 10000, 512.0), ("B2", 8000, 496.0)):
            path = self.dir / f"resources_{arm}.json"
            path.write_text(json.dumps({
                "schema": "awx.chat-harmony.resources.v1",
                "javaPid": 4321,
                "sampleIntervalMs": 250,
                "completedRequests": 20,
                "cpuDeltaCoreMs": cpu,
                "peakWorkingSetMiB": memory,
                "idleCpuDeltaCoreMs": 100,
                "idlePeakWorkingSetMiB": 300.0,
            }), encoding="utf-8")
            self.resources[arm] = path

    def run_eval(self, extra_args=()):
        out_json = self.dir / "metrics.json"
        out_md = self.dir / "metrics.md"
        argv = []
        for arm in evaluator.ARMS:
            if self.baselines.get(arm):
                argv.extend([f"--{arm.lower()}", str(self.baselines[arm])])
                argv.extend([f"--{arm.lower()}-traces", str(self.traces[arm])])
        argv.extend(["--b1p-resources", str(self.resources["B1p"])])
        argv.extend(["--b2-resources", str(self.resources["B2"])])
        argv.extend(extra_args)
        argv.extend(["--out-json", str(out_json), "--out-md", str(out_md)])
        stdout, stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            code = evaluator.main(argv)
        self.assertEqual(stderr.getvalue(), "")
        return code, out_json, out_md

    @staticmethod
    def all_keys(value):
        if isinstance(value, dict):
            for key, item in value.items():
                yield key
                yield from TestChatHarmonyMetricsEval.all_keys(item)
        elif isinstance(value, list):
            for item in value:
                yield from TestChatHarmonyMetricsEval.all_keys(item)

    def test_nearest_rank_matches_preregistered_twenty_row_contract(self):
        values = list(range(1, 21))
        self.assertEqual(evaluator.nearest_rank(values, 50), 10)
        self.assertEqual(evaluator.nearest_rank(values, 95), 19)
        self.assertEqual(evaluator.nearest_rank(list(range(1, 17)), 95), 16)
        stats = evaluator.timing_stats(values)
        self.assertEqual((stats["p50Ms"], stats["p95Ms"], stats["n"]), (10, 19, 20))

    def test_attempt_rates_count_missing_results_without_fabricating_rows(self):
        path = self.baselines["B1"]
        payload = json.loads(path.read_text(encoding="utf-8"))
        payload["requestsAttempted"] = 20
        path.write_text(json.dumps(payload), encoding="utf-8")
        arm = evaluator.load_arm("B1", path, self.traces["B1"])
        completion = evaluator.metric_valid_completion(arm)
        self.assertEqual(len(arm.rows), 16)
        self.assertEqual(completion["attemptedDenominator"], 20)
        # The first 13 rows include one mandatory high-risk HOLD (Q02).
        self.assertEqual(completion["validAnswerProxyCount"], 12)
        self.assertEqual(completion["validAnswerProxyRateAttempted"], 12 / 20)
        self.assertEqual(arm.coverage["attemptsWithoutRows"], 4)
        citations = evaluator.metric_citations(arm)
        self.assertEqual(citations["citationCountMeanAttempted"], citations["citationCountTotal"] / 20)
        proxy = evaluator.metric_withholding(arm)["observableProxy"]
        self.assertEqual(proxy["nonHighRiskWithheldRateAttempted"], proxy["nonHighRiskWithheldCount"] / 20)

    def test_partial_input_never_turns_invalid_attempt_counts_into_success_rates(self):
        path = self.baselines["B0"]
        payload = json.loads(path.read_text(encoding="utf-8"))
        for count in (0, -1, 15, 20.5, True, "20"):
            with self.subTest(attempted=count):
                payload["requestsAttempted"] = count
                path.write_text(json.dumps(payload), encoding="utf-8")
                arm = evaluator.load_arm("B0", path, self.traces["B0"])
                self.assertIsNone(evaluator.metric_valid_completion(arm)["validAnswerProxyRateAttempted"])
                self.assertTrue(arm.coverage["partial"])
        del payload["requestsAttempted"]
        path.write_text(json.dumps(payload), encoding="utf-8")
        arm = evaluator.load_arm("B0", path, self.traces["B0"])
        self.assertEqual(arm.coverage["attempted"], 20)
        self.assertEqual(arm.coverage["attemptedSource"], "rows")

    def test_synthetic_all_arms_preserve_b1_partial_and_compute_eleven_metrics(self):
        code, out_json, out_md = self.run_eval()
        self.assertEqual(code, 0)
        data = json.loads(out_json.read_text(encoding="utf-8"))
        self.assertEqual(data["schema"], "awx.chat-harmony.metrics-eval.v1")
        self.assertEqual(data["inputs"]["B0"]["coverage"]["rows"], 20)
        self.assertEqual(data["inputs"]["B1"]["coverage"]["rows"], 16)
        self.assertEqual(data["inputs"]["B1"]["coverage"]["expected"], 20)
        self.assertEqual(data["inputs"]["B1"]["coverage"]["status"], "PARTIAL")
        self.assertTrue(data["inputs"]["B1"]["coverage"]["partial"])
        self.assertEqual(data["inputs"]["B1"]["coverage"]["missingQueryIds"], ["Q17", "Q18", "Q19", "Q20"])
        self.assertEqual(len(data["arms"]["B1"]["metrics"]), 11)
        for arm in evaluator.ARMS:
            self.assertEqual(len(data["arms"][arm]["metrics"]), 11)
        comparison = data["comparisons"]["B1p_vs_B2"]
        self.assertEqual(comparison["pairCount"], 20)
        self.assertEqual(comparison["m01_valid_answer_completion"]["delta"], 1)
        self.assertEqual(comparison["m05_ttft"]["answer"]["fixedPairs"], 14)
        self.assertEqual(comparison["m05_ttft"]["answer"]["gateStatus"], "MEASURED")
        self.assertEqual(comparison["m05_ttft"]["answer"]["p50DeltaMs"], -100.0)
        self.assertEqual(comparison["m05_ttft"]["answer"]["p95DeltaMs"], -100.0)
        self.assertEqual(comparison["m06_total_duration"]["answer"]["p50DeltaMs"], -100.0)
        self.assertEqual(comparison["m07_tail_p95"]["p95DeltaMs"], -100.0)
        partial_comparison = data["comparisons"]["B1_vs_B2"]
        self.assertEqual(partial_comparison["pairCount"], 16)
        self.assertEqual(partial_comparison["unpairedQueryIds"]["B1"], [])
        self.assertEqual(partial_comparison["unpairedQueryIds"]["B2"], ["Q17", "Q18", "Q19", "Q20"])
        self.assertEqual(data["arms"]["B1p"]["metrics"]["m09_cpu_rss"]["status"], "MEASURED")
        self.assertEqual(data["arms"]["B1p"]["metrics"]["m09_cpu_rss"]["cpuDeltaCoreMsPerCompletedRequest"], 500.0)
        self.assertEqual(data["arms"]["B2"]["metrics"]["m09_cpu_rss"]["peakWorkingSetMiB"], 496.0)
        self.assertEqual(data["arms"]["B2"]["metrics"]["m04_retrieval_hit_rank"]["goldIndicators"]["hitAt5"]["status"], "MEASURED")
        markdown = out_md.read_text(encoding="utf-8")
        for label in (
            "1 유효 답변 완료율", "2 근거 있는데도 보류", "3 공개 인용/locator", "4 검색 적중·순위",
            "5 TTFT", "6 전체 완료 시간", "7 완료 P95", "8 모델/검색 호출", "9 CPU/RSS",
            "10 정책 충돌/공개동결 철회", "11 회귀/고위험 HOLD",
        ):
            self.assertIn(label, markdown)
        self.assertNotIn("query", set(self.all_keys(data)))
        self.assertIn("queryHash", json.dumps(data))

    def test_existing_b0_b1_dry_run_is_valid_and_never_fabricates_missing_b1_rows(self):
        b0 = ROOT / "var/chat-harmony-20261213/w0/d03/baseline_B0.json"
        b1 = ROOT / "var/chat-harmony-20261213/w0/d05/baseline_B1.json"
        b0_traces = ROOT / "var/chat-harmony-20261213/w0/d03/traces_B0.ndjson"
        b1_traces = ROOT / "var/chat-harmony-20261213/w0/d05/traces_B1.ndjson"
        for path in (b0, b1, b0_traces, b1_traces):
            self.assertTrue(path.exists(), str(path))
        out_json = self.dir / "dry.json"
        out_md = self.dir / "dry.md"
        argv = [
            "--b0", str(b0), "--b0-traces", str(b0_traces),
            "--b1", str(b1), "--b1-traces", str(b1_traces),
            "--out-json", str(out_json), "--out-md", str(out_md),
        ]
        stdout, stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            code = evaluator.main(argv)
        self.assertEqual((code, stderr.getvalue()), (0, ""))
        data = json.loads(out_json.read_text(encoding="utf-8"))
        self.assertEqual(data["inputs"]["B0"]["coverage"]["rows"], 20)
        self.assertEqual(data["inputs"]["B1"]["coverage"]["rows"], 16)
        self.assertEqual(data["inputs"]["B1"]["coverage"]["status"], "PARTIAL")
        self.assertEqual(data["inputs"]["B1"]["coverage"]["missingQueryIds"], ["Q17", "Q18", "Q19", "Q20"])
        self.assertEqual(len(data["arms"]["B1"]["metrics"]), 11)
        self.assertEqual(data["arms"]["B1"]["metrics"]["m09_cpu_rss"]["status"], evaluator.MISSING)
        self.assertIn("B0_vs_B1", data["comparisons"])
        self.assertNotIn("B1_vs_B2", data["comparisons"])
        comparison = data["comparisons"]["B0_vs_B1"]
        self.assertEqual(comparison["pairCount"], 16)
        self.assertNotIn("Q17", comparison["pairedQueryIds"])
        self.assertIsNotNone(data["arms"]["B0"]["metrics"]["m04_retrieval_hit_rank"]["totals"]["rag.lineage.retrievedCount"])
        markdown = out_md.read_text(encoding="utf-8")
        self.assertIn("B1: 16/20 rows, status PARTIAL", markdown)
        self.assertIn("missing queryIds Q17, Q18, Q19, Q20", markdown)
        self.assertNotIn("query", set(self.all_keys(data)))

    def test_output_overlap_with_input_is_rejected_without_rewriting_input(self):
        baseline = self.baselines["B0"]
        before = digest(baseline.read_text(encoding="utf-8"))
        argv = []
        for arm in evaluator.ARMS:
            argv.extend([f"--{arm.lower()}", str(self.baselines[arm])])
            argv.extend([f"--{arm.lower()}-traces", str(self.traces[arm])])
        argv.extend(["--out-json", str(baseline), "--out-md", str(self.dir / "overlap.md")])
        stdout, stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            code = evaluator.main(argv)
        self.assertEqual(code, 2)
        self.assertIn("output paths overlap", stderr.getvalue())
        self.assertEqual(digest(baseline.read_text(encoding="utf-8")), before)

    def test_resource_samples_fallback_computes_delta_and_peak_without_fabricating(self):
        path = self.dir / "sample-resources.json"
        path.write_text(json.dumps({
            "samples": [
                {"cpuMs": 1000.0, "rssBytes": 100 * 1024 * 1024},
                {"cpuMs": 1300.0, "rssBytes": 160 * 1024 * 1024},
                {"cpuMs": 1750.0, "rssBytes": 140 * 1024 * 1024},
            ]
        }), encoding="utf-8")
        summary = evaluator.summarize_resources(path)
        self.assertEqual(summary["cpuDeltaCoreMs"], 750.0)
        self.assertEqual(summary["peakWorkingSetMiB"], 160.0)
        self.assertEqual(summary["status"], "PARTIAL_MEASUREMENT")


if __name__ == "__main__":
    unittest.main()
