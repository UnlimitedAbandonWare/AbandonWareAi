package com.example.lms.service.rag;

import com.example.lms.guard.GuardProfileProps;
import com.example.lms.rag.model.QueryDomain;
import com.example.lms.search.TraceStore;
import com.example.lms.service.guard.CitationGate;
import com.example.lms.service.guard.GuardContext;
import com.example.lms.service.guard.GuardContextHolder;
import com.example.lms.service.postprocess.FinalAnswerPostProcessor;
import com.example.lms.service.postprocess.OutputSanitizer;
import com.example.lms.service.rag.guard.EvidenceGate;
import dev.langchain4j.data.document.Metadata;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.rag.content.Content;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;

import java.util.List;

import static org.junit.jupiter.api.Assertions.*;

class DirectivePromotionGuardT02T04T05Test {
    private static final String QUESTION = "What does Northbay Labs manufacture and where is its testing facility?";
    private static final String PASSAGE = "Northbay Labs manufactures battery testing equipment in Busan.";
    private static final String LOCATOR = "https://example.org/report%2Ffield";
    private final GuardContext guard = new GuardContext();
    private RagEvidenceAttributionService service;

    @BeforeEach
    void setup() {
        TraceStore.installContext(new java.util.concurrent.ConcurrentHashMap<>());
        GuardContextHolder.set(guard);
        var gate = new EvidenceGate(0.20, 0.02, 0.60, 0.80, false);
        var profile = new GuardProfileProps();
        profile.setProfile("PROFILE_HEX");
        ReflectionTestUtils.setField(gate, "guardProfileProps", profile);
        service = new RagEvidenceAttributionService(gate, new CitationGate(false), null);
    }

    @AfterEach
    void clearContext() {
        GuardContextHolder.clear();
        TraceStore.clear();
    }

    @Test
    void t02t04OneDistinctLocatorAndItsAliasCannotSatisfyMinimumTwo() {
        guard.setMinCitations(2);
        var result = promote(List.of(doc(LOCATOR), doc(LOCATOR.replace("%2F", "%2f"))));
        assertEquals(RagEvidenceAttributionService.PromotionReason.CITATION_GATE_BLOCKED, result.reason());
        assertEquals(List.of(), result.evidence());
        assertEquals(2, guard.getMinCitations());
    }

    @Test
    void t04UnsafeAndMismatchedDestinationsNeverSubstituteTheAdmittedUrl() {
        guard.setMinCitations(1);
        var result = promote(List.of(doc(LOCATOR)));
        assertEquals(1, result.evidence().size());
        String marker = result.evidence().get(0).marker();
        String body = "[Field report " + marker + "](https://127.0.0.1/report) "
                + "[Wrong page " + marker + "](https://example.org/other)";
        var finished = new FinalAnswerPostProcessor(new OutputSanitizer()).process(
                new FinalAnswerPostProcessor.Request(body, body, true, true, false, true,
                        false, false, false, null, result.evidence()));
        assertEquals("Field report Wrong page", finished.content());
    }

    @Test
    void t05LaterAdmissionUsesItsOwnSnapshotAndEmptyRetryCannotBorrowIt() {
        guard.setMinCitations(1);
        assertTrue(promote(List.of()).evidence().isEmpty());
        var late = promote(List.of(doc(LOCATOR)));
        assertEquals(1, late.evidence().size());
        assertTrue(promote(List.of()).evidence().isEmpty());
        assertEquals(LOCATOR, late.evidence().get(0).source());
    }

    private RagEvidenceAttributionService.PromotionResult promote(List<Content> docs) {
        return service.promoteForPromptDetailed(QUESTION, docs, List.of(), List.of(), QueryDomain.GENERAL, false);
    }

    private static Content doc(String url) {
        return Content.from(TextSegment.from(PASSAGE, new Metadata().put("url", url)));
    }
}
