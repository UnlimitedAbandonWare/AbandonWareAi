package com.example.lms.service;

import com.example.lms.agent.roster.ProductAgent.Citation;
import com.example.lms.agent.search.GeminiFlashSearchAugmenter;
import com.example.lms.agent.search.GrokCliSunsetPolicy;
import com.example.lms.dto.AnswerExecutionTrace;
import com.example.lms.search.TraceStore;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.mock.env.MockEnvironment;

import java.time.Instant;
import java.util.List;

import static org.junit.jupiter.api.Assertions.*;

class GeminiFlashSearchPipelineTraceTest {

    @AfterEach
    void cleanup() {
        TraceStore.clear();
    }

    @Test
    void capturesRedactedBoundedSearchAugmentationAndRescueTrace() {
        TraceStore.clear();
        var augmenter = new GeminiFlashSearchAugmenter(new MockEnvironment());
        var cross = augmenter.deduplicateAndCrossCheck(
                List.of(new Citation("Source A", "https://example.org/doc?utm_source=a", "gemini")),
                List.of(new Citation("Source A", "https://www.example.org/doc", "brave"),
                        new Citation("Source B", "https://docs.example.com/spec", "brave")),
                List.of("https://example.org/doc ok", "https://docs.example.com/spec ok"),
                "2026년 최신 사양");
        var sunset = GrokCliSunsetPolicy.evaluate(new MockEnvironment(), Instant.parse("2026-12-12T15:00:00Z"));
        var augTrace = new GeminiFlashSearchAugmenter.AugmentationTrace(
                "gemini-3.8-flash", "gemini-2.5-flash-lite", "gemini",
                "rate_limited", sunset.reasonCode(), true,
                cross.dedupedCount(), cross.crossCheckedCount(),
                cross.conflictDetected(), cross.freshnessChecked(), true);
        GeminiFlashSearchAugmenter.emitToTraceStore(augTrace);
        TraceStore.put("search.rescue.requestedModel", "gemini-3.8-flash");
        TraceStore.put("search.rescue.actualModel", "gemini-2.5-flash");
        TraceStore.put("search.rescue.provider", "gemini_flash");
        TraceStore.put("search.rescue.fallbackReason", "READY_FOR_DISPLAY");
        TraceStore.put("search.rescue.grokSunsetState", sunset.reasonCode());
        TraceStore.put("observedModel", "gemini-2.5-flash-lite");

        var captured = AnswerExecutionTrace.capture(TraceStore.context(), "gemini-3.8-flash", true, 420L);
        String json = captured.encode();
        assertNotNull(json);
        assertTrue(json.getBytes(java.nio.charset.StandardCharsets.UTF_8).length <= 8_192);
        assertEquals("gemini-3.8-flash", captured.facts().get("requestedModel"));
        assertEquals("gemini-2.5-flash-lite", captured.facts().get("observedModel"));
        assertEquals("gemini-2.5-flash-lite", captured.facts().get("search.augment.actualModel"));
        assertEquals("rate_limited", captured.facts().get("search.augment.fallbackReason"));
        assertEquals(GrokCliSunsetPolicy.REASON_AUTO_DISABLED, captured.facts().get("search.augment.transitionState"));
        assertEquals(GrokCliSunsetPolicy.REASON_AUTO_DISABLED, captured.facts().get("search.rescue.grokSunsetState"));
        assertEquals(true, captured.facts().get("search.augment.queryExpanded"));
        assertEquals(true, captured.facts().get("search.augment.reexplored"));
        assertFalse(json.contains("2026년 최신 사양"));
    }
}
