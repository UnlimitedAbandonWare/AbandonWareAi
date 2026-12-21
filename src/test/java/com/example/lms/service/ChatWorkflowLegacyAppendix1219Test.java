package com.example.lms.service;

import com.example.lms.search.TraceStore;
import dev.langchain4j.data.document.Metadata;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.rag.content.Content;
import java.util.List;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

class ChatWorkflowLegacyAppendix1219Test {
    private static final String A = "https://example.org/guide";
    private static final String B = "https://example.org/telemetry";
    private static Content doc(String url) {
        return Content.from(TextSegment.from("Sensor manual", Metadata.from("url", url)));
    }

    private static String appendix(String text, Content... sources) {
        return ReflectionTestUtils.invokeMethod(mock(ChatWorkflow.class, CALLS_REAL_METHODS),
                "appendFinalEvidenceOnce", text, List.of(sources), List.of(),
                "Explain the sensor.", null, List.of());
    }

    @AfterEach void clear() { TraceStore.clear(); }

    @Test void unmatchedCitationCannotPromoteFirstWebSource() {
        String body = "센서 설명 [W2]";
        assertEquals(body, appendix(body, doc(A)));
    }

    @Test void protectedMarkersDoNotSelectFallbackAppendixRows() {
        for (String sample : List.of("\n```java\n// [W2]\n```", " `[W2]`", " $x=[W2]$")) {
            String body = "Sensor manual [W1]." + sample;
            String output = appendix(body, doc(A), doc(B));
            assertTrue(output.startsWith(body));
            assertTrue(output.contains(A));
            assertFalse(output.contains(B));
        }
    }

    @Test void protectedMarkersAloneDoNotTriggerTopSourceDefaults() {
        String body = "Marker example\n```java\n// [W2]\n```";
        assertEquals(body, appendix(body, doc(A), doc(B)));
    }

    @Test void linkToWrongSourceCannotPromoteWebCitation() {
        String body = "Sensor [W2](" + A + ").";
        assertEquals(body, appendix(body, doc(A), doc(B)));
    }

    @Test void realCitationsAndExistingMarkerFreeDefaultsRemainAvailable() {
        for (String text : List.of("Sensor manual [W1]. Telemetry [W2].", "Sensor manual and telemetry.")) {
            String output = appendix(text, doc(A), doc(B));
            assertTrue(output.startsWith(text));
            assertTrue(output.contains(A));
            assertTrue(output.contains(B));
            assertEquals(output, appendix(output, doc(A), doc(B)));
        }
    }
}
