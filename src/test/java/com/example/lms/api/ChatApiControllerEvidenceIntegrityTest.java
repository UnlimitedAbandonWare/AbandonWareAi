package com.example.lms.api;

import com.example.lms.dto.AnswerExecutionTrace;
import com.example.lms.dto.ChatResponseDto;
import com.example.lms.dto.ChatStreamEvent;
import com.example.lms.dto.LearningContextMetadata;
import com.example.lms.dto.RagEvidenceMetadata;
import com.example.lms.orchestration.control.RagControlPresentationBoundary.Projection;
import com.example.lms.search.TraceStore;
import com.example.lms.service.ChatResult;
import com.example.lms.service.ChatHistoryService;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;
import org.junit.jupiter.params.provider.ValueSource;
import org.mockito.ArgumentCaptor;
import org.slf4j.LoggerFactory;

import java.util.List;
import java.util.Map;
import java.util.stream.IntStream;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

class ChatApiControllerEvidenceIntegrityTest {
    private static final String BODY = "The observing window opens on Tuesday [W1].";

    @ParameterizedTest(name = "{0}")
    @CsvSource(value = {
        "T01| | |UNOBSERVED|FINAL_EVIDENCE_GAP",
        "T02|0| |PROMOTION|PROMOTION_EVIDENCE_GAP",
        "T03|2| |VERIFICATION_RELEASE|FINAL_EVIDENCE_GAP",
        "T04|2|0|PROMOTION|PROMOTION_EVIDENCE_GAP",
        "T05|2|2|VERIFICATION_RELEASE|FINAL_EVIDENCE_GAP"
    }, delimiter = '|')
    void terminalLineageSeparatesRetrievedPromotedAndObservedCitableCounts(String id,
            Integer promoted, Integer citable, String firstBrokenStage, String verdict) {
        TraceStore.clear();
        var input = lineageInput();
        if (promoted != null) input.put("rag.evidence.promotion.promotedCount", promoted);
        if (citable != null) input.put("prompt.citableEvidenceCount", citable);

        var trace = ChatApiController.capturePublicAnswerTrace(input, List.of(), false, "fixture", true, 40, null);
        var facts = AnswerExecutionTrace.decode(trace.encode()).facts();

        assertAll(id,
                () -> assertEquals(5L, facts.get("rag.lineage.retrievedCount")),
                () -> assertEquals(5L, facts.get("rag.lineage.promptEvidenceCount")),
                () -> assertEquals(0L, facts.get("rag.lineage.finalPublicCount")),
                () -> assertEquals(true, facts.get("rag.lineage.silentDrop")),
                () -> assertEquals(firstBrokenStage, facts.get("rag.lineage.firstBrokenStage")),
                () -> assertEquals(verdict, facts.get("rag.lineage.verdict")),
                () -> assertEquals(promoted == null ? null : promoted.longValue(),
                        facts.get("rag.evidence.promotion.promotedCount")),
                () -> assertEquals(citable != null, facts.containsKey("rag.lineage.promptCitableCount")),
                () -> assertEquals(citable == null ? null : citable.longValue(),
                        facts.get("rag.lineage.promptCitableCount")));
    }

    @ParameterizedTest
    @ValueSource(ints = {0, 1, 2, 3, 4, 5, 6})
    void absentOrInvalidCitableObservationCannotInheritOrInventAPromptCount(int caseIndex) {
        TraceStore.clear();
        var input = lineageInput();
        input.put("rag.lineage.promptCitableCount", 4);
        var invalid = java.util.Arrays.asList(null, -1, 1_000_000_001L, 4_294_967_296L, "bad", "0", 1.5);
        if (invalid.get(caseIndex) != null) input.put("prompt.citableEvidenceCount", invalid.get(caseIndex));

        var facts = ChatApiController.capturePublicAnswerTrace(input, List.of(), false, "fixture", true, 40, null).facts();

        assertFalse(facts.containsKey("rag.lineage.promptCitableCount"));
        assertFalse(facts.containsKey("prompt.citableEvidenceCount"));
        assertEquals("UNOBSERVED", facts.get("rag.lineage.firstBrokenStage"));
        assertEquals("FINAL_EVIDENCE_GAP", facts.get("rag.lineage.verdict"));
        assertEquals(4, input.get("rag.lineage.promptCitableCount"));
    }

    @ParameterizedTest
    @CsvSource(value = {" |VERIFICATION_RELEASE", "0|PROMOTION", "2|VERIFICATION_RELEASE"}, delimiter = '|')
    void terminalReceiptRequiresRenderedRowsForTheLegacyPromptAlias(Integer rendered, String firstBrokenStage) {
        TraceStore.clear();
        var input = lineageInput();
        input.put("rag.evidence.promotion.promotedCount", 3);
        input.put("prompt.citableEvidenceCount", 3);
        if (rendered != null) input.put("prompt.citableEvidenceRenderedCount", rendered);

        var trace = ChatApiController.captureTerminalPublicAnswerTrace(input, List.of(), false, "fixture", true, 40, null);
        var facts = trace.facts();

        assertEquals(3L, facts.get("rag.evidence.promotion.promotedCount"));
        assertEquals(firstBrokenStage, facts.get("rag.lineage.firstBrokenStage"));
        assertEquals(rendered != null, facts.containsKey("prompt.citableEvidenceCount"));
        assertEquals(rendered != null, facts.containsKey("rag.lineage.promptCitableCount"));
        assertEquals(rendered == null ? null : rendered.longValue(), facts.get("rag.lineage.promptCitableCount"));
        assertEquals(3, input.get("prompt.citableEvidenceCount"));

        var persistenceMeta = new java.util.LinkedHashMap<>(input);
        persistenceMeta.put("rag.lineage.promptCitableCount", 3);
        ChatApiController.normalizeTerminalPromptCitableCount(persistenceMeta);
        persistenceMeta.put(AnswerExecutionTrace.KEY, trace);
        assertFalse(persistenceMeta.containsKey("rag.lineage.promptCitableCount"));
        assertEquals(3, persistenceMeta.get("rag.evidence.promotion.promotedCount"));
        var history = mock(ChatHistoryService.class);
        when(history.appendMessageReturningId(eq(7L), eq("system"), anyString())).thenReturn(81L);
        assertEquals(81L, ChatTraceSnapshotPointerPersister.persist(7L, 80L, "fixture", "SSE",
                "/api/chat/stream", persistenceMeta, null, null, history,
                LoggerFactory.getLogger(ChatApiControllerEvidenceIntegrityTest.class), false, List.of()));
        var pointer = ArgumentCaptor.forClass(String.class);
        verify(history).appendMessageReturningId(eq(7L), eq("system"), pointer.capture());
        var restored = ChatTraceMetaMessageRestorer.parseSnapshotPointer(pointer.getValue(), 81L).orElseThrow();
        assertEquals(rendered == null ? null : rendered.longValue(),
                restored.diagnostics().get("prompt.citableEvidenceCount"));
        assertEquals(facts, restored.executionTrace().facts());
    }

    @ParameterizedTest
    @ValueSource(longs = {0L, 2L, 1_000_000_000L})
    void renderedCountIsAuthoritativeEvenWithoutPromotionAlias(long rendered) {
        var input = lineageInput();
        input.put("prompt.citableEvidenceRenderedCount", rendered);
        var facts = ChatApiController.captureTerminalPublicAnswerTrace(
                input, List.of(), false, "fixture", true, 40, null).facts();
        assertEquals(rendered, facts.get("rag.lineage.promptCitableCount"));
        assertEquals(rendered, facts.get("prompt.citableEvidenceCount"));
        assertFalse(input.containsKey("prompt.citableEvidenceCount"));
    }

    @ParameterizedTest
    @ValueSource(ints = {0, 2})
    void compactCountSurvivesLongEvidenceAndOptionalStages(int count) {
        var meta = lineageInput();
        meta.put("prompt.citableEvidenceCount", count);
        meta.put("prompt.citableEvidenceRenderedCount", count);
        meta.put("plan.stageLedger", java.util.Collections.nCopies(32, Map.of(
                "stage", "rerank.crossEncoder.onnx", "status", "skipped_when_inactive",
                "durationMs", 3500000, "count", 1000000, "detail", "no_retrieval_marker")));
        var rows = List.of(
                new RagEvidenceMetadata("W1", "WEB", "문".repeat(500), "https://docs.example.org/a" + "a".repeat(283),
                        null, null, null, 1, 0.9, "test"),
                new RagEvidenceMetadata("W2", "WEB", "문".repeat(500), "https://docs.example.org/b" + "b".repeat(283),
                        null, null, null, 2, 0.8, "test"));
        var trace = ChatApiController.captureTerminalPublicAnswerTrace(meta, rows, false, "fixture", true, 40, null);
        meta.put(AnswerExecutionTrace.KEY, trace);
        var history = mock(ChatHistoryService.class);
        when(history.appendMessageReturningId(eq(7L), eq("system"), anyString())).thenReturn(81L);
        assertEquals(81L, ChatTraceSnapshotPointerPersister.persist(7L, 80L, "fixture", "SSE",
                "/api/chat/stream", meta, null, null, history,
                LoggerFactory.getLogger(ChatApiControllerEvidenceIntegrityTest.class), false, rows));
        var pointer = ArgumentCaptor.forClass(String.class);
        verify(history).appendMessageReturningId(eq(7L), eq("system"), pointer.capture());
        var saved = ChatTraceMetaMessageRestorer.parseSnapshotPointer(pointer.getValue(), 81L).orElseThrow();
        assertEquals(trace.facts(), saved.executionTrace().facts());
        assertEquals((long) count, saved.diagnostics().get("prompt.citableEvidenceCount"));
    }

    @Test
    void observedZeroKeepsAnExplicitReleaseHoldAfterPromotion() {
        TraceStore.clear();
        var input = lineageInput();
        input.put("rag.evidence.promotion.promotedCount", 2);
        input.put("prompt.citableEvidenceCount", 2);
        input.put("prompt.citableEvidenceRenderedCount", 0);
        input.put("finalAnswer.presentationHeld", true);
        input.put("finalAnswer.releaseStatus", "HOLD");
        input.put("finalAnswer.releaseReason", "claim_source_binding_unresolved");
        input.put("chat.evidence.deliveryState", "PROMOTED_WITHHELD_AT_RELEASE");

        var facts = ChatApiController.captureTerminalPublicAnswerTrace(
                input, List.of(), false, "fixture", true, 40, null).facts();

        assertEquals(0L, facts.get("rag.lineage.promptCitableCount"));
        assertEquals(2L, facts.get("rag.evidence.promotion.promotedCount"));
        assertEquals("WITHHELD_BY_POLICY", facts.get("rag.lineage.verdict"));
        assertEquals("VERIFICATION_RELEASE", facts.get("rag.lineage.firstBrokenStage"));
        assertEquals(false, facts.get("rag.lineage.silentDrop"));
    }

    private static Map<String, Object> lineageInput() {
        return new java.util.LinkedHashMap<>(Map.of(
                "rag.lineage.retrievedCount", 5,
                "rag.lineage.promptEvidenceCount", 5));
    }

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @Test
    void graphDeliveryCountsOnlyRowsWhosePromotedSourceStillMatches() {
        var first = source("W1", "first");
        var second = source("W2", "second");
        var facts = Map.<String, Object>of("rag.lineage.graphPromotedMarkers", List.of("W1", "W2"),
                "rag.lineage.graphRetrievedCount", 2, "rag.lineage.promptEvidenceCount", 2,
                "rag.evidence.public", List.of(first.toTraceMap(), second.toTraceMap()));
        var matching = ChatApiController.capturePublicAnswerTrace(facts, List.of(first, second), false, "fixture", true, 10, null);
        assertEquals(2L, matching.facts().get("rag.lineage.graphDeliveredCount"));
        var mixed = ChatApiController.capturePublicAnswerTrace(facts, List.of(source("W1", "other"), second), false, "fixture", true, 10, null);
        assertEquals("LINEAGE_MISMATCH", mixed.facts().get("rag.lineage.verdict"));
        assertEquals(1L, mixed.facts().get("rag.lineage.graphDeliveredCount"));

        var ambiguous = Map.<String, Object>of("rag.lineage.graphPromotedMarkers", List.of("W1"),
                "rag.evidence.public", List.of(first, source("W1", "another")));
        var trace = ChatApiController.capturePublicAnswerTrace(ambiguous, List.of(first), false, "fixture", true, 10, null);
        assertEquals(0L, trace.facts().get("rag.lineage.graphDeliveredCount"));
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
    void preservesBoundEvidenceAcrossEquivalentFinalPresentationAndRestore() {
        var evidence = List.of(source("W1", "schedule"));
        String semantic = BODY + "\r\n\r\nThis is the published schedule.";
        String normalized = semantic.replace("\r\n", "\n");
        var result = ChatResult.of(semantic, "fixture", true, java.util.Set.of(), evidence);
        var finalProjection = new Projection(normalized, normalized, false, null);
        var snapshot = ChatApiController.freezePublicAnswer(result, semantic, false, finalProjection);
        var trace = ChatApiController.captureTerminalPublicAnswerTrace(
                Map.of("prompt.citableEvidenceCount", 1, "prompt.citableEvidenceRenderedCount", 1), snapshot.evidence(),
                snapshot.evidenceWithdrawn(), "fixture", true, 10, null);
        var sync = new ChatResponseDto(snapshot.presentation().visibleAnswer(), 7L, "fixture", true,
                null, null, LearningContextMetadata.empty(), snapshot.evidence()).withExecutionTrace(trace);
        var sse = ChatStreamEvent.doneWithAnswer(snapshot.presentation().visibleAnswer(), "fixture", true,
                7L, null, null, LearningContextMetadata.empty(), snapshot.evidence(), null)
                .withObservation(Map.of(AnswerExecutionTrace.KEY, trace));

        var history = mock(ChatHistoryService.class);
        when(history.appendMessageReturningId(eq(7L), eq("system"), anyString())).thenReturn(81L);
        assertEquals(81L, persistEvidencePointer(history, 80L, snapshot.evidence(), trace));
        var pointer = ArgumentCaptor.forClass(String.class);
        verify(history).appendMessageReturningId(eq(7L), eq("system"), pointer.capture());
        var restored = ChatTraceMetaMessageRestorer.parseSnapshotPointer(pointer.getValue(), 81L).orElseThrow();

        var ephemeral = mock(ChatHistoryService.class);
        assertNull(persistEvidencePointer(ephemeral, null, evidence, trace));
        verifyNoInteractions(ephemeral);
        var failedSave = mock(ChatHistoryService.class);
        when(failedSave.appendMessageReturningId(eq(7L), eq("system"), anyString()))
                .thenThrow(new IllegalStateException("synthetic save failure"));
        assertNull(persistEvidencePointer(failedSave, 80L, evidence, trace));
        assertEquals(true, TraceStore.get("chat.traceSnapshotPointer.suppressed.persist"));
        var malformed = ChatApiController.freezePublicAnswer(
                result(List.of(source("W1", "schedule"), source("W1", "different"))),
                BODY, false, Projection.passThrough(BODY));
        assertTrue(malformed.presentation().held());
        assertTrue(malformed.evidence().isEmpty());

        assertEquals(normalized, sync.getContent());
        assertEquals(normalized, sse.data());
        assertEquals(normalized, snapshot.presentation().persistableAnswer());
        assertEquals(80L, restored.assistantMessageId());
        assertAll(
                () -> assertFalse(snapshot.evidenceWithdrawn(), "Normalizing line endings preserves the approved claim"),
                () -> assertEquals(evidence, sync.getEvidence()),
                () -> assertEquals(trace, sync.getExecutionTrace()),
                () -> assertEquals(evidence, sse.evidence()),
                () -> assertEquals(trace, sse.observation().executionTrace()),
                () -> assertEquals(evidence, restored.evidence()),
                () -> assertEquals(1L, restored.executionTrace().facts().get("rag.lineage.promptCitableCount")),
                () -> assertEquals(1L, restored.executionTrace().facts().get("finalAnswer.publicEvidenceCount")));
    }

    private static Long persistEvidencePointer(ChatHistoryService history, Long assistantMessageId,
            List<RagEvidenceMetadata> evidence, AnswerExecutionTrace trace) {
        return ChatTraceSnapshotPointerPersister.persist(7L, assistantMessageId, "fixture", "SSE", "/api/chat/stream",
                Map.of(AnswerExecutionTrace.KEY, trace), null, null, history,
                LoggerFactory.getLogger(ChatApiControllerEvidenceIntegrityTest.class), false, evidence);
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
    void claimBindingHoldDoesNotReportWorkflowWithheldEvidenceAsLost() {
        var projection = Projection.failClosed(null);
        var snapshot = ChatApiController.freezePublicAnswer(result(List.of()), BODY, false, projection);
        var workflowFacts = Map.<String, Object>of(
                "finalAnswer.presentationHeld", projection.held(),
                "finalAnswer.releaseStatus", "HOLD",
                "finalAnswer.releaseReason", "claim_source_binding_unresolved",
                "factVerifier.corrective.stopReason", "partial_exact_citation_rejected",
                "chat.evidence.deliveryState", "PROMOTED_WITHHELD_AT_RELEASE",
                "rag.lineage.retrievedCount", 4,
                "rag.lineage.promptEvidenceCount", 1,
                "prompt.citableEvidenceCount", 1);

        var receipt = ChatApiController.capturePublicAnswerTrace(workflowFacts, snapshot.evidence(),
                snapshot.evidenceWithdrawn(), "fixture", true, 40, null);

        var facts = AnswerExecutionTrace.decode(receipt.encode()).facts();
        assertFalse(snapshot.evidenceWithdrawn());
        assertTrue(snapshot.evidence().isEmpty());
        assertEquals("WITHDRAWN_BY_POLICY", facts.get("rag.lineage.status"));
        assertEquals("WITHHELD_BY_POLICY", facts.get("rag.lineage.verdict"));
        assertEquals("VERIFICATION_RELEASE", facts.get("rag.lineage.firstBrokenStage"));
        assertEquals("none", facts.get("rag.lineage.dropReason"));
        assertEquals(false, facts.get("rag.lineage.silentDrop"));
        assertEquals("HOLD", facts.get("finalAnswer.releaseStatus"));
        assertEquals("claim_source_binding_unresolved", facts.get("finalAnswer.releaseReason"));
        assertEquals("partial_exact_citation_rejected", facts.get("factVerifier.corrective.stopReason"));
        assertEquals("PROMOTED_WITHHELD_AT_RELEASE", facts.get("chat.evidence.deliveryState"));
        assertEquals(4L, facts.get("rag.lineage.retrievedCount"));
        assertEquals(1L, facts.get("rag.lineage.promptEvidenceCount"));
        assertEquals(0L, facts.get("rag.lineage.finalPublicCount"));
    }

    @ParameterizedTest
    @ValueSource(ints = {0, 1, 2})
    void deliveryStateAloneDoesNotHideAnUnexplainedLineageGap(int progression) {
        int promptCount = progression == 0 ? 0 : 1;
        int promotedCount = progression == 2 ? 1 : 0;
        var workflowFacts = Map.<String, Object>of(
                "finalAnswer.presentationHeld", false,
                "finalAnswer.releaseAllowed", true,
                "chat.evidence.deliveryState", "PROMOTED_WITHHELD_AT_RELEASE",
                "rag.lineage.retrievedCount", 4,
                "rag.lineage.promptEvidenceCount", promptCount,
                "prompt.citableEvidenceCount", promotedCount);
        var receipt = ChatApiController.capturePublicAnswerTrace(workflowFacts,
                List.of(), false, "fixture", true, 40, null);

        assertEquals(true, receipt.facts().get("rag.lineage.silentDrop"));
        assertEquals("LINEAGE_INCOMPLETE", receipt.facts().get("rag.lineage.status"));
        assertEquals(List.of("PRE_PROMPT_FILTER", "PROMOTION", "VERIFICATION_RELEASE").get(progression),
                receipt.facts().get("rag.lineage.firstBrokenStage"));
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

    @Test
    void publicPresentationRetainsOnlyUniqueSameDocumentWebSections() {
        var row = source("W1", "guide");
        var meta = new java.util.HashMap<String, Object>(Map.of(
                "finalAnswer.releaseStatus", "APPROVE", "finalAnswer.releaseAllowed", true));
        String valid = "See [W1](" + row.source() + "#overview).";
        assertEquals(valid, ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(
                meta, "Explain alpha", valid, List.of(row)));
        for (String suffix : List.of("?edit=1#overview", "#/other", "#!page", "#%2Fother", "/other")) {
            String invalid = "See [W1](" + row.source() + suffix + ").";
            assertFalse(ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(
                    meta, "Explain alpha", invalid, List.of(row)).contains("[W1]"), suffix);
        }
        assertFalse(ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(
                meta, "Explain alpha", valid, List.of(row, source("W1", "other"))).contains("[W1]"));
    }

    static RagEvidenceMetadata source(String marker, String suffix) {
        return new RagEvidenceMetadata(marker, "WEB", "Observation", "https://example.org/" + suffix,
                null, null, null, 1, null, null);
    }
}
