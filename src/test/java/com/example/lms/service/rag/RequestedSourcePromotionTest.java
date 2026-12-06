package com.example.lms.service.rag;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.Mockito.mock;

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
}
