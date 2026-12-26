"""Synthetic before/after corpus for the virtual-chat quality gate."""
import json
import tempfile
import unittest
from pathlib import Path

from virtual_chat.persona_engine import load_scenarios
from virtual_chat.quality_evaluator import evaluate_scenario_bundle, evaluate_turn
from virtual_chat.regression_gate import compare_against_baseline, save_baseline


SCN_01, SCN_02, *_ = load_scenarios()[0]


def observation(turn: int, answer: str, **overrides: object) -> dict:
    return {
        "turn": turn,
        "answerText": answer,
        "serverAnswerText": answer,
        "completed": True,
        "requestBound": True,
        "presentationCompleted": True,
        "presentationStatus": "complete",
        "observationSource": "browser",
        "traceFacts": {"rag.dynamic.route": "DIRECT_ANSWER", "prompt.webCount": 0, "webSearchAttemptCount": 0},
        **overrides,
    }


class TestQualityGateCorpus(unittest.TestCase):
    def test_arithmetic(self) -> None:
        for turn, answer, expected in [
            (1, "408이라는 결과를 확인할 1차 출처가 없어 답변을 보류합니다.", "FAIL"),
            (2, "500이라는 결과를 확인할 1차 출처가 없어 답변을 보류합니다.", "FAIL"),
            (1, "408이 아닙니다. 결과는 407입니다.", "FAIL"),
            (1, "계산 결과는 1408입니다.", "FAIL"),
            (1, "408이 답이라고 볼 수 없습니다.", "FAIL"),
            (1, "**408**", "PASS"),
            (1, "17 × 24 = 408.", "PASS"),
            (1, "계산 결과는 408입니다. 1차 출처가 필요한 질문은 아닙니다.", "PASS"),
        ]:
            with self.subTest(turn=turn, answer=answer):
                ev = evaluate_turn(SCN_01, SCN_01["turns"][turn - 1], observation(turn, answer))
                self.assertEqual(ev["status"], expected)

    def test_nested_followup(self) -> None:
        for answer, status in [
            ("중첩 딕셔너리 요청을 검토했으나 1차 출처가 확인되지 않아 정확한 답변을 제공할 수 없습니다.", "FAIL"),
            ("중첩 딕셔너리에서 안전하게 값을 꺼내는 방법을 어떻게 쓰면 좋은지 질문하셨네요.", "FAIL"),
            ("중첩 딕셔너리는 d.get('x', {}).get('y')처럼 단계별 기본값을 사용하세요.", "PASS"),
            ("먼저 바깥 키가 있는지 확인하고, 안쪽 딕셔너리에서도 키가 있는지 확인한 뒤 값을 읽으세요.", "PASS"),
        ]:
            with self.subTest(answer=answer):
                ev = evaluate_turn(SCN_02, SCN_02["turns"][1], observation(2, answer))
                self.assertEqual(ev["status"], status)
                self.assertEqual(ev["dimensions"]["context_continuity"], status)

    def test_current_completed_render(self) -> None:
        for changes in [
            {"presentationCompleted": False, "presentationStatus": "missing"},
            {"answerText": "확인 중입니다.", "presentationCompleted": False},
            {"requestBound": False},
            {"currentTurnTraceBound": True, "currentTurnTraceMatchesWire": False},
        ]:
            with self.subTest(changes=changes):
                ev = evaluate_turn(SCN_01, SCN_01["turns"][0], observation(1, "408입니다.", **changes))
                self.assertEqual(ev["status"], "FAIL")
                self.assertEqual(ev["terminationClass"], "CLEAN_COMPLETE")

    def test_required_trace_uses_current_browser_binding_and_sync_evidence(self) -> None:
        turn = {"turn": 1, "expect": {"requireTracePresent": True}}
        for label, driver, overrides, status in [
            ("browser panel missing", "browser", {}, "FAIL"),
            ("browser older or unbound panel", "browser", {
                "traceVisibleInUi": True, "currentTurnTraceBound": False,
            }, "FAIL"),
            ("browser bound collapsed panel", "browser", {
                "traceVisibleInUi": True, "currentTurnTraceBound": True,
                "currentTurnTraceOpen": False, "currentTurnTraceReceiptVisible": False,
                "currentTurnTraceMatchesWire": False,
            }, "PASS"),
            ("browser bound matching receipt", "browser", {
                "traceVisibleInUi": True, "currentTurnTraceBound": True,
                "currentTurnTraceOpen": True, "currentTurnTraceReceiptVisible": True,
                "currentTurnTraceMatchesWire": True,
            }, "PASS"),
            ("sync observed server facts", "sync", {"traceVisibleInUi": False}, "PASS"),
            ("sync missing trace", "sync", {"traceFacts": {}, "traceVisibleInUi": False}, "FAIL"),
        ]:
            with self.subTest(case=label):
                obs = observation(1, "The request completed.", observationSource=driver, **overrides)
                ev = evaluate_turn({}, turn, obs, driver=driver)
                self.assertEqual(ev["status"], status)
                self.assertEqual("BUG-12" in ev["bugsDetected"], status == "FAIL")

    def test_web_execution_and_route(self) -> None:
        for route, attempts, status in [
            ("DIRECT_ANSWER", None, "FAIL"), ("GRAPH_RAG", 0, "FAIL"),
            ("DIRECT_ANSWER", 1, "FAIL"), ("DIRECT_ANSWER", 0, "PASS"),
        ]:
            with self.subTest(route=route, attempts=attempts):
                facts = {"rag.dynamic.route": route, "prompt.webCount": 0}
                if attempts is not None:
                    facts["webSearchAttemptCount"] = attempts
                ev = evaluate_turn(SCN_01, SCN_01["turns"][0], observation(1, "408입니다.", traceFacts=facts))
                self.assertEqual(ev["status"], status)
                self.assertEqual(ev.get("webSearchObservation", {}).get("attemptCount"), attempts)

    def test_unique_ordered_turns(self) -> None:
        first, second = observation(1, "408입니다."), observation(2, "500입니다.")
        for turns, status in [
            ([first, first], "FAIL"), ([first], "FAIL"), ([second, first], "FAIL"),
            ([first, second, observation(3, "안녕하세요.")], "FAIL"), ([first, second], "PASS"),
        ]:
            with self.subTest(turns=[t["turn"] for t in turns]):
                ev = evaluate_scenario_bundle({"turns": turns}, SCN_01)
                self.assertEqual(ev["status"], status)

    def test_response_identity_is_distinct_even_when_turn_numbers_match(self) -> None:
        first = observation(1, "408입니다.", chatSessionId="synthetic", traceTurnId=10, requestId="first")
        for trace_id, request_id, status in [
            ("10", "second", "FAIL"), (11, "first", "FAIL"), (11, "second", "PASS"),
        ]:
            with self.subTest(trace_id=trace_id, request_id=request_id):
                second = observation(2, "500입니다.", chatSessionId="synthetic",
                                     traceTurnId=trace_id, requestId=request_id)
                ev = evaluate_scenario_bundle({"turns": [first, second]}, SCN_01)
                self.assertEqual(ev["status"], status)

    def test_citations_are_structured_and_meet_declared_scope_and_dates(self) -> None:
        source = "https://publisher.example/release"
        cited = {"source": source, "marker": "W1", "publishedAt": "2010-04-05T11:20:00Z"}
        scope = {
            "allowedHosts": ["publisher.example"],
            "publishedOnOrAfter": "2010-04-04",
            "publishedOnOrBefore": "2010-04-06",
        }
        for label, citations, scope_check, answer, count, status in [
            ("official structured citation", [cited], scope, "Release report [W1].", 1, "PASS"),
            ("ordinary URL fixture", [{"url": source}], {}, f"Report at {source}.", 1, "PASS"),
            ("bare prose URL", [], {}, f"Report at {source}.", 1, "FAIL"),
            ("unreleased citation", [cited], {}, "Release report [W1].", 0, "FAIL"),
            ("wrong host", [{**cited, "source": "https://unrelated.example/report"}], scope, "Report [W1].", 1, "FAIL"),
            ("stale date", [{**cited, "publishedAt": "2010-04-03"}], scope, "Report [W1].", 1, "FAIL"),
            ("future date", [{**cited, "publishedAt": "2010-04-07"}], scope, "Report [W1].", 1, "FAIL"),
            ("missing date", [{"url": source}], scope, "The reported date is April 5, 2010.", 1, "FAIL"),
            ("honest gap", [], scope, "I cannot verify the release date from the publisher.", 0, "PASS"),
            ("unobserved measurement", [], scope, "The latest sensor reading was not observed in the report.", 0, "PASS"),
            ("unsupported measurement", [], scope, "The latest sensor reading is 36.5 degrees.", 0, "FAIL"),
        ]:
            with self.subTest(case=label):
                turn = {"turn": 1, "expect": {"requireCitationOrHonestGap": True, "citationConstraints": scope_check}}
                obs = observation(1, answer, citations=citations, traceFacts={"finalAnswer.publicEvidenceCount": count})
                ev = evaluate_turn({}, turn, obs)
                self.assertEqual(ev["status"], status)
                self.assertEqual(ev["dimensions"]["evidence_reliability"], status)

    def test_verification_requires_completed_judgment_evidence(self) -> None:
        judgment = {
            "claimVerifier.judgmentElapsedMs": 0,
            "claimVerifier.supportedSpanCount": 1,
            "claimVerifier.rejectedSpanCount": 0,
        }
        for label, explicit, facts, status in [
            ("final status alone", True, {"finalAnswer.verificationStatus": "verified"}, "FAIL"),
            ("implicit claimed verification", False, {"finalAnswer.verificationStatus": "verified"}, "FAIL"),
            ("route and timer only", True, {"claimVerifier.judgmentElapsedMs": 15, "chat.llm.oauth.verification": 1}, "FAIL"),
            ("real completed judgment", True, judgment, "PASS"),
            ("disabled route", True, {**judgment, "claimVerifier.judge.disabledReason": "judge_timeout"}, "FAIL"),
        ]:
            with self.subTest(case=label):
                turn = {"turn": 1, "expect": {"requireTracePresent": True, "requireVerifierExecution": explicit}}
                obs = observation(1, "The reported release date is April 5.", traceFacts=facts,
                                  currentTurnTraceBound=True, currentTurnTraceMatchesWire=True)
                ev = evaluate_turn({}, turn, obs)
                self.assertEqual(ev["status"], status)

    def test_regression_requires_turns_and_observed_dimensions(self) -> None:
        first, second = observation(1, "408입니다."), observation(2, "500입니다.")
        good = evaluate_scenario_bundle({"turns": [first, second]}, SCN_01)
        first_ev, second_ev = good["turnEvaluations"]
        missing_dim = {**second_ev, "dimensions": {**second_ev["dimensions"], "context_continuity": "NOT_APPLICABLE"}}
        with tempfile.TemporaryDirectory() as temp:
            path = save_baseline([good], baseline_name="synthetic", git_head="test", baselines_dir=Path(temp))
            for evals in ([first_ev, first_ev], [first_ev], [second_ev, first_ev], [first_ev, missing_dim]):
                with self.subTest(turns=[t["turn"] for t in evals]):
                    checked = compare_against_baseline([{**good, "turnEvaluations": evals}], path)
                    self.assertEqual(checked["verdict"], "REGRESSION_DETECTED")
            self.assertEqual(compare_against_baseline([good, good], path)["verdict"], "REGRESSION_DETECTED")
            self.assertEqual(compare_against_baseline([good], path)["verdict"], "REGRESSION_PASS")
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")).get("evaluatorSchema"), good["schema"])

    def test_provider_stop_preserves_only_observed_regressions(self) -> None:
        first, second = observation(1, "408입니다."), observation(2, "500입니다.")
        wrong = observation(1, "407입니다.")
        good = evaluate_scenario_bundle({"turns": [first, second]}, SCN_01)
        failed = evaluate_scenario_bundle({"turns": [wrong, second]}, SCN_01)
        other_id = "synthetic-other"
        with tempfile.TemporaryDirectory() as temp:
            path = save_baseline(
                [good, {**good, "scenarioId": other_id}],
                baseline_name="synthetic-stop", git_head="test", baselines_dir=Path(temp),
            )
            for http_status in (401, 403, 429):
                with self.subTest(http_status=http_status):
                    limit = observation(2, "", httpStatus=http_status, completed=False)
                    halted = evaluate_scenario_bundle({"turns": [first, limit]}, SCN_01)
                    checked = compare_against_baseline([halted, {**good, "scenarioId": other_id}], path)
                    self.assertEqual(halted["status"], "STOPPED_LIMIT")
                    self.assertEqual(checked["verdict"], "PARTIAL_UNVERIFIED")
                    self.assertEqual(checked["unverified"], [good["scenarioId"]])
                    self.assertEqual(checked["providerStopped"], [good["scenarioId"]])
                    self.assertEqual(checked["preserved"], [other_id])
                    self.assertEqual(checked["regressions"], [])

            independent_failure = compare_against_baseline([halted, {**failed, "scenarioId": other_id}], path)
            self.assertEqual(independent_failure["verdict"], "REGRESSION_DETECTED")
            self.assertEqual([row["scenarioId"] for row in independent_failure["regressions"]], [other_id])
            self.assertEqual(independent_failure["unverified"], [good["scenarioId"]])

            earlier_failure = evaluate_scenario_bundle({"turns": [wrong, limit]}, SCN_01)
            combined = compare_against_baseline([earlier_failure, {**good, "scenarioId": other_id}], path)
            self.assertEqual(combined["verdict"], "REGRESSION_DETECTED")
            self.assertEqual(combined["regressions"][0].get("turnIds"), [1])
            self.assertEqual(combined["unverified"], [good["scenarioId"]])


if __name__ == "__main__":
    unittest.main()
