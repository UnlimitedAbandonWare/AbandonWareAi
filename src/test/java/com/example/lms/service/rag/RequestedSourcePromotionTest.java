package com.example.lms.service.rag;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.anyList;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

import com.example.lms.rag.model.QueryDomain;
import com.example.lms.search.TraceStore;
import com.example.lms.service.guard.GuardContext;
import com.example.lms.service.guard.GuardContextHolder;
import com.example.lms.service.rag.guard.EvidenceGate;
import com.example.lms.util.HashUtil;
import dev.langchain4j.data.document.Metadata;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.rag.content.Content;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;

class RequestedSourcePromotionTest {
    @AfterEach
    void clearTrace() {
        GuardContextHolder.clear();
        TraceStore.clear();
    }

    @Test
    void promotesOnlyTheLocatorBoundByThisRequest() {
        String target = "https://docs.example.org/guides/starter";
        var service = new RagEvidenceAttributionService(mock(EvidenceGate.class), null, null);
        var passage = Content.from(TextSegment.from("Original instructions describe how to format a string.",
                Metadata.from(Map.of("url", target, "source", target, "provider", "requested_document"))));
        TraceStore.put("rag.dynamic.route", "WEB_SEARCH_RAG");
        TraceStore.put("web.origin.fetchOutcome", "FETCHED");
        TraceStore.putInternal("web.origin.boundLocator", HashUtil.sha256("https://docs.example.org/other"));
        assertTrue(service.promoteForPrompt(target, List.of(passage), List.of(), List.of(), QueryDomain.GENERAL, false).isEmpty());

        TraceStore.putInternal("web.origin.boundLocator", HashUtil.sha256(target));
        var promoted = service.promoteForPrompt(target, List.of(passage), List.of(), List.of(), QueryDomain.GENERAL, false);
        assertEquals(1, promoted.size());
        assertEquals(target, promoted.get(0).source());
    }

    @Test
    void keepsAnExactlyBoundOriginalUnderAnAutomaticOfficialPreference() {
        String target = "https://github.com/AtlasOrg/Atlas/blob/main/README.md";
        String question = "그리고 https://github.com/AtlasOrg/Atlas 저장소 링크를 참고해서 README 첫 제목만 출처와 함께 설명해 줘.";
        var guard = new GuardContext();
        guard.setUserQuery(question);
        guard.setOfficialOnly(true);
        GuardContextHolder.set(guard);
        TraceStore.put("rag.dynamic.route", "WEB_SEARCH_RAG");
        TraceStore.put("web.origin.fetchOutcome", "FETCHED");
        TraceStore.putInternal("web.origin.boundLocator", HashUtil.sha256(target));
        var service = new RagEvidenceAttributionService(mock(EvidenceGate.class), null, null);
        var original = Content.from(TextSegment.from("# Atlas\n\nAn event catalogue.",
                Metadata.from(Map.of("url", target, "source", target, "provider", "requested_document"))));

        assertTrue(service.promoteForPrompt(question, List.of(original), List.of(), List.of(), QueryDomain.GENERAL, false).isEmpty());
        TraceStore.putInternal("chat.plan.autoSelectedDefault", true);
        TraceStore.put("plan.id", "ap1_auth_web.v1");
        assertTrue(service.promoteForPrompt(question, List.of(original), List.of(), List.of(), QueryDomain.GENERAL, false).isEmpty());
        TraceStore.put("plan.id", "safe.v1");

        var promoted = service.promoteForPrompt(question, List.of(original), List.of(), List.of(), QueryDomain.GENERAL, false);
        assertEquals(1, promoted.size());
        assertEquals(target, promoted.get(0).source());
        guard.setGuardLevel("STRICT");
        assertTrue(service.promoteForPrompt(question, List.of(original), List.of(), List.of(), QueryDomain.GENERAL, false).isEmpty());
        guard.setGuardLevel(null);
        assertTrue(service.promoteForPrompt(question, List.of(original), List.of(), List.of(), QueryDomain.GENERAL, true).isEmpty());
        TraceStore.putInternal("web.origin.boundLocator", HashUtil.sha256("https://github.com/AtlasOrg/other"));
        assertTrue(service.promoteForPrompt(question, List.of(original), List.of(), List.of(), QueryDomain.GENERAL, false).isEmpty());
    }

    @Test
    void retainsOneDirectLocatorBelowPlanMinimumAsBoundSubset() {
        String locator = "https://docs.example.org/guides/rotor";
        var guard = new GuardContext();
        guard.setUserQuery(locator);
        guard.setPlanMinCitations(3);
        GuardContextHolder.set(guard);
        TraceStore.put("plan.id", "document_evidence.v1");
        TraceStore.put("rag.dynamic.route", "WEB_SEARCH_RAG");
        TraceStore.put("web.origin.fetchOutcome", "FETCHED");
        TraceStore.putInternal("web.origin.boundLocator", HashUtil.sha256(locator));
        var service = new RagEvidenceAttributionService(mock(EvidenceGate.class), null, null);

        var result = service.promoteForPromptDetailed(locator, List.of(rotorPassage(locator)), List.of(), List.of(),
                QueryDomain.GENERAL, false);

        assertEquals(true, TraceStore.get("rag.evidence.promotion.evidenceGatePassed"));
        assertEquals(3, TraceStore.get("rag.evidence.promotion.citationMin"));
        assertEquals(RagEvidenceAttributionService.PromotionReason.CITATION_GATE_BLOCKED, result.reason());
        assertTrue(result.evidence().isEmpty(), "a bound subset cannot satisfy the release minimum");
        assertEquals(List.of(locator), result.verifiedPartialEvidence().stream().map(item -> item.source()).toList(),
                "the coverage-approved, request-bound locator should survive the citation shortfall");
    }

    @Test
    void highRiskExplicitMinimumAndFailedCoverageStillRejectTheLocator() {
        String locator = "https://docs.example.org/guides/rotor";
        String question = "Which alloy is specified for the calibration rotor?";
        var guard = new GuardContext();
        guard.setHighRiskQuery(true);
        guard.setGuardLevel("STRICT");
        guard.setMinCitations(3);
        GuardContextHolder.set(guard);
        TraceStore.put("rag.dynamic.route", "WEB_SEARCH_RAG");
        var gate = mock(EvidenceGate.class);
        var service = new RagEvidenceAttributionService(gate, null, null);
        var web = List.of(rotorPassage(locator));

        var uncovered = service.promoteForPromptDetailed(question, web, List.of(), List.of(), QueryDomain.GENERAL, false);
        assertEquals(RagEvidenceAttributionService.PromotionReason.EVIDENCE_GATE_BLOCKED, uncovered.reason());
        assertTrue(uncovered.evidence().isEmpty());
        assertTrue(uncovered.verifiedPartialEvidence().isEmpty());

        when(gate.hasSufficientCoverage(anyString(), anyList(), anyList(), anyList(), eq(false), eq(QueryDomain.GENERAL)))
                .thenReturn(true);
        var covered = service.promoteForPromptDetailed(question, web, List.of(), List.of(), QueryDomain.GENERAL, false);
        assertEquals(true, TraceStore.get("rag.evidence.promotion.evidenceGatePassed"));
        assertEquals(RagEvidenceAttributionService.PromotionReason.CITATION_GATE_BLOCKED, covered.reason());
        assertTrue(covered.evidence().isEmpty());

        var missing = service.promoteForPromptDetailed(question, List.of(), List.of(), List.of(), QueryDomain.GENERAL, false);
        assertEquals(RagEvidenceAttributionService.PromotionReason.NO_CITABLE_LOCATOR, missing.reason());
        assertTrue(missing.evidence().isEmpty());
    }

    private static Content rotorPassage(String locator) {
        return Content.from(TextSegment.from("The calibration rotor is specified to use titanium alloy.",
                Metadata.from(Map.of("url", locator, "source", locator, "provider", "requested_document"))));
    }
}
