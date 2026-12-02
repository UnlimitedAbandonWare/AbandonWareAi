package com.example.lms.service;

import com.example.lms.search.TraceStore;
import com.example.lms.trace.StageBoundaryBreadcrumbs;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

class FinalSearchBreadcrumbTest {
    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @Test
    void finalSearchUsesDeliveredWebResultsWithoutHidingLegFailure() {
        TraceStore.put("webSearch.returnedCount", 0);
        TraceStore.put("webSearch.failureClass", "timeout_or_budget");
        assertEquals("timeout", searchBreadcrumb("pre_llm").failureClass());

        TraceStore.put("prompt.webCount", 3);
        assertTrue(StageBoundaryBreadcrumbs.recordFromCurrentTrace("final").stream()
                .noneMatch(row -> row.stage().equals("search")));
        assertNull(TraceStore.get("mla.breadcrumb.step.search"));
        assertNull(TraceStore.get("stageBoundary.lastFailureClass"));
        assertEquals("timeout_or_budget", TraceStore.get("webSearch.failureClass"));
        assertTrue(TraceStore.getAll().containsKey("ml.breadcrumbs.v1"));
    }

    @Test
    void finalSearchKeepsActualTimeoutWhenNoWebResultReachedPrompt() {
        TraceStore.put("webSearch.returnedCount", 0);
        TraceStore.put("webSearch.failureClass", "timeout_or_budget");
        TraceStore.put("prompt.webCount", 0);

        assertEquals("timeout", searchBreadcrumb("final").failureClass());
    }

    @Test
    void finalSearchKeepsAnObservedZeroResult() {
        TraceStore.put("webSearch.returnedCount", 0);
        TraceStore.put("prompt.webCount", 0);

        assertEquals("zero-result", searchBreadcrumb("final").failureClass());
    }

    private static StageBoundaryBreadcrumbs.BoundaryBreadcrumb searchBreadcrumb(String phase) {
        return StageBoundaryBreadcrumbs.recordFromCurrentTrace(phase).stream()
                .filter(row -> row.stage().equals("search"))
                .findFirst().orElseThrow();
    }
}
