package com.example.lms.service;

import com.example.lms.domain.enums.ExecutionMode;
import com.example.lms.dto.ChatRequestDto;
import com.example.lms.gptsearch.dto.SearchMode;
import com.example.lms.guard.ConversationFrameV1;
import com.example.lms.orchestration.OrchestrationSignals;
import com.example.lms.search.TraceStore;
import com.example.lms.service.guard.EvidenceAwareGuard;
import com.example.lms.service.guard.GuardContext;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.rag.content.Content;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertSame;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.junit.jupiter.api.Assertions.fail;

/**
 * Multi-turn contract tests for the priorWebEvidence -&gt; post_generation flow.
 * Turn 1 web evidence must survive into an elaboration/comparison Turn 2, stay
 * sealed away from empty or unrelated follow-up queries, and a deferred weak
 * draft must remain recoverable instead of being expanded or dropped.
 */
class ChatWorkflowExpansionMultiTurnTest {

    private static final String ELABORATION = "자세히 말해줘봐";
    private static final String COMPARISON = "앞의 두 공식 자료를 비교해줘";

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    // ---- Turn 1 evidence preserved into Turn 2 ----------------------------

    @Test
    void priorSupplierPreservesAdmittedDocumentsForAnyFollowUp() {
        var documents = List.of(
                Content.from(TextSegment.from("turn one web evidence A")),
                Content.from(TextSegment.from("turn one web evidence B")));
        var supplier = ChatWorkflow.priorWebEvidenceSupplier(documents);

        assertTrue(supplier.priorTurnEvidence());
        for (String followUp : List.of(ELABORATION, COMPARISON, "", "다른 주제 질문")) {
            assertEquals(documents, supplier.evidence(followUp), followUp);
            assertEquals(List.of("turn one web evidence A", "turn one web evidence B"),
                    supplier.apply(followUp), followUp);
        }
    }

    @Test
    void priorSupplierDefensivelyCopiesAdmittedDocuments() {
        var admitted = new ArrayList<Content>();
        admitted.add(Content.from("kept evidence"));
        var supplier = ChatWorkflow.priorWebEvidenceSupplier(admitted);
        admitted.clear();
        assertEquals(1, supplier.evidence(ELABORATION).size());
    }

    @Test
    void reusedPriorEvidenceBypassesRetrievalAndRerankEvenOnBlankFollowUp() {
        var evidence = List.of(
                Content.from("turn one web evidence A"),
                Content.from("turn one web evidence B"));
        for (String followUp : List.of(ELABORATION, COMPARISON, "", "   ")) {
            var request = new ChatInitialEvidencePipeline.Request(followUp, true, true,
                    null, null, evidence, null, signals(), null, false);
            var result = ChatInitialEvidencePipeline.run(request, unusedRetrievers(), () -> {},
                    query -> Map.of(), () -> evidence.size(),
                    (backend, onnx) -> fail("reranker must not run on reused prior evidence"));
            assertSame(evidence, result.fused(), followUp);
            assertEquals(evidence, result.topDocs(), followUp);
            assertFalse(result.ragOnlyCompleted(), followUp);
        }
    }

    // ---- Turn 2 gate: prior evidence sealed from empty/unrelated queries --

    @Test
    void reuseGateAcceptsOnlyWholeTurnFollowUps() {
        assertTrue(ChatWorkflow.isPriorWebEvidenceRequest(request(ELABORATION).build()));
        assertTrue(ChatWorkflow.isPriorWebEvidenceRequest(request(COMPARISON).build()));
    }

    @Test
    void reuseGateRejectsBlankUnrelatedAndFreshnessQueries() {
        for (String message : List.of("", "   ", "원신에 스커크가 뭐냐?",
                "자세히 말해줘봐. 그리고 최신 소식도 알려줘", "다른 캐릭터도 자세히 말해줘봐")) {
            assertFalse(ChatWorkflow.isPriorWebEvidenceRequest(request(message).build()), message);
        }
        assertFalse(ChatWorkflow.isPriorWebEvidenceRequest(
                ChatRequestDto.builder().searchMode(SearchMode.AUTO)
                        .executionMode(ExecutionMode.AUTO).useWebSearch(true).useRag(true).build()),
                "missing message must not reuse prior evidence");
        assertFalse(ChatWorkflow.isPriorWebEvidenceRequest(null));
    }

    @Test
    void reuseGateRejectsScopedNonAutoAndMultimodalRequests() {
        for (var request : List.of(
                request(ELABORATION).useWebSearch(false).build(),
                request(ELABORATION).searchMode(SearchMode.FORCE_DEEP).build(),
                request(ELABORATION).executionMode(ExecutionMode.SELF_ASK).build(),
                request(ELABORATION).ragAnswerPolicy("evidence_only").build(),
                request(ELABORATION).inputType("image").build(),
                request(ELABORATION).attachmentIds(List.of("file-1")).build(),
                request(ELABORATION).imageBase64("Zm9v").build())) {
            assertFalse(ChatWorkflow.isPriorWebEvidenceRequest(request), request.getMessage());
        }
    }

    @Test
    void sameTurnSupplierNeverClaimsPriorEvidence() {
        ChatWorkflow.WebEvidenceSupplier sameTurn = new ChatWorkflow.WebEvidenceSupplier() {
            @Override
            public List<Content> evidence(String query) {
                return List.of(Content.from("same turn evidence"));
            }
        };
        assertFalse(sameTurn.priorTurnEvidence());
        assertEquals(List.of("same turn evidence"), sameTurn.apply(ELABORATION));
    }

    // ---- post_generation: expansion + weak-draft preservation -------------

    @Test
    void expansionGateRequiresAnUnsuppressedConversationFrame() {
        assertTrue(ChatWorkflow.allowsConversationExpansion(null));
        assertTrue(ChatWorkflow.allowsConversationExpansion(ConversationFrameV1.off(false)));
        assertFalse(ChatWorkflow.allowsConversationExpansion(
                enforcedFrame(ConversationFrameV1.Stance.REPAIR)));
        assertFalse(ChatWorkflow.allowsConversationExpansion(
                enforcedFrame(ConversationFrameV1.Stance.SAFETY_FIRST)));
        assertTrue(ChatWorkflow.allowsConversationExpansion(
                enforcedFrame(ConversationFrameV1.Stance.STANDARD)));
    }

    @Test
    void weakDraftDetectionKeepsWeakDraftsOnTheRecoveryPath() {
        var context = GuardContext.defaultContext();
        assertTrue(EvidenceAwareGuard.looksWeak(null, context));
        assertTrue(EvidenceAwareGuard.looksWeak("   ", context));
        assertTrue(EvidenceAwareGuard.looksWeak("정보 없음", context));
        assertTrue(EvidenceAwareGuard.looksWeak("제공된 문서에서 해당 내용을 찾을 수 없습니다.", context));
        assertFalse(EvidenceAwareGuard.looksWeak(
                "앞서 확인한 공식 자료에 따르면 해당 상품의 보증 기간은 구매일로부터 1년입니다.", context));
    }

    private static ConversationFrameV1 enforcedFrame(ConversationFrameV1.Stance stance) {
        return new ConversationFrameV1(ConversationFrameV1.Mode.ENFORCE, stance,
                ConversationFrameV1.LightweightRole.OBSERVE_ONLY, false, false, false,
                ConversationFrameV1.ReasonCode.DEFAULT);
    }

    private static ChatRequestDto.Builder request(String message) {
        return ChatRequestDto.builder().message(message).searchMode(SearchMode.AUTO)
                .executionMode(ExecutionMode.AUTO).useWebSearch(true).useRag(true);
    }

    private static OrchestrationSignals signals() {
        return new OrchestrationSignals(false, false, false, false, false, false, false,
                false, "test", false, 0.0, List.of());
    }

    private static ChatInitialEvidencePipeline.RetrievalAccess unusedRetrievers() {
        return new ChatInitialEvidencePipeline.RetrievalAccess(
                (queries, limit, sessionId, metadata) -> fail("retrieval unexpectedly invoked"),
                null, null, () -> fail("web fallback unexpectedly invoked"));
    }
}
