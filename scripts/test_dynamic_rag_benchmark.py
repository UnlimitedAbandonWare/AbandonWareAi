import base64
import json

import pytest

from dynamic_rag_benchmark import BASELINE, NOT_OBSERVED, compare, main, observations, read_measurements


def write(path, payload):
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def test_baseline_and_live_envelope_compare_only_matching_observations(tmp_path):
    after = write(tmp_path / "after.json", {"turns": [
        {"scenarioId": "fold_concept", "wallMs": 100,
         "turnTrace": {"fields": {"executionTrace": {"facts": {
             "rag.dynamic.searchCalls": 0, "rag.dynamic.kgActivated": False,
             "rag.dynamic.duplicateSearchSuppressed": False, "prompt.ragCount": 0,
         }}}}},
        {"scenarioId": "unmatched", "wallMs": 1},
    ]})
    output = tmp_path / "report.json"
    assert main(["--after", str(after), "--output", str(output)]) == 0
    report = json.loads(output.read_text(encoding="utf-8"))
    assert report["pairedScenarios"] == 1
    assert report["beforeOnlyScenarios"] == len(read_measurements(BASELINE)) - 1
    assert report["afterOnlyScenarios"] == 1
    latency = report["metrics"]["totalLatencyMs"]
    assert latency["afterObserved"] == 2
    assert latency["afterPairedMean"] == 100
    assert latency["delta"] == 100 - latency["beforePairedMean"]
    assert report["metrics"]["searchCalls"]["afterObserved"] == 1
    assert report["metrics"]["searchCalls"]["delta"] == NOT_OBSERVED
    for key in ("costUsd", "inputTokens", "outputTokens", "totalTokens"):
        assert report["metrics"][key]["delta"] == NOT_OBSERVED


def test_playwright_attachment_produces_paired_route_lifecycle_deltas(tmp_path):
    baseline = {"id": "attribute", "metrics": {
        "searchCalls": 3, "dedupedCount": 0, "ragCalls": 2, "ragActivated": True, "ragEvidenceCount": 4, "kgCalls": 1,
        "kgActivated": True, "llmCalls": 2, "agentCalls": 1, "ttftMs": 100, "totalLatencyMs": 500,
        "duplicateSearchSuppressed": False, "reuseHit": False, "reuseInvalidated": False,
        "unnecessaryContextCount": 3, "providerFallbackCount": 1, "followUpCorrect": False,
        "inputTokens": 900, "outputTokens": 100, "totalTokens": 1000, "costUsd": 0.01,
    }}
    after = {"id": "attribute", "metrics": {
        "searchCalls": 1, "dedupedCount": 2, "ragCalls": 1, "ragActivated": True, "ragEvidenceCount": 2, "kgCalls": 0,
        "kgActivated": False, "llmCalls": 1, "agentCalls": 0, "ttftMs": 40, "totalLatencyMs": 210,
        "duplicateSearchSuppressed": True, "reuseHit": True, "reuseInvalidated": False,
        "unnecessaryContextCount": 1, "providerFallbackCount": 0, "followUpCorrect": True,
        "inputTokens": 400, "outputTokens": 100, "totalTokens": 500, "costUsd": 0.005,
    }}
    body = base64.b64encode(json.dumps(after).encode()).decode()
    attachment = {"name": "dynamic-rag-measurement", "contentType": "application/json", "body": body}
    path = write(tmp_path / "playwright.json", {
        "suites": [{"specs": [{"tests": [{"results": [{"attachments": [attachment]}]}]}]}],
    })
    report = compare(read_measurements(write(tmp_path / "before.json", baseline)), read_measurements(path))
    deltas = {key: data["delta"] for key, data in report["metrics"].items()}
    assert deltas == {
        "searchCalls": -2, "dedupedCount": 2, "ragCalls": -1, "ragActivated": 0, "ragEvidenceCount": -2, "kgCalls": -1,
        "kgActivated": -1, "llmCalls": -1, "agentCalls": -1, "ttftMs": -60, "totalLatencyMs": -290,
        "duplicateSearchSuppressed": 1, "reuseHit": 1, "reuseInvalidated": 0,
        "unnecessaryContextCount": -2, "providerFallbackCount": -1, "followUpAccuracy": 1,
        "inputTokens": -500, "outputTokens": 0, "totalTokens": -500, "costUsd": -0.005,
        "firstBodyMs": NOT_OBSERVED, "serverElapsedMs": NOT_OBSERVED,
    }


def test_missing_metrics_distinguish_provider_timing_and_prevent_inference():
    metrics = observations({"id": "stale", "facts": {
        "rag.dynamic.reuseOutcome": "staleness_requires_fresh_evidence",
        "executionMode.httpAttempts": 3, "chat.llm.oauthTransports": 2,
        "followUpCorrect": "true", "inputTokens": True, "outputTokens": -1,
    }, "controllerFirstBodyMs": 17})
    assert metrics["reuseInvalidated"] == 1
    assert metrics["reuseHit"] == 0
    assert metrics["firstBodyMs"] == 17
    for name in ("searchCalls", "agentCalls", "llmCalls", "ttftMs", "followUpAccuracy",
                 "inputTokens", "outputTokens", "costUsd"):
        assert metrics[name] is None
    assert observations({"facts": {"chat.llm.authOnly": True, "chat.llm.oauthTransports": 0}})["llmCalls"] == 0
    assert observations({"turnTrace": None, "facts": None, "metrics": None})["searchCalls"] is None


def test_duplicate_scenario_ids_fail_instead_of_overwriting_one_turn(tmp_path):
    path = write(tmp_path / "after.json", [{"id": "duplicate"}, {"scenarioId": "duplicate"}])
    with pytest.raises(ValueError, match="duplicate measurement ID"):
        read_measurements(path)


def test_pairs_distinguish_matched_mismatched_and_unobserved_model_routes(tmp_path):
    route = {"observedProvider": "oauth", "observedModel": "observed-model"}
    before = write(tmp_path / "before.json", [
        {"id": key, "wallMs": 100, **route}
        for key in ("match", "different-model", "different-provider", "requested-only")
    ])
    after = write(tmp_path / "after.json", [
        {"id": "match", "wallMs": 90, "turnTrace": {"fields": {"executionTrace": {"facts": route}}}},
        {"id": "different-model", "wallMs": 900, **{**route, "observedModel": "other"}},
        {"id": "different-provider", "wallMs": 800, **{**route, "observedProvider": "other"}},
        {"id": "requested-only", "wallMs": 60, "requestedModel": route["observedModel"],
         "observedProvider": route["observedProvider"]},
    ])
    default = compare(read_measurements(before), read_measurements(after))
    assert default["pairedScenarios"] == 2
    assert default["routeMismatchScenarios"] == 2
    output = tmp_path / "strict.json"
    assert main(["--before", str(before), "--after", str(after), "--output", str(output),
                 "--require-observed-route-match"]) == 0
    strict = json.loads(output.read_text(encoding="utf-8"))
    assert strict["pairedScenarios"] == 1
    assert strict["routeMissingScenarios"] == 1
    assert strict["metrics"]["totalLatencyMs"]["delta"] == -10
    assert strict["metrics"]["totalLatencyMs"]["afterObserved"] == 4
