package com.example.lms.api;

import com.example.lms.dto.RagEvidenceMetadata;
import com.example.lms.dto.RagEvidenceMetadata.AttachmentProvenance;
import com.example.lms.search.TraceStore;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertEquals;

class ChatGraphDeliveryJoinTest {
    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @Test
    void unknownPromotionDoesNotCountAndVerifiedSiblingSurvives() {
        var first = web("W1", "first");
        var second = web("W2", "second");
        assertDelivery(List.of(), List.of(first), 0, "LINEAGE_MISMATCH");
        assertDelivery(List.of(Map.of("marker", "W1"), second.toTraceMap()),
                List.of(first, second), 1, "LINEAGE_MISMATCH");
    }

    @Test
    void attachmentRequiresThePromotedRevisionAndLocator() {
        var original = attachment(1, "paragraph 1");
        assertDelivery(List.of(original.toTraceMap()), List.of(original), 1, "VERIFIED_LINEAGE");
        assertDelivery(List.of(original), List.of(attachment(2, "paragraph 1")), 0, "LINEAGE_MISMATCH");
        assertDelivery(List.of(original.toTraceMap()), List.of(attachment(1, "paragraph 2")), 0, "LINEAGE_MISMATCH");
    }

    private static void assertDelivery(List<?> promoted, List<RagEvidenceMetadata> visible,
            long expectedCount, String expectedVerdict) {
        var facts = Map.<String, Object>of("rag.lineage.graphRetrievedCount", visible.size(),
                "rag.lineage.retrievedCount", visible.size(), "rag.lineage.promptEvidenceCount", visible.size(),
                "rag.evidence.public", promoted);
        var observed = ChatApiController.capturePublicAnswerTrace(facts, visible, false, "fixture", true, 10, null);
        assertEquals(expectedCount, observed.facts().get("rag.lineage.graphDeliveredCount"));
        assertEquals(expectedVerdict, observed.facts().get("rag.lineage.verdict"));
    }

    private static RagEvidenceMetadata web(String marker, String path) {
        return new RagEvidenceMetadata(marker, "GRAPH", "Fixture graph", "https://example.invalid/" + path,
                null, null, null, 1, 0.9, "graph");
    }

    private static RagEvidenceMetadata attachment(long revision, String locator) {
        var origin = new AttachmentProvenance("attachment:00000000-0000-0000-0000-000000000001",
                revision, "fixture.md", "fixture", locator);
        return new RagEvidenceMetadata("V1", "KG", "Fixture graph", null, null, null, null, 1, 0.9, "graph", origin);
    }
}
