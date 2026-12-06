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
}
