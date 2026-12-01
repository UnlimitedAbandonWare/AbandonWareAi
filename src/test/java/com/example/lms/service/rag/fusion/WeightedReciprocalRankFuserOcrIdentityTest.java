package com.example.lms.service.rag.fusion;

import com.example.lms.search.TraceStore;
import dev.langchain4j.data.document.Metadata;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.rag.content.Content;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;

import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertSame;

class WeightedReciprocalRankFuserOcrIdentityTest {
    private final WeightedReciprocalRankFuser fuser = new WeightedReciprocalRankFuser(60, null, "");

    @AfterEach
    void clearTrace() { TraceStore.clear(); }

    @Test
    void differentOcrIdsRetainTheirEvidenceAndRankOrder() {
        Content first = ocr("page one evidence", "scan-1");
        Content second = ocr("page two evidence", "scan-2");

        assertEquals(List.of(first, second), fuser.fuse(List.of(List.of(first, second)), 10));
        assertEquals(List.of(first), fuser.fuse(List.of(List.of(first, second)), 1));
    }

    @Test
    void opaqueOcrIdsPreserveCaseAndDistinctProvenanceEvenForMatchingText() {
        Content first = ocr("identical OCR text", "SCAN-A");
        Content second = ocr("identical OCR text", "scan-a");

        assertEquals(List.of(first, second), fuser.fuse(List.of(List.of(first, second)), 10));
    }

    @Test
    void repeatedOcrIdGetsOneVotePerSourceAndKeepsFirstRepresentative() {
        Content higher = content("higher", Map.of("url", "https://docs.example/higher"));
        Content first = ocr("first excerpt", "scan-1");
        Content duplicate = ocr("other excerpt", "scan-1");

        assertEquals(List.of(higher, first), fuser.fuse(List.of(List.of(higher, first, duplicate)), 10));
        List<Content> result = fuser.fuse(List.of(List.of(first), List.of(duplicate)), 10);
        assertEquals(List.of(first), result);
        assertSame(first, result.get(0));
    }

    @Test
    void independentSourceVotesAccumulateForTheCorrectOcrDocument() {
        Content first = ocr("page one evidence", "scan-1");
        Content second = ocr("page two evidence", "scan-2");
        Content repeatedSecond = ocr("another excerpt from page two", "scan-2");

        assertEquals(List.of(second, first), fuser.fuse(
                List.of(List.of(first, second), List.of(repeatedSecond)), 10));
    }

    @Test
    void absentOrBlankOcrIdFallsBackToTextInsteadOfSharedCategory() {
        Content first = content("first OCR without id", Map.of("source", "ocr"));
        Content second = ocr("second OCR without id", " ");
        Content duplicate = content("first OCR without id", Map.of("source", "ocr"));

        assertEquals(List.of(first, second), fuser.fuse(List.of(List.of(first, second, duplicate)), 10));
    }

    @Test
    void urlIdentityRetainsPrecedenceAcrossOcrAndWebCopies() {
        Content first = content("OCR URL copy", Map.of("source", "ocr", "ocr_id", "scan-1",
                "url", "https://Docs.Example/a?utm_source=test#part"));
        Content duplicate = content("web URL copy", Map.of("source", "web",
                "url", "https://docs.example/a"));

        assertEquals(List.of(first), fuser.fuse(List.of(List.of(first), List.of(duplicate)), 10));
    }

    @Test
    void mixedVectorAndOcrLanePreservesDistinctEvidence() {
        Content first = ocr("first OCR evidence", "scan-1");
        Content second = ocr("second OCR evidence", "scan-2");
        Content vector = content("vector evidence", Map.of("source", "vector", "doc_id", "vector-1"));

        assertEquals(List.of(first, second, vector), fuser.fuse(List.of(List.of(first, second, vector)), 10));
    }

    private static Content ocr(String text, String id) {
        return content(text, Map.of("source", "ocr", "ocr_id", id));
    }

    private static Content content(String text, Map<String, Object> metadata) {
        return Content.from(TextSegment.from(text, Metadata.from(metadata)));
    }
}
