package com.example.lms.service;

import com.example.lms.rag.model.QueryDomain;
import com.example.lms.domain.enums.VisionMode;
import com.example.lms.orchestration.OrchestrationSignals;
import com.example.lms.search.TraceStore;
import com.example.lms.service.guard.CitationGate;
import com.example.lms.service.guard.EvidenceAwareGuard;
import com.example.lms.service.guard.GuardContext;
import com.example.lms.service.guard.GuardContextHolder;
import com.example.lms.service.rag.RagEvidenceAttributionService;
import com.example.lms.service.rag.rerank.RerankKnobResolver;
import dev.langchain4j.data.document.Metadata;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.rag.content.Content;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;

import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

class ChatRetrievalStarvationFallbackTest {

    @AfterEach
    void tearDown() {
        GuardContextHolder.clear();
        TraceStore.clear();
    }

    @Test
    void citationShortfallRetainsCoverageClearedPartialLocatorsWithoutPrematurePromotion() {
        var service = new RagEvidenceAttributionService(null, new CitationGate(false), null);
        GuardContext ctx = GuardContext.defaultContext();
        ctx.setMinCitations(2);
        GuardContextHolder.set(ctx);

        Content webDoc = Content.from(TextSegment.from(
                "Spring Boot graceful shutdown suspends active HTTP requests before stopping.",
                new Metadata(Map.of(
                        "title", "Spring Boot Graceful Shutdown",
                        "url", "https://docs.spring.io/spring-boot/reference/web/graceful-shutdown.html"))));

        var result = service.promoteForPromptDetailed(
                "Spring Boot graceful shutdown 설정", List.of(webDoc), List.of(), List.of(),
                QueryDomain.GENERAL, false);

        assertEquals(RagEvidenceAttributionService.PromotionStatus.CONFIRMED_EMPTY, result.status());
        assertEquals(RagEvidenceAttributionService.PromotionReason.CITATION_GATE_BLOCKED, result.reason());
        assertTrue(result.evidence().isEmpty());
        assertEquals(1, result.verifiedPartialEvidence().size());
        assertEquals("https://docs.spring.io/spring-boot/reference/web/graceful-shutdown.html",
                result.verifiedPartialEvidence().get(0).source());
    }

    @Test
    void unavailableAndFailurePromotionResultsCarryEmptyVerifiedPartialEvidence() {
        assertTrue(RagEvidenceAttributionService.PromotionResult.unavailable().verifiedPartialEvidence().isEmpty());
        assertTrue(RagEvidenceAttributionService.PromotionResult.callerFailure().verifiedPartialEvidence().isEmpty());
    }

    @Test
    void zeroCitationGuardDefersDraftOnlyForEligibleNonStrictLowRiskQueries() {
        EvidenceAwareGuard guard = new EvidenceAwareGuard();
        String substantiveDraft = "해시 테이블은 키를 해시 함수로 버킷 인덱스에 매핑하여 평균 O(1) 조회를 제공합니다.";
        GuardContext ctx = GuardContext.defaultContext();
        ctx.setMinCitations(2);
        ctx.setUserQuery("해시 테이블 조회 시간복잡도 설명해줘");
        ctx.setHighRiskQuery(false);
        GuardContextHolder.set(ctx);

        // Opt-in deferred mode preserves substantive draft with no memory write.
        var deferred = guard.guardWithEvidence(substantiveDraft, List.of(), 1, VisionMode.HYBRID, true);
        assertEquals(EvidenceAwareGuard.GuardAction.ALLOW_NO_MEMORY, deferred.action());
        assertEquals(substantiveDraft, deferred.finalDraft());
        assertFalse(deferred.degradedToEvidence());
        assertEquals("DEFER_ZERO_CITATION_DRAFT", TraceStore.get("guard.final.action"));

        // Default 3-arg call keeps strict existing detour behavior unchanged.
        TraceStore.clear();
        var legacy = guard.guardWithEvidence(substantiveDraft, List.of(), 1);
        assertNotEquals("DEFER_ZERO_CITATION_DRAFT", TraceStore.get("guard.final.action"));

        // Strict vision mode refuses deferral even when flag is true.
        TraceStore.clear();
        var strict = guard.guardWithEvidence(substantiveDraft, List.of(), 1, VisionMode.STRICT, true);
        assertNotEquals("DEFER_ZERO_CITATION_DRAFT", TraceStore.get("guard.final.action"));

        // High-risk context refuses deferral even when flag is true.
        TraceStore.clear();
        ctx.setHighRiskQuery(true);
        var highRisk = guard.guardWithEvidence(substantiveDraft, List.of(), 1, VisionMode.HYBRID, true);
        assertNotEquals("DEFER_ZERO_CITATION_DRAFT", TraceStore.get("guard.final.action"));

        // Effective GuardProfile.STRICT via HYBRID mode also refuses deferral even when flag is true.
        TraceStore.clear();
        ctx.setHighRiskQuery(false);
        ctx.setGuardLevel("STRICT");
        var strictCtx = guard.guardWithEvidence(substantiveDraft, List.of(), 1, VisionMode.HYBRID, true);
        assertNotEquals("DEFER_ZERO_CITATION_DRAFT", TraceStore.get("guard.final.action"));
    }

    @Test
    void emptyRerankAndZeroSearchHitsActivatePracticalReferencePathWithoutFakeEvidence() {
        Content docA = Content.from(TextSegment.from("Alpha technical overview", new Metadata(Map.of("title", "Alpha"))));
        Content docB = Content.from(TextSegment.from("Beta technical overview", new Metadata(Map.of("title", "Beta"))));
        var rerank = ChatRerankStep.run(
                "Alpha Beta 비교",
                List.of(docA, docB),
                true, false, 2,
                RerankKnobResolver.resolve(Map.of()),
                new OrchestrationSignals(false, false, false, false, false, false, false, false, "test", false, 0.0, List.of()),
                null,
                Map.of(),
                (backend, onnx) -> (q, c, k) -> List.of());

        assertEquals(2, rerank.topDocs().size());
        assertEquals("empty", TraceStore.get("rerank.fallback.reason"));

        String ref = PracticalAnswerReleaseResolver.formatReferenceGeneralNoEvidence(
                "Alpha Beta 비교",
                "Alpha와 Beta는 설계 목적이 다르며 환경에 맞게 선택해야 합니다.");
        assertTrue(ref.startsWith("현재 검색된 자료만으로는 직접적인 인용 근거를 확보하지 못했습니다."));
        assertFalse(ref.contains("https://"));
    }
}
