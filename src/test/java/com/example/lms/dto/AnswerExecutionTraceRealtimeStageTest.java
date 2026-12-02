package com.example.lms.dto;

import java.util.ArrayList;
import java.util.Base64;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;

import static org.assertj.core.api.Assertions.assertThat;

class AnswerExecutionTraceRealtimeStageTest {
    private static final List<String> TWELVE_TIMING_KEYS = List.of(
            "rag.pipeline.preparation.history_load.latencyMs",
            "rag.pipeline.preparation.intent_decision.latencyMs",
            "rag.pipeline.preparation.query_rewrite.latencyMs",
            "rag.pipeline.preparation.planning.latencyMs",
            "rag.pipeline.preparation.web_search.latencyMs",
            "rag.pipeline.preparation.vector_graph.latencyMs",
            "rag.pipeline.preparation.rerank.latencyMs",
            "rag.pipeline.preparation.memory_context_compress.latencyMs",
            "rag.pipeline.preparation.evidence_assembly.latencyMs",
            "rag.pipeline.preparation.prompt_build.latencyMs",
            "rag.stream.firstModelTokenMs",
            "rag.stream.firstSseTokenSentMs");

    @Test
    void serializesTwelveRealtimeTimingFactsThroughLiveAndSavedReceipts() {
        var input = new LinkedHashMap<String, Object>();
        for (int index = 0; index < TWELVE_TIMING_KEYS.size(); index++) {
            input.put(TWELVE_TIMING_KEYS.get(index), 10L + index);
        }

        var trace = AnswerExecutionTrace.capture(input, "synthetic-model", true, 37);

        assertThat(trace.facts()).containsAllEntriesOf(input)
                .containsEntry("requestedModel", "synthetic-model")
                .containsEntry("ragUsed", true)
                .containsEntry("serverElapsedMs", 37L);
        assertThat(trace.encode()).isNotNull();
        var restored = AnswerExecutionTrace.decode(trace.encode());
        assertThat(restored).isEqualTo(trace);
        assertThat(restored.facts()).containsAllEntriesOf(input);
    }

    @Test
    void missingOrInvalidTimingFieldsAreOmittedInsteadOfCoercedToZero() {
        String explicitZero = "rag.pipeline.preparation.history_load.latencyMs";
        var input = new LinkedHashMap<String, Object>();
        input.put(explicitZero, 0L);
        input.put("rag.pipeline.preparation.intent_decision.latencyMs", "unknown");
        input.put("rag.pipeline.preparation.query_rewrite.latencyMs", -1L);
        input.put("rag.pipeline.preparation.planning.latencyMs", null);

        var trace = AnswerExecutionTrace.capture(input, null, true, 9);

        assertThat(trace.facts()).containsEntry(explicitZero, 0L);
        var omittedKeys = TWELVE_TIMING_KEYS.stream().filter(key -> !explicitZero.equals(key)).toList();
        assertThat(trace.facts()).doesNotContainKeys(omittedKeys.toArray(String[]::new));
        assertThat(trace.encode()).isNotNull();
        assertThat(AnswerExecutionTrace.decode(trace.encode()).facts())
                .doesNotContainKeys(omittedKeys.toArray(String[]::new));
    }

    @Test
    void searchReceiptsAreScopedToTheCurrentRequestAcrossEncodeDecode() {
        String currentRequest = "hash:aaaaaaaaaaaa";
        String foreignRequest = "hash:bbbbbbbbbbbb";
        String retrieval = "hash:111111111111";
        String search = "hash:222222222222";
        String foreignRetrieval = "hash:999999999999";
        String foreignSearch = "hash:888888888888";
        var current = searchRow(currentRequest, retrieval, search, 3);
        var foreign = searchRow(foreignRequest, foreignRetrieval, foreignSearch, 9);
        var input = new LinkedHashMap<String, Object>();
        input.put("requestId", currentRequest);
        input.put("retrievalExecutionId", retrieval);
        input.put("searchExecutionId", search);
        input.put("web.brave.attempt.runs", List.of(foreign, current));

        var trace = AnswerExecutionTrace.capture(input, null, true, 21);

        assertThat(trace.searches()).isNotEmpty();
        assertThat(trace.searches()).anySatisfy(row -> assertThat(row)
                .containsEntry("requestId", currentRequest)
                .containsEntry("retrievalExecutionId", retrieval)
                .containsEntry("searchExecutionId", search)
                .containsEntry("receiptBinding", "search_execution"));
        assertNoForeignSearchCorrelation(trace.searches(), foreignRequest, foreignRetrieval, foreignSearch);
        assertThat(trace.encode()).isNotNull();
        var restored = AnswerExecutionTrace.decode(trace.encode());
        assertThat(restored.searches()).isEqualTo(trace.searches());
        assertNoForeignSearchCorrelation(restored.searches(), foreignRequest, foreignRetrieval, foreignSearch);
    }

    @Test
    void captureTrimsOversizedRealtimeReceiptsBelowThe8192ByteCap() {
        var projectedStages = oversizedProjectedStages();
        var oversizedFacts = new LinkedHashMap<String, Object>();
        for (int index = 0; index < TWELVE_TIMING_KEYS.size(); index++) {
            oversizedFacts.put(TWELVE_TIMING_KEYS.get(index), 1_000L + index);
        }
        oversizedFacts.put("requestedModel", "synthetic-model");
        oversizedFacts.put("ragUsed", true);
        oversizedFacts.put("serverElapsedMs", 1_234L);
        oversizedFacts.put("rag.dynamic.route", "HYBRID_AGENTIC_RAG");
        oversizedFacts.put("chat.subsystem.overallState", "VERIFIED_OK");
        var untrimmed = new AnswerExecutionTrace(oversizedFacts, projectedStages, List.of(), List.of(), List.of());
        assertThat(untrimmed.encode()).isNull();

        var input = new LinkedHashMap<String, Object>(oversizedFacts);
        input.remove("requestedModel");
        input.remove("ragUsed");
        input.remove("serverElapsedMs");
        input.put("orch.events.v1", rawEventsFromProjected(projectedStages));

        var trace = AnswerExecutionTrace.capture(input, "synthetic-model", true, 1_234);

        assertThat(trace.encode()).isNotNull();
        assertThat(Base64.getUrlDecoder().decode(trace.encode()).length).isLessThanOrEqualTo(8_192);
        assertThat(trace.facts()).doesNotContainKeys(TWELVE_TIMING_KEYS.toArray(String[]::new))
                .containsEntry("requestedModel", "synthetic-model")
                .containsEntry("ragUsed", true)
                .containsEntry("serverElapsedMs", 1_234L)
                .containsEntry("rag.dynamic.route", "HYBRID_AGENTIC_RAG")
                .containsEntry("chat.subsystem.overallState", "VERIFIED_OK");
        assertThat(trace.stages().size()).isLessThan(20);
        assertThat(AnswerExecutionTrace.decode(trace.encode())).isEqualTo(trace);
        assertThat(AnswerExecutionTrace.decode(Base64.getUrlEncoder().withoutPadding()
                .encodeToString(new byte[8_193]))).isNull();
    }

    private static void assertNoForeignSearchCorrelation(List<Map<String, Object>> rows, String foreignRequest,
            String foreignRetrieval, String foreignSearch) {
        assertThat(rows).allSatisfy(row -> {
            assertThat(row).doesNotContainEntry("requestId", foreignRequest)
                    .doesNotContainEntry("retrievalExecutionId", foreignRetrieval)
                    .doesNotContainEntry("searchExecutionId", foreignSearch);
        });
    }

    private static LinkedHashMap<String, Object> searchRow(String request, String retrieval, String search, int returned) {
        var row = new LinkedHashMap<String, Object>();
        row.put("requestId", request);
        row.put("retrievalExecutionId", retrieval);
        row.put("searchExecutionId", search);
        row.put("provider", "brave");
        row.put("queryHash", "hash:abcdef012345");
        row.put("countScope", "single_response_items_array");
        row.put("clientAttemptBoundary", "webclient_subscription");
        row.put("clientAttemptObserved", true);
        row.put("providerReceiptObserved", true);
        row.put("httpStatus", 200);
        row.put("returnedCount", returned);
        row.put("rawSize", returned);
        row.put("parsedCount", returned);
        row.put("afterFilterCount", returned);
        return row;
    }

    private static List<Map<String, Object>> oversizedProjectedStages() {
        var rows = new ArrayList<Map<String, Object>>();
        for (int index = 1; index <= 20; index++) {
            var row = new LinkedHashMap<String, Object>();
            row.put("seq", (long) index);
            row.put("stage", label("stage", index));
            row.put("step", label("step", index));
            row.put("component", label("component", index));
            row.put("status", label("status", index));
            row.put("durationMs", 1_000L + index);
            row.put("returnedCount", 20L + index);
            row.put("queryHash", "hash:abcdef012345");
            row.put("queryLen", 512L);
            row.put("failureAction", label("action", index));
            row.put("reason", label("failure", index));
            rows.add(row);
        }
        return rows;
    }

    private static List<Map<String, Object>> rawEventsFromProjected(List<Map<String, Object>> projected) {
        var rows = new ArrayList<Map<String, Object>>();
        for (Map<String, Object> stage : projected) {
            var row = new LinkedHashMap<String, Object>();
            row.put("seq", stage.get("seq"));
            row.put("stage", stage.get("stage"));
            row.put("step", stage.get("step"));
            row.put("component", stage.get("component"));
            row.put("status", stage.get("status"));
            row.put("input", Map.of("queryHash", stage.get("queryHash"), "queryLen", stage.get("queryLen")));
            row.put("output", Map.of("durationMs", stage.get("durationMs"), "returnedCount", stage.get("returnedCount")));
            row.put("failure", Map.of("reasonCode", stage.get("reason")));
            row.put("control", Map.of("action", stage.get("failureAction")));
            rows.add(row);
        }
        return rows;
    }

    private static String label(String prefix, int index) {
        String base = prefix + "_" + index + "_";
        return (base + "x".repeat(64)).substring(0, 64);
    }
}
