package com.example.lms.service.rag;

import com.example.lms.rag.model.QueryDomain;
import com.example.lms.search.TraceStore;
import com.example.lms.service.guard.CitationGate;
import com.example.lms.service.guard.GuardContext;
import com.example.lms.service.guard.GuardContextHolder;
import com.example.lms.service.rag.guard.EvidenceGate;
import dev.langchain4j.data.document.Metadata;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.rag.content.Content;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;

import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNull;

class RagEvidenceAttributionMinCitationsOverrideContractTest {

    @AfterEach
    void clear() {
        TraceStore.clear();
        GuardContextHolder.clear();
    }

    @Test
    void explicitMinCitationsFloorIsNotRelaxedForLowRiskDomain() {
        GuardContext ctx = GuardContext.defaultContext();
        ctx.setMinCitations(2);
        GuardContextHolder.set(ctx);

        RagEvidenceAttributionService service = newService();
        Content a = Content.from(TextSegment.from(
                "alpha body",
                Metadata.from(Map.of("title", "Alpha", "url", "https://a.example/1"))));

        RagEvidenceAttributionService.PromotionResult result = service.promoteForPromptDetailed(
                "alpha",
                List.of(a),
                List.of(),
                List.of(),
                QueryDomain.GENERAL,
                false);

        assertEquals(2, TraceStore.get("rag.evidence.promotion.citationMin"));
        assertEquals(RagEvidenceAttributionService.PromotionStatus.CONFIRMED_EMPTY, result.status());
        assertEquals(RagEvidenceAttributionService.PromotionReason.CITATION_GATE_BLOCKED, result.reason());
        assertNull(TraceStore.get("rag.evidence.promotion.unverifiedCitation"));
    }

    @Test
    void unsetMinCitationsStillRelaxesToOneForLowRiskDomain() {
        GuardContextHolder.set(GuardContext.defaultContext());

        RagEvidenceAttributionService service = newService();
        Content a = Content.from(TextSegment.from(
                "alpha body",
                Metadata.from(Map.of("title", "Alpha", "url", "https://a.example/1"))));

        RagEvidenceAttributionService.PromotionResult result = service.promoteForPromptDetailed(
                "alpha",
                List.of(a),
                List.of(),
                List.of(),
                QueryDomain.GAME,
                false);

        assertEquals(RagEvidenceAttributionService.PromotionStatus.PROMOTED, result.status());
        assertEquals(1, result.evidence().size());
        assertEquals(1, TraceStore.get("rag.evidence.promotion.citationMin"));
        assertEquals(Boolean.TRUE, TraceStore.get("rag.evidence.promotion.unverifiedCitation"));
    }

    private static RagEvidenceAttributionService newService() {
        return new RagEvidenceAttributionService(
                new PassingEvidenceGate(),
                new CitationGate(),
                null);
    }

    private static final class PassingEvidenceGate extends EvidenceGate {
        private PassingEvidenceGate() {
            super(0.0d, 0.0d, 0.0d, 0.0d, false);
        }

        @Override
        public boolean hasSufficientCoverage(
                String question,
                List<String> ragLines,
                List<String> memoryLines,
                List<String> kbLines,
                boolean followUp,
                QueryDomain domain) {
            return true;
        }
    }
}
