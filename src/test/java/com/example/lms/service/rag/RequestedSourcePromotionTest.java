package com.example.lms.service.rag;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.Mockito.mock;

import com.example.lms.rag.model.QueryDomain;
import com.example.lms.search.TraceStore;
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
}
