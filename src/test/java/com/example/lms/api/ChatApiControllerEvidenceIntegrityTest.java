package com.example.lms.api;

import com.example.lms.dto.AnswerExecutionTrace;
import com.example.lms.dto.RagEvidenceMetadata;
import com.example.lms.orchestration.control.RagControlPresentationBoundary.Projection;
import com.example.lms.search.TraceStore;
import com.example.lms.service.ChatResult;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;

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
                List.of(), false, "fixture", true, 30000, 25050L);
        assertEquals(0L, receipt.facts().get("finalAnswer.publicEvidenceCount"));
        assertEquals("metadata_incomplete", receipt.facts().get("finalAnswer.evidenceReleaseState"));
        assertEquals("provisional_presentation_withheld", receipt.facts().get("finalAnswer.presentationReason"));
        assertEquals("citation_gate_blocked", receipt.facts().get("rag.evidence.promotion.disabledReason"));
        assertFalse(receipt.facts().containsKey("userQuery"));
        assertEquals("controller_first_body", receipt.stages().get(0).get("step"));
        assertEquals(25050L, receipt.stages().get(0).get("durationMs"));
    }

    @ParameterizedTest
    @ValueSource(strings = {"DELIVERED_TO_ANSWER", "NOT_REQUESTED"})
    void withdrawnPublicEvidenceClearsPreviouslyDeliveredSourceLanesAndGraph(String deliveryState) {
        var result = result(List.of(source("W1", "schedule"), source("W2", "update")));
        var snapshot = ChatApiController.freezePublicAnswer(result, BODY, false, Projection.failClosed(null));
        var workflowFacts = Map.<String, Object>of(
                "chat.evidence.deliveryState", deliveryState,
                "rag.attribution.contributingLanes", "OPENAI_WEB,GRAPH_RAG,VECTOR_RAG",
                "relationReasoning.status", "graph_prepared",
                "relationReasoning.nodeCount", 2,
                "relationReasoning.edgeCount", 1,
                "relationReasoning.connection1", "POTENTIAL_CONFLICT:W1:W2",
                "relationReasoning.hypothesis1", "POSSIBLE_LINK_NEEDS_DIRECT_EVIDENCE");

        var receipt = ChatApiController.capturePublicAnswerTrace(workflowFacts, snapshot.evidence(),
                snapshot.evidenceWithdrawn(), "fixture", true, 40, null);

        assertEquals(0L, receipt.facts().get("finalAnswer.publicEvidenceCount"));
        assertEquals("DELIVERED_TO_ANSWER".equals(deliveryState) ? "PROMOTED_WITHHELD_AT_RELEASE" : deliveryState,
                receipt.facts().get("chat.evidence.deliveryState"));
        assertFalse(receipt.facts().containsKey("rag.attribution.contributingLanes"));
        assertEquals("graph_prepared", receipt.facts().get("relationReasoning.status"));
        assertEquals(0L, receipt.facts().get("relationReasoning.nodeCount"));
        assertEquals(0L, receipt.facts().get("relationReasoning.edgeCount"));
        assertFalse(receipt.facts().containsKey("relationReasoning.connection1"));
        assertFalse(receipt.facts().containsKey("relationReasoning.hypothesis1"));
        assertEquals(receipt.facts(), AnswerExecutionTrace.decode(receipt.encode()).facts());
        assertEquals(deliveryState, workflowFacts.get("chat.evidence.deliveryState"));
    }

    @Test
    void preservesDeliveredSourceLanesAndGenuineDirectModelAnswers() {
        var delivered = result(List.of(source("W1", "schedule"),
                new RagEvidenceMetadata("V1", "VECTOR", "Schedule excerpt", "https://example.org/vector", null, null, null, 1, null, null),
                new RagEvidenceMetadata("V2", "KG", "Related event", "https://example.org/graph", null, null, null, 2, null, null)));
        var snapshot = ChatApiController.freezePublicAnswer(delivered, BODY, false, Projection.passThrough(BODY));
        var workflowFacts = Map.<String, Object>of(
                "chat.evidence.deliveryState", "DELIVERED_TO_ANSWER",
                "rag.attribution.contributingLanes", "OPENAI_WEB,GRAPH_RAG,VECTOR_RAG",
                "relationReasoning.status", "graph_prepared",
                "relationReasoning.nodeCount", 2,
                "relationReasoning.edgeCount", 1,
                "relationReasoning.connection1", "RELATED:W1:V2");

        var receipt = ChatApiController.capturePublicAnswerTrace(workflowFacts, snapshot.evidence(),
                snapshot.evidenceWithdrawn(), "fixture", true, 40, null);
        assertEquals(3L, receipt.facts().get("finalAnswer.publicEvidenceCount"));
        assertEquals("DELIVERED_TO_ANSWER", receipt.facts().get("chat.evidence.deliveryState"));
        assertEquals("OPENAI_WEB,GRAPH_RAG,VECTOR_RAG", receipt.facts().get("rag.attribution.contributingLanes"));
        assertEquals("RELATED:W1:V2", receipt.facts().get("relationReasoning.connection1"));
        assertEquals(receipt.facts(), AnswerExecutionTrace.decode(receipt.encode()).facts());

        var direct = ChatApiController.capturePublicAnswerTrace(
                Map.of("chat.evidence.deliveryState", "NO_RAW_RESULTS", "rag.attribution.contributingLanes", "DIRECT_MODEL"),
                List.of(), false, "fixture", false, 40, null);
        assertEquals("NO_RAW_RESULTS", direct.facts().get("chat.evidence.deliveryState"));
        assertEquals("DIRECT_MODEL", direct.facts().get("rag.attribution.contributingLanes"));
    }

    @Test
    void citationFreeScenarioGraphSurvivesTerminalCaptureAndRestore() {
        var receipt = ChatApiController.capturePublicAnswerTrace(Map.of(
                "chat.evidence.deliveryState", "NO_RAW_RESULTS",
                "relationReasoning.status", "graph_prepared",
                "relationReasoning.nodeCount", 2,
                "relationReasoning.edgeCount", 1,
                "relationReasoning.connection1", "RELATED:U1:U2"),
                List.of(), false, "fixture", true, 40, null);

        assertEquals("RELATED:U1:U2", receipt.facts().get("relationReasoning.connection1"));
        assertEquals(receipt.facts(), AnswerExecutionTrace.decode(receipt.encode()).facts());
    }

    static ChatResult result(List<RagEvidenceMetadata> evidence) {
        return ChatResult.of(BODY, "fixture", true, java.util.Set.of(), evidence);
    }

    static RagEvidenceMetadata source(String marker, String suffix) {
        return new RagEvidenceMetadata(marker, "WEB", "Observation", "https://example.org/" + suffix,
                null, null, null, 1, null, null);
    }
}
