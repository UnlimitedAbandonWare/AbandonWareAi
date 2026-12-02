package com.example.lms.api;

import com.example.lms.dto.RagEvidenceMetadata;
import com.example.lms.orchestration.control.RagControlPresentationBoundary.Projection;
import com.example.lms.search.TraceStore;
import com.example.lms.service.ChatResult;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;

import java.util.List;
import java.util.Map;
import java.util.stream.IntStream;

import static org.junit.jupiter.api.Assertions.*;

class ChatApiControllerEvidenceIntegrityTest {
    private static final String BODY = "The observing window opens on Tuesday [W1].";

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @Test
    void footerPreservesSnapshotWhileHoldOrReplacementWithdrawsIt() {
        var result = result(List.of(source("W1", "schedule")));
        var footer = new Projection(BODY + "\n\nSafe footer", BODY, false, null);
        assertSame(result.evidenceMetadata(), ChatApiController.freezePublicAnswer(result, BODY, false, footer).evidence());
        for (var presentation : List.of(Projection.failClosed(null), Projection.passThrough("Unavailable"))) {
            assertEquals(List.of(), ChatApiController.freezePublicAnswer(result, BODY, false, presentation).evidence());
        }
        assertEquals(List.of(), ChatApiController.freezePublicAnswer(result, BODY, true, footer).evidence());
    }

    @Test
    void oversizeSnapshotWithdrawsEntirePairBeforeTransport() {
        var result = result(IntStream.rangeClosed(1, 17).mapToObj(i -> source("W" + i, "doc" + i)).toList());
        var snapshot = ChatApiController.freezePublicAnswer(result, BODY, false, Projection.passThrough(BODY));
        assertTrue(snapshot.presentation().held());
        assertFalse(snapshot.presentation().visibleAnswer().contains("[W1]"));
        assertEquals(List.of(), snapshot.evidence());
        assertNotNull(ChatTraceMetaMessageRestorer.encodePublicEvidence(snapshot.evidence()));
    }

    @Test
    void executionFactsUseTerminalCountAndThreeAllowlistedTraceLabels() {
        TraceStore.put("finalAnswer.evidenceReleaseState", "metadata_incomplete");
        TraceStore.put("finalAnswer.presentationReason", "provisional_presentation_withheld");
        TraceStore.put("rag.evidence.promotion.disabledReason", "citation_gate_blocked");
        var receipt = ChatApiController.capturePublicAnswerTrace(
                Map.of("finalAnswer.publicEvidenceCount", 5, "userQuery", "synthetic query"),
                List.of(), "fixture", true, 30000, 25050L);
        assertEquals(0L, receipt.facts().get("finalAnswer.publicEvidenceCount"));
        assertEquals("metadata_incomplete", receipt.facts().get("finalAnswer.evidenceReleaseState"));
        assertEquals("provisional_presentation_withheld", receipt.facts().get("finalAnswer.presentationReason"));
        assertEquals("citation_gate_blocked", receipt.facts().get("rag.evidence.promotion.disabledReason"));
        assertFalse(receipt.facts().containsKey("userQuery"));
        assertEquals("controller_first_body", receipt.stages().get(0).get("step"));
        assertEquals(25050L, receipt.stages().get(0).get("durationMs"));
    }

    static ChatResult result(List<RagEvidenceMetadata> evidence) {
        return ChatResult.of(BODY, "fixture", true, java.util.Set.of(), evidence);
    }

    static RagEvidenceMetadata source(String marker, String suffix) {
        return new RagEvidenceMetadata(marker, "WEB", "Observation", "https://example.org/" + suffix,
                null, null, null, 1, null, null);
    }
}
