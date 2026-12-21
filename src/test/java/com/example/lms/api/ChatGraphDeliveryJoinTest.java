package com.example.lms.api;

import com.example.lms.dto.RagEvidenceMetadata;
import com.example.lms.dto.RagEvidenceMetadata.AttachmentProvenance;
import com.example.lms.search.TraceStore;
import com.example.lms.orchestration.control.RagControlPresentationBoundary.Projection;
import com.example.lms.service.ChatResult;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertEquals;

class ChatGraphDeliveryJoinTest {
    @Test
    void limitedReleaseTracksTheLastVisibleBodyWithoutDeletingOrdinaryReferences() {
        var first = ChatApiControllerEvidenceIntegrityTest.source("W1", "first");
        var second = ChatApiControllerEvidenceIntegrityTest.source("W2", "second");
        var rows = List.of(first, second);
        String firstSentence = "The first report is available [W1].";
        var result = ChatResult.of(firstSentence + " The other report follows [W2].", "fixture",
                true, java.util.Set.of(), rows);
        assertEquals(rows, ChatApiController.freezePublicAnswer(result, firstSentence,
                false, Projection.passThrough(firstSentence)).evidence());
        TraceStore.put("finalAnswer.releaseReason", "grounded_web_unverified_release");
        assertEquals(List.of(first), ChatApiController.freezePublicAnswer(result, firstSentence,
                false, Projection.passThrough(firstSentence)).evidence());
        var withdrawn = ChatApiController.freezePublicAnswer(result, "Shortened.",
                false, Projection.passThrough("Shortened."));
        assertEquals(List.of(), withdrawn.evidence());
        assertEquals(true, withdrawn.evidenceWithdrawn());
    }

    @Test
    void finalWebRowCannotSubstituteForAnObservedZeroPromotionOrRenderedCount() {
        var row = new RagEvidenceMetadata("W1", "WEB", "Report", "https://example.invalid/report",
                null, 10, 12, 1, 0.9, "fixture");
        var facts = new java.util.LinkedHashMap<String, Object>();
        facts.put("rag.lineage.retrievedCount", 1);
        facts.put("rag.lineage.promptEvidenceCount", 1);
        facts.put("rag.evidence.public", List.of(row.toTraceMap()));
        facts.put("rag.evidence.promotion.promotedCount", 1);
        facts.put("prompt.citableEvidenceCount", 1);
        facts.put("prompt.citableEvidenceRenderedCount", 1);
        assertWebVerdict(facts, row, "VERIFIED_LINEAGE", "NONE");
        facts.put("prompt.citableEvidenceRenderedCount", 0);
        assertWebVerdict(facts, row, "PROMOTION_EVIDENCE_GAP", "PROMOTION");
        facts.put("rag.evidence.promotion.promotedCount", 0);
        facts.put("rag.evidence.public", List.of());
        assertWebVerdict(facts, row, "PROMOTION_EVIDENCE_GAP", "PROMOTION");
        facts.put("prompt.citableEvidenceRenderedCount", 1);
        assertWebVerdict(facts, row, "PROMOTION_EVIDENCE_GAP", "PROMOTION");
        var withheld = ChatApiController.captureTerminalPublicAnswerTrace(facts,
                List.of(), true, "fixture", true, 10, null);
        assertEquals("WITHHELD_BY_POLICY", withheld.facts().get("rag.lineage.verdict"));
    }

    @Test
    void publicWebLineageRequiresThePromotedUrlEvenForAMatchingMarker() {
        var row = new RagEvidenceMetadata("W1", "WEB", "Report", "https://example.invalid/report",
                null, 10, 12, 1, 0.9, "fixture");
        var facts = new java.util.LinkedHashMap<String, Object>();
        facts.put("rag.lineage.retrievedCount", 1);
        facts.put("rag.lineage.promptEvidenceCount", 1);
        facts.put("rag.evidence.promotion.promotedCount", 1);
        for (var promoted : List.of(List.of(), List.of(Map.of("marker", "W1")),
                List.of(web("W1", "other").toTraceMap()))) {
            facts.put("rag.evidence.public", promoted);
            assertWebVerdict(facts, row, "LINEAGE_MISMATCH", "VERIFICATION_RELEASE");
        }
    }

    private static void assertWebVerdict(Map<String, Object> facts, RagEvidenceMetadata row,
            String verdict, String stage) {
        var trace = ChatApiController.captureTerminalPublicAnswerTrace(facts,
                List.of(row), false, "fixture", true, 10, null);
        assertEquals(verdict, trace.facts().get("rag.lineage.verdict"));
        assertEquals(stage, trace.facts().get("rag.lineage.firstBrokenStage"));
        assertEquals(1L, trace.facts().get("rag.lineage.finalPublicCount"));
    }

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

    @Test
    void samePageDeliveryRequiresThePromotedLineRange() {
        String url = "https://example.invalid/report";
        var first = new RagEvidenceMetadata("W1", "GRAPH", "Opening", url, null, 10, 12, 1, 0.9, "graph");
        var second = new RagEvidenceMetadata("W2", "GRAPH", "Result", url, null, 80, 84, 2, 0.9, "graph");
        var wrong = new RagEvidenceMetadata("W2", "GRAPH", "Opening", url, null, 10, 12, 2, 0.9, "graph");

        assertDelivery(List.of(first.toTraceMap(), second.toTraceMap()),
                List.of(first, second), 2, "VERIFIED_LINEAGE");
        assertDelivery(List.of(first, second), List.of(first, wrong), 1, "LINEAGE_MISMATCH");
        assertDelivery(List.of(second.toTraceMap()), List.of(wrong), 0, "LINEAGE_MISMATCH");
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
