package com.example.lms.service.rag;

import com.example.lms.dto.RagEvidenceMetadata;
import com.example.lms.search.TraceStore;
import com.example.lms.service.guard.CitationGate;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;

import java.util.List;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

class RagEvidenceAttributionServiceTest {

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @Test
    void indentedCodeDoesNotSuppressTheRealAppendix() {
        var service = new RagEvidenceAttributionService(null, new CitationGate(false), null);
        var evidence = List.of(new RagEvidenceMetadata("W1", "WEB", "First",
                "https://example.org/first", null, null, null, 1, 0.9, "test"));
        for (String indent : List.of("    ", "\t", "  \t")) {
            String code = indent + "### Sources";
            String answer = "실제 인용 [W1]\n\n" + code;
            assertFalse(RagEvidenceAttributionService.hasFinalEvidenceAppendixHeading(answer));
            assertTrue(service.appendFinalEvidenceAppendix(answer, evidence).contains("https://example.org/first"));
            assertTrue(service.appendFinalEvidenceAppendix(code + "\n\n실제 인용 [W1]", evidence)
                    .startsWith(code + "\n\n실제 인용 [W1]\n\n---\n### Sources"));
        }
        assertTrue(RagEvidenceAttributionService.hasFinalEvidenceAppendixHeading("   ### Sources"));
    }

    @Test
    void generatedSourcesStayOutsideAnUnterminatedFenceAndAreIdempotent() {
        var service = new RagEvidenceAttributionService(null, new CitationGate(false), null);
        var evidence = List.of(new RagEvidenceMetadata("W1", "WEB", "First",
                "https://example.org/first", null, null, null, 1, 0.9, "test"));
        for (String fence : List.of("```", "~~~~", "````")) {
            String answer = "본문 [W1]\n\n" + fence + "java\nint a = 1;";
            String result = service.appendFinalEvidenceAppendix(answer, evidence);
            assertTrue(result.startsWith(answer + "\n" + fence + "\n\n---\n### Sources\n"));
            assertTrue(RagEvidenceAttributionService.hasFinalEvidenceAppendixHeading(result));
            assertEquals(result, service.appendFinalEvidenceAppendix(result, evidence));
            String closed = answer + "\n" + fence;
            assertTrue(service.appendFinalEvidenceAppendix(closed, evidence)
                    .startsWith(closed + "\n\n---\n### Sources\n"));
        }
    }

    @Test
    void appendFinalEvidenceAppendixOmitsAppendixWhenBodyHasZeroCitations() {
        var service = new RagEvidenceAttributionService(null, new CitationGate(false), null);
        var promoted = List.of(
                new RagEvidenceMetadata("W1", "WEB", "First", "https://example.org/first", null, null, null, 1, 0.9, "test"),
                new RagEvidenceMetadata("W2", "WEB", "Second", "https://example.org/second", null, null, null, 2, 0.8, "test")
        );

        String withoutMarkers = service.appendFinalEvidenceAppendix(
                "일반적인 설명이며 본문에 인용 마커가 없습니다.", promoted);
        assertFalse(withoutMarkers.contains("### Sources"));
        assertFalse(withoutMarkers.contains("https://example.org/first"));
        assertEquals(0, TraceStore.get("rag.evidence.appendix.count"));

        String withSingleMarker = service.appendFinalEvidenceAppendix(
                "확인된 내용입니다 [W1].", promoted);
        assertTrue(withSingleMarker.contains("### Sources"));
        assertTrue(withSingleMarker.contains("- [W1] First - https://example.org/first"));
        assertFalse(withSingleMarker.contains("https://example.org/second"));
    }

    @Test
    void keepsSeparateCitedLineRangesWhenOnePageSuppliesBothPassages() {
        var service = new RagEvidenceAttributionService(null, new CitationGate(false), null);
        String url = "https://example.org/report";
        var evidence = List.of(
                new RagEvidenceMetadata("W1", "WEB", "Opening", url, null, 10, 12, 1, null, null),
                new RagEvidenceMetadata("W2", "WEB", "Result", url, null, 80, 84, 2, null, null),
                new RagEvidenceMetadata("W3", "WEB", "Duplicate", url, null, 80, 84, 3, null, null));

        String answer = service.appendFinalEvidenceAppendix("Opening [W1]. Result [W2]. Duplicate [W3].", evidence);

        assertTrue(answer.contains("- [W1] Opening - " + url + " (line 10-12)"));
        assertTrue(answer.contains("- [W2] Result - " + url + " (line 80-84)"));
        assertFalse(answer.contains("- [W3]"));
        assertEquals(2, TraceStore.get("rag.evidence.appendix.count"));
    }
}
