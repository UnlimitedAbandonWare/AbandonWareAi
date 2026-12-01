package com.example.lms.service.trace;

import com.example.lms.trace.attribution.TraceAblationAttributionResult;
import com.example.lms.trace.attribution.TraceAblationAttributionResult.Contributor;
import com.example.lms.trace.attribution.TraceAblationAttributionResult.QaStep;
import org.junit.jupiter.api.Test;

import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.*;

class TraceHtmlSelfAskExplanationFocusedTest {
    @Test
    void attributionShowsOnlyTheDisplayedShareOfTheWhole() {
        var candidates = java.util.stream.IntStream.rangeClosed(1, 7)
                .mapToObj(i -> new Contributor("fixture-" + i, "retrieval", "Evidence " + i,
                        0.12, 0.6, List.of(), List.of())).toList();
        String html = TraceHtmlAblationAttributionCalloutRenderer.render(
                new TraceAblationAttributionResult("taa-1.0", "STRIKE", 0.6, candidates, List.of(), Map.of()));

        assertTrue(html.contains("6개"));
        assertTrue(html.contains("72.0%"));
        assertFalse(html.contains("Evidence 7"));
    }

    @Test
    void missingAndFailedAttributionDoNotRenderZeroRisk() {
        for (String state : List.of("NO_TRACE", "ERROR")) {
            String html = TraceHtmlAblationAttributionCalloutRenderer.render(
                    new TraceAblationAttributionResult("taa-1.0", state, 0, List.of(), List.of(), Map.of()));
            assertTrue(html.contains(state));
            assertFalse(html.contains("risk="));

            String restored = TraceHtmlAblationAttributionCalloutRenderer.renderSummary(
                    Map.of("taa.version", "taa-1.0", "taa.outcome", state, "taa.outcome.risk", 0));
            assertTrue(restored.contains(state));
            assertFalse(restored.contains("risk="));
        }
    }

    @Test
    void programQuestionGetsFixedExplanationAndDynamicTraceTextStaysRedacted() throws Exception {
        var append = TraceHtmlAblationAttributionCalloutRenderer.class
                .getDeclaredMethod("appendQaStep", StringBuilder.class, QaStep.class);
        append.setAccessible(true);
        String fixture = "<iframe src=\"javascript:fixture()\"></iframe>";
        StringBuilder known = new StringBuilder();
        append.invoke(null, known, new QaStep("왜 queryTransformer가 차단되었나?", fixture, 0.7, List.of()));
        assertTrue(known.toString().contains("질의 변환 단계 차단 기록"));
        assertFalse(known.toString().contains("javascript:fixture"));
        StringBuilder unknown = new StringBuilder();
        append.invoke(null, unknown, new QaStep(fixture, fixture, 0.7, List.of()));
        assertFalse(unknown.toString().contains("javascript:fixture"));
    }
}
