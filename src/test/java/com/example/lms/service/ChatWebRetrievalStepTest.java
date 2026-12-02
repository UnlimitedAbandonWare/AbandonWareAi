package com.example.lms.service;

import com.example.lms.gptsearch.decision.DynamicRagRoutePolicy.DynamicRagRoute;
import com.example.lms.orchestration.OrchestrationHints;
import com.example.lms.search.TraceStore;
import com.example.lms.trace.SafeRedactor;
import com.example.lms.util.HashUtil;
import dev.langchain4j.rag.content.Content;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;

import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.atomic.AtomicInteger;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertSame;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.junit.jupiter.api.Assertions.fail;

class ChatWebRetrievalStepTest {
    private static final List<Content> FOUND = List.of(Content.from("synthetic evidence"));

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @Test
    void lowBudgetSkipsAllSearchWork() {
        var request = request(true, null, false, Map.of());
        var result = ChatWebRetrievalStep.run(request, (q, k, s, m) -> fail("hybrid"),
                query -> fail("analyze"), query -> fail("web"), () -> fail("optional fallback"));
        assertEquals(List.of(), result);
        assertEquals("request_budget_low", TraceStore.get("retrieval.preLlm.heavyRetrieval.skipReason"));
    }

    @Test
    void approvedEmptyResultOwnsWebAndSuppressesFallback() {
        List<Content> approved = List.of();
        var result = ChatWebRetrievalStep.run(request(false, approved, false, Map.of()),
                (q, k, s, m) -> fail("hybrid"), query -> fail("analyze"),
                query -> fail("web"), () -> fail("optional fallback"));
        assertSame(approved, result);
    }

    @Test
    void lightPrefetchRetainsMetadataAndBypassesHybrid() {
        var result = ChatWebRetrievalStep.run(request(false, null, true,
                        Map.of("prefetch.web.snippets", List.of("Evidence https://example.com/source"))),
                (q, k, s, m) -> fail("hybrid"), query -> fail("analyze"),
                query -> fail("web"), () -> fail("optional fallback"));
        assertEquals(1, result.size());
        assertEquals("https://example.com/source", result.get(0).textSegment().metadata().getString("url"));
        assertEquals(true, TraceStore.get("search.mode.lightPrefetch.hybridBypass"));
    }

    @Test
    void matchingStructuredPrefetchReusesUrlTitleAndLaneMetadata() {
        String query = "sensor battery capacity";
        Map<String, Object> segment = Map.of(
                "text", "Sensor battery capacity is 1200 mAh.",
                "metadata", Map.of(
                        "url", "https://example.org/spec",
                        "title", "Sensor specification",
                        "retrieval_lane", "controller_prefetch"));
        var metadata = validPrefetchMetadata(query, List.of(Map.of("textSegment", segment)));
        var result = ChatWebRetrievalStep.run(request(query, false, null, false, metadata),
                (q, k, s, m) -> fail("hybrid"), queryObj -> fail("analyze"),
                queryObj -> fail("web"), () -> false);
        assertEquals(1, result.size());
        var stored = result.get(0).textSegment().metadata().toMap();
        assertEquals("https://example.org/spec", stored.get("url"));
        assertEquals("Sensor specification", stored.get("title"));
        assertEquals("controller_prefetch", stored.get("retrieval_lane"));
    }

    @Test
    void strictStructuredPrefetchKeepsBodyLocatorAndMetadata() {
        String query = "sensor battery capacity";
        Map<String, Object> structured = Map.of(
                "snippet", "Battery evidence see https://example.net/manual for details.",
                "title", "Battery manual",
                "retrieval_lane", "controller_prefetch");
        var metadata = validPrefetchMetadata(query, List.of(structured));
        metadata.put("webProviders", metadata.get("prefetch.web.providerScope"));
        metadata.put("webFilterScope", metadata.get("prefetch.web.filterScope"));
        var result = ChatWebRetrievalStep.run(request(query, false, null, false, metadata),
                (q, k, s, m) -> fail("hybrid"), queryObj -> fail("analyze"),
                queryObj -> fail("web"), () -> false);
        assertEquals(1, result.size());
        var stored = result.get(0).textSegment().metadata().toMap();
        assertEquals("https://example.net/manual", stored.get("url"));
        assertEquals("Battery manual", stored.get("title"));
        assertEquals("controller_prefetch", stored.get("retrieval_lane"));
    }

    @Test
    void logicallyEquivalentButInexactQueryDoesNotReusePrefetch() {
        String prepared = "Sensor   battery capacity";
        var metadata = validPrefetchMetadata(prepared,
                List.of("Sensor battery evidence\nURL: https://example.org/spec"));
        metadata.put("webProviders", metadata.get("prefetch.web.providerScope"));
        metadata.put("webFilterScope", metadata.get("prefetch.web.filterScope"));
        var hints = OrchestrationHints.builder().allowWeb(true).build();
        var request = new ChatWebRetrievalStep.Request("sensor battery capacity",
                List.of("sensor battery capacity"), 9, 42L, metadata, hints,
                false, null, false, false);
        var result = ChatWebRetrievalStep.run(request,
                (q, k, s, m) -> List.of(), queryObj -> fail("analyze"),
                queryObj -> fail("web"), () -> false);
        assertTrue(result.isEmpty());
    }

    @Test
    void providerFilterAndFreshnessScopeMismatchRejectsPrefetchReuse() {
        for (String scope : List.of("provider", "filter", "freshness")) {
            String query = "sensor battery capacity";
            var metadata = validPrefetchMetadata(query,
                    List.of("Sensor battery evidence\nURL: https://example.org/spec"));
            switch (scope) {
                case "provider" -> metadata.put("webProviders", List.of("BRAVE"));
                case "filter" -> metadata.put("webFilterScope", "changing");
                case "freshness" -> metadata.put("webFreshness", "day");
                default -> throw new IllegalArgumentException(scope);
            }
            var result = ChatWebRetrievalStep.run(request(false, null, false, metadata),
                    (q, k, s, m) -> List.of(), queryObj -> fail("analyze"),
                    queryObj -> fail("web"), () -> false);
            assertTrue(result.isEmpty(), scope + " scope mismatch must not reuse prefetch");
            TraceStore.clear();
        }
    }

    @Test
    void allowWebFalseRejectsPrefetchReuse() {
        String query = "query";
        var metadata = validPrefetchMetadata(query,
                List.of("Reusable evidence\nURL: https://example.org/spec"));
        metadata.put("webProviders", metadata.get("prefetch.web.providerScope"));
        metadata.put("webFilterScope", metadata.get("prefetch.web.filterScope"));
        var hints = OrchestrationHints.builder().allowWeb(false).build();
        var request = new ChatWebRetrievalStep.Request(query, List.of(query), 9, 42L, metadata, hints,
                false, null, true, false);
        var result = ChatWebRetrievalStep.run(request,
                (q, k, s, m) -> fail("hybrid"), queryObj -> fail("analyze"),
                queryObj -> fail("web"), () -> false);
        assertTrue(result.isEmpty());
        assertEquals("allowWeb=false", TraceStore.get("retrieval.web.skipped.reason"));
    }

    @Test
    void emptyHybridUsesWebFallbackOnceIfAnswerReserveAllowsIt() {
        var calls = new AtomicInteger();
        var result = ChatWebRetrievalStep.run(request(false, null, false, Map.of()),
                (q, k, s, m) -> {
                    assertEquals(List.of("query"), q);
                    assertEquals(9, k);
                    assertEquals(42L, s);
                    return List.of();
                }, query -> fail("analyze"), query -> {
                    calls.incrementAndGet();
                    assertEquals("query", query.text());
                    return FOUND;
                }, () -> true);
        assertSame(FOUND, result);
        assertEquals(1, calls.get());
    }

    @Test
    void emptyWebOnlyLookupDoesNotRepeatTheSameSearch() {
        var calls = new AtomicInteger();
        var hints = OrchestrationHints.builder().allowWeb(true).build();
        var request = new ChatWebRetrievalStep.Request("query", List.of("query"), 9, 42L, Map.of(), hints,
                false, null, true, false);
        var result = ChatWebRetrievalStep.run(request, (q, k, s, m) -> fail("hybrid"),
                query -> fail("analyze"), query -> {
                    calls.incrementAndGet();
                    assertEquals("query", query.text());
                    return List.of();
                }, () -> true);
        assertEquals(List.of(), result);
        assertEquals(1, calls.get());
    }

    private static Map<String, Object> validPrefetchMetadata(String query, List<?> snippets) {
        Map<String, Object> metadata = new HashMap<>();
        metadata.put("rag.dynamic.route", DynamicRagRoute.LITE_RAG);
        metadata.put("prefetch.web.query", query);
        metadata.put("prefetch.web.queryHash", SafeRedactor.hashValue(query));
        metadata.put("web.chatWorkflowPreparedQueryHash", HashUtil.sha256(query.trim()));
        metadata.put("prefetch.web.snippets", snippets);
        metadata.put("prefetch.web.providerScope", "naver,brave");
        metadata.put("webProviders", List.of("BRAVE", "NAVER"));
        metadata.put("prefetch.web.filterScope", List.of("official", "kr"));
        metadata.put("webFilterScope", "kr,official");
        metadata.put("prefetch.web.freshness", "week");
        metadata.put("webFreshness", "week");
        return metadata;
    }

    private static ChatWebRetrievalStep.Request request(boolean lowBudget, List<Content> approved,
                                                        boolean lightMode, Map<String, Object> metadata) {
        return request("query", lowBudget, approved, lightMode, metadata);
    }

    private static ChatWebRetrievalStep.Request request(String query, boolean lowBudget, List<Content> approved,
                                                        boolean lightMode, Map<String, Object> metadata) {
        var hints = OrchestrationHints.builder().allowWeb(true).build();
        return new ChatWebRetrievalStep.Request(query, List.of(query), 9, 42L, metadata, hints,
                lowBudget, approved, false, lightMode);
    }
}
