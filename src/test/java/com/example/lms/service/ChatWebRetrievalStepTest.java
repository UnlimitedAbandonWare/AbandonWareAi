package com.example.lms.service;

import com.example.lms.orchestration.OrchestrationHints;
import com.example.lms.search.TraceStore;
import dev.langchain4j.rag.content.Content;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;

import java.util.List;
import java.util.Map;
import java.util.concurrent.atomic.AtomicInteger;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertSame;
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

    private static ChatWebRetrievalStep.Request request(boolean lowBudget, List<Content> approved,
                                                        boolean lightMode, Map<String, Object> metadata) {
        var hints = OrchestrationHints.builder().allowWeb(true).build();
        return new ChatWebRetrievalStep.Request("query", List.of("query"), 9, 42L, metadata, hints,
                lowBudget, approved, false, lightMode);
    }
}
