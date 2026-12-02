package com.example.lms.dto;

import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;

import static org.assertj.core.api.Assertions.assertThat;

class AnswerExecutionTraceSearchProjectionTest {
    private static final String RETRIEVAL = "hash:111111111111";
    private static final String SEARCH = "hash:222222222222";
    private static final String ATTEMPT = "hash:333333333333";
    private static final String FOREIGN_RETRIEVAL = "hash:999999999999";
    private static final String FOREIGN_SEARCH = "hash:888888888888";
    private static final String FOREIGN_ATTEMPT = "hash:777777777777";

    @Test
    void sameRequestMethodFailureWireHttp200AndFilteredZeroStayDistinct() {
        var rows = List.of(
                methodRow(RETRIEVAL, SEARCH, "naver", "PROVIDER_ERROR", 0),
                foreignWireRow(),
                wireRow(RETRIEVAL, SEARCH, ATTEMPT, "naver", 200, 5, 0, "FILTER_ZERO"));
        var trace = AnswerExecutionTrace.capture(Map.of(
                "retrievalExecutionId", RETRIEVAL,
                "searchExecutionId", SEARCH,
                "web.naver.filter.runs", rows), "synthetic-model", true, 42);

        assertThat(trace.searches()).anySatisfy(row -> {
            assertThat(row).containsEntry("receiptKind", "hybrid_provider_search_method")
                    .containsEntry("requestCountScope", "provider_search_method")
                    .containsEntry("failureReason", "PROVIDER_ERROR")
                    .containsEntry("resultCount", 0L)
                    .containsEntry("receiptBinding", "search_execution");
            assertThat(row).doesNotContainKeys("httpStatus", "afterFilterCount");
        });
        assertThat(trace.searches()).anySatisfy(row -> {
            assertThat(row).containsEntry("receiptKind", "provider_wire")
                    .containsEntry("countScope", "single_response_items_array")
                    .containsEntry("clientAttemptBoundary", "webclient_subscription")
                    .containsEntry("httpStatus", 200L)
                    .containsEntry("rawSize", 5L)
                    .containsEntry("afterFilterCount", 0L)
                    .containsEntry("failureClass", "FILTER_ZERO")
                    .containsEntry("cooldownTrigger", "provider_receipt")
                    .containsEntry("cooldownScope", "search_execution")
                    .containsEntry("hydrationOutcome", "access_failed")
                    .containsEntry("receiptBinding", "search_execution")
                    .containsEntry("providerAttemptId", ATTEMPT);
        });
        assertThat(trace.searches()).noneSatisfy(row ->
                assertThat(row).containsEntry("retrievalExecutionId", FOREIGN_RETRIEVAL));
        assertThat(trace.searches()).noneSatisfy(row ->
                assertThat(row).containsEntry("providerAttemptId", FOREIGN_ATTEMPT));
    }

    @Test
    void lateMatchingSuccessSurvivesAndCacheAndAwaitTimeoutRemainDistinct() {
        var foreignEarly = wireRow(FOREIGN_RETRIEVAL, FOREIGN_SEARCH, FOREIGN_ATTEMPT,
                "brave", 200, 8, 8, "NONE");
        var fillerUnknown = new LinkedHashMap<String, Object>();
        fillerUnknown.put("provider", "brave");
        fillerUnknown.put("rawCount", 3);
        fillerUnknown.put("afterFilterCount", 0);
        var success = wireRow(RETRIEVAL, SEARCH, ATTEMPT, "brave", 200, 8, 8, "NONE");
        success.put("startedAtEpochMs", 1_700_000_000_100L);
        success.put("finishedAtEpochMs", 1_700_000_000_200L);
        var cache = cacheRow(RETRIEVAL, SEARCH, "brave");
        cache.put("startedAtEpochMs", 1_700_000_000_300L);
        cache.put("finishedAtEpochMs", 1_700_000_000_300L);
        var trace = AnswerExecutionTrace.capture(Map.of(
                "web.brave.attempt.runs", List.of(foreignEarly, fillerUnknown, success, cache),
                "web.await.events", List.of(Map.of(
                        "engine", "NovaAnalyze", "stage", "hard", "step", "planner_search",
                        "cause", "timeout_hard", "waitedMs", 1800, "timeoutMs", 1800)),
                "retrievalExecutionId", RETRIEVAL), null, true, 21);

        assertThat(trace.searches()).anySatisfy(row -> {
            assertThat(row).containsEntry("provider", "brave")
                    .containsEntry("receiptKind", "provider_wire")
                    .containsEntry("httpStatus", 200L)
                    .containsEntry("returnedCount", 8L)
                    .containsEntry("afterFilterCount", 8L)
                    .containsEntry("receiptBinding", "search_execution");
        });
        assertThat(trace.searches()).anySatisfy(row -> {
            assertThat(row).containsEntry("provider", "brave")
                    .containsEntry("receiptKind", "provider_cache")
                    .containsEntry("cacheHit", true)
                    .containsEntry("outcome", "CACHE_HIT")
                    .containsEntry("clientAttemptObserved", false)
                    .containsEntry("providerReceiptObserved", false);
            assertThat(row).doesNotContainKeys("httpStatus", "failureReason");
        });
        assertThat(trace.searches()).anySatisfy(row -> {
            assertThat(row).containsEntry("engine", "NovaAnalyze")
                    .containsEntry("receiptKind", "await_attempt")
                    .containsEntry("receiptBinding", "unknown")
                    .containsEntry("cause", "timeout_hard")
                    .containsEntry("waitedMs", 1800L)
                    .containsEntry("timeoutMs", 1800L);
            assertThat(row).doesNotContainKeys("cacheHit", "httpStatus");
        });
        assertThat(trace.searches()).noneSatisfy(row ->
                assertThat(row).containsEntry("retrievalExecutionId", FOREIGN_RETRIEVAL));
    }

    @Test
    void unknownCountsAreAbsentAndExplicitZeroSurvivesSerializationAndRestore() {
        var wire = wireRow(RETRIEVAL, SEARCH, ATTEMPT, "naver", 200, 4, 0, "FILTER_ZERO");
        wire.put("httpStatus", "unknown");
        wire.put("returnedCount", "unknown");
        wire.put("rawSize", "unknown");
        wire.put("parsedCount", "unknown");
        wire.put("resultCount", "unknown");
        wire.put("requestCount", "unknown");
        wire.put("query", "private raw query");
        wire.put("url", "https://invalid.example/private");
        wire.put("authorization", "private-token");
        wire.put("providerBody", "raw provider body");
        var receipt = AnswerExecutionTrace.capture(Map.of(
                "retrievalExecutionId", RETRIEVAL,
                "web.naver.filter.runs", List.of(wire)), null, true, 19);

        assertThat(receipt.encode()).isNotNull();
        var restored = AnswerExecutionTrace.decode(receipt.encode());
        assertThat(restored).isEqualTo(receipt);
        assertThat(restored.searches()).singleElement().satisfies(row -> {
            assertThat(row).containsEntry("afterFilterCount", 0L)
                    .containsEntry("retrievalExecutionId", RETRIEVAL)
                    .containsEntry("searchExecutionId", SEARCH)
                    .containsEntry("providerAttemptId", ATTEMPT)
                    .containsEntry("receiptBinding", "search_execution");
            assertThat(row).doesNotContainKeys("httpStatus", "returnedCount", "rawSize", "parsedCount",
                    "resultCount", "requestCount", "query", "url", "authorization", "providerBody");
        });
        assertThat(receipt.encode()).doesNotContain("private");
    }

    @Test
    void unboundLegacyFilterReceiptRemainsUnknownWhileForeignRowsAreExcluded() {
        var legacyFilter = new LinkedHashMap<String, Object>();
        legacyFilter.put("runId", 7L);
        legacyFilter.put("rawSize", 4);
        legacyFilter.put("afterFilterCount", 0);
        legacyFilter.put("strictMode", true);
        var foreign = foreignWireRow();
        var trace = AnswerExecutionTrace.capture(Map.of(
                "retrievalExecutionId", RETRIEVAL,
                "web.naver.filter.runs", List.of(legacyFilter, foreign)), null, true, 13);

        assertThat(trace.searches()).anySatisfy(row -> {
            assertThat(row).containsEntry("receiptKind", "provider_filter")
                    .containsEntry("receiptBinding", "unknown")
                    .containsEntry("rawSize", 4L)
                    .containsEntry("afterFilterCount", 0L);
            assertThat(row).doesNotContainKeys("retrievalExecutionId", "searchExecutionId", "providerAttemptId", "strictMode");
        });
        assertThat(trace.searches()).noneSatisfy(row ->
                assertThat(row).containsEntry("retrievalExecutionId", FOREIGN_RETRIEVAL));
    }

    private static Map<String, Object> methodRow(String retrieval, String search, String provider,
            String failure, int resultCount) {
        var row = new LinkedHashMap<String, Object>();
        row.put("retrievalExecutionId", retrieval);
        row.put("searchExecutionId", search);
        row.put("providerAttemptId", ATTEMPT);
        row.put("receiptKind", "hybrid_provider_search_method");
        row.put("provider", provider);
        row.put("requestCount", 1);
        row.put("requestCountScope", "provider_search_method");
        row.put("resultCount", resultCount);
        row.put("cacheHit", false);
        row.put("failureReason", failure);
        row.put("fallbackReason", "primary_unavailable_or_empty");
        return row;
    }

    private static LinkedHashMap<String, Object> wireRow(String retrieval, String search, String attempt,
            String provider, int httpStatus, int returned, int afterFilter, String failureClass) {
        var row = new LinkedHashMap<String, Object>();
        row.put("retrievalExecutionId", retrieval);
        row.put("searchExecutionId", search);
        row.put("providerAttemptId", attempt);
        row.put("provider", provider);
        row.put("queryHash", "hash:abcdef012345");
        row.put("countScope", "single_response_items_array");
        row.put("clientAttemptBoundary", "webclient_subscription");
        row.put("clientAttemptObserved", true);
        row.put("providerReceiptObserved", true);
        row.put("httpStatus", httpStatus);
        row.put("returnedCount", returned);
        row.put("rawSize", returned);
        row.put("parsedCount", returned);
        row.put("afterFilterCount", afterFilter);
        row.put("failureClass", failureClass);
        row.put("outcome", "NONE".equals(failureClass) ? "OK" : failureClass);
        row.put("cooldownTrigger", "provider_receipt");
        row.put("cooldownScope", "search_execution");
        row.put("hydrationOutcome", "access_failed");
        return row;
    }

    private static LinkedHashMap<String, Object> foreignWireRow() {
        return wireRow(FOREIGN_RETRIEVAL, FOREIGN_SEARCH, FOREIGN_ATTEMPT,
                "naver", 200, 10, 10, "NONE");
    }

    private static LinkedHashMap<String, Object> cacheRow(String retrieval, String search, String provider) {
        var row = new LinkedHashMap<String, Object>();
        row.put("retrievalExecutionId", retrieval);
        row.put("searchExecutionId", search);
        row.put("providerAttemptId", "hash:444444444444");
        row.put("provider", provider);
        row.put("cacheHit", true);
        row.put("outcome", "CACHE_HIT");
        row.put("resultCount", 2);
        row.put("clientAttemptObserved", false);
        row.put("providerReceiptObserved", false);
        return row;
    }
}
