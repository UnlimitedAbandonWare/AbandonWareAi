package com.example.lms.service.rag;

import ai.abandonware.nova.orch.adapters.NovaAnalyzeWebSearchRetriever;
import com.example.lms.search.TraceStore;
import com.example.lms.search.policy.SearchPolicyEngine;
import com.example.lms.search.provider.WebSearchProvider;
import com.example.lms.service.rag.pre.QueryContextPreprocessor;
import com.example.lms.service.routing.plan.RoutingPlanService;
import com.example.lms.trace.SafeRedactor;
import dev.langchain4j.rag.query.Query;
import org.apache.lucene.analysis.standard.StandardAnalyzer;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;

import java.util.List;
import java.util.Map;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.TimeUnit;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyMap;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.doAnswer;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

class AnalyzeSearchTimeoutTraceFocusedTest {
    private static final String QUERY = "synthetic phase timing example";

    @BeforeEach
    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @ParameterizedTest
    @CsvSource({
            "routing_plan, timeout_hard, 1796, 0, true",
            "planner_search, cancelled_early, 37, 1, false",
            "original_fallback, cancel_suppressed, 218, 0, false"
    })
    void recordsPhaseElapsedTimeAndCause(
            String phase, String cause, long elapsedMs, int succeeded, boolean timedOut) {
        AnalyzeSearchTimeoutTrace.recordCancelSuppressed(
                "NovaAnalyze", phase, cause, 1800L, elapsedMs, 1, succeeded, QUERY);

        Map<?, ?> event = onlyAwaitEvent();
        assertEquals(phase, event.get("step"));
        assertEquals(cause, event.get("cause"));
        assertEquals(cause, TraceStore.get("web.await.cancelSuppressed.reason"));
        assertEquals(1800L, event.get("timeoutMs"));
        assertEquals(elapsedMs, event.get("waitedMs"));
        assertEquals(elapsedMs, TraceStore.getLong("web.await.analyze.waitedMs"));
        assertEquals(timedOut ? "hard" : "cancel", event.get("stage"));
        assertEquals(timedOut, event.get("timeout"));
        assertEquals(timedOut, event.get("hardTimeout"));
        assertEquals(1, event.get("cancelAttempted"));
        assertEquals(succeeded, event.get("cancelSucceeded"));
        assertEquals(SafeRedactor.hash12(QUERY), event.get("queryHash12"));
        assertFalse(event.containsValue(QUERY));
    }

    @Test
    void clampsDurationsAndSanitizesLabels() {
        AnalyzeSearchTimeoutTrace.recordCancelSuppressed(
                "NovaAnalyze", "invalid step!", null, -2L, -1L, 1, 0, QUERY);

        Map<?, ?> event = onlyAwaitEvent();
        assertTrue(String.valueOf(event.get("step")).startsWith("hash:"));
        assertEquals("cancel_suppressed", event.get("cause"));
        assertEquals(0L, event.get("timeoutMs"));
        assertEquals(0L, event.get("waitedMs"));
        assertEquals(false, event.get("hardTimeout"));
    }

    @Test
    void legacyOverloadRetainsHardTimeoutWithoutInventingElapsedTime() {
        AnalyzeSearchTimeoutTrace.recordCancelSuppressed("NovaAnalyze", 1800L, 1, 1, QUERY);

        Map<?, ?> event = onlyAwaitEvent();
        assertEquals("planner_search", event.get("step"));
        assertEquals("timeout_hard", event.get("cause"));
        assertEquals(true, event.get("hardTimeout"));
        assertEquals(1800L, event.get("timeoutMs"));
        assertEquals(0L, event.get("waitedMs"));
    }

    @ParameterizedTest
    @CsvSource({"false, timeout_hard", "true, cancelled_early"})
    void routingPlanRecordsActualElapsedTime(boolean interrupt, String expectedCause) {
        var executor = mock(ExecutorService.class);
        // Leave the submitted plan queued. Interrupt only the caller for the early-cancel case.
        if (interrupt) {
            doAnswer(call -> {
                Thread.currentThread().interrupt();
                return null;
            }).when(executor).execute(any(Runnable.class));
        }
        var preprocessor = mock(QueryContextPreprocessor.class);
        when(preprocessor.enrich(eq(QUERY), anyMap())).thenReturn(QUERY);
        var planner = mock(RoutingPlanService.class);
        try (var analyzer = new StandardAnalyzer()) {
            var retriever = new NovaAnalyzeWebSearchRetriever(analyzer, mock(WebSearchProvider.class),
                    preprocessor, planner, mock(SearchPolicyEngine.class), executor, null);
            int timeoutMs = 750;
            retriever.setTimeoutMs(timeoutMs);
            long start = System.nanoTime();
            try {
                assertTrue(retriever.retrieve(Query.from(QUERY)).isEmpty());
                assertEquals(interrupt, Thread.currentThread().isInterrupted());
            } finally {
                Thread.interrupted();
            }
            long elapsedMs = TimeUnit.NANOSECONDS.toMillis(System.nanoTime() - start);

            verify(executor).execute(any(Runnable.class));
            Map<?, ?> event = onlyAwaitEvent();
            assertEquals("routing_plan", event.get("step"));
            assertEquals(expectedCause, event.get("cause"));
            assertEquals(!interrupt, event.get("hardTimeout"));
            long waitedMs = TraceStore.getLong("web.await.analyze.waitedMs");
            assertTrue(waitedMs >= 0L && waitedMs <= elapsedMs);
            if (interrupt) {
                assertTrue(waitedMs < timeoutMs);
            } else {
                assertTrue(elapsedMs >= timeoutMs);
            }
        }
    }

    private static Map<?, ?> onlyAwaitEvent() {
        Object events = TraceStore.get("web.await.events");
        assertTrue(events instanceof List<?>);
        List<?> rows = (List<?>) events;
        assertEquals(1, rows.size());
        return (Map<?, ?>) rows.get(0);
    }
}
