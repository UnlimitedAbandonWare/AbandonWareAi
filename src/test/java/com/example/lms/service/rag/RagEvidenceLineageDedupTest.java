package com.example.lms.service.rag;

import com.example.lms.dto.RagEvidenceMetadata;
import com.example.lms.rag.model.QueryDomain;
import com.example.lms.search.TraceStore;
import com.example.lms.service.guard.CitationGate;
import com.example.lms.service.guard.GuardContextHolder;
import com.example.lms.trace.TraceContext;
import dev.langchain4j.data.document.Metadata;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.rag.content.Content;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;

import static org.assertj.core.api.Assertions.assertThat;

class RagEvidenceLineageDedupTest {
    private final RagEvidenceAttributionService service =
            new RagEvidenceAttributionService(null, new CitationGate(false), null);

    @AfterEach
    void clearRequestState() {
        TraceStore.clear();
        GuardContextHolder.clear();
        TraceContext.cleanupCurrentThread();
    }

    @Test
    void countsKgAndVectorCandidatesAndTheirCitableLocatorsInTheSameLane() {
        var graph = content("The AX120 pump graph connects its rotor and casing.",
                Map.of("url", "https://manual.example.org/diagram", "graphPath", "pump -> rotor"));
        var vector = content("The AX120 pump uses a replaceable copper rotor.",
                Map.of("url", "https://manual.example.net/spec"));
        var uncitableGraph = content("The AX120 pump graph also lists a seal.",
                Map.of("graphPath", "pump -> seal"));

        var result = service.promoteForPromptDetailed("AX120 pump rotor", List.of(),
                List.of(graph, vector, uncitableGraph), List.of(), QueryDomain.GENERAL, false);

        assertThat(result.status()).isEqualTo(RagEvidenceAttributionService.PromotionStatus.PROMOTED);
        assertThat(result.reason()).isEqualTo(RagEvidenceAttributionService.PromotionReason.PROMOTED);
        assertThat(result.vectorCandidateCount()).isEqualTo(3);
        assertThat(result.vectorCitableLocatorCount()).isEqualTo(2);
        assertThat(result.evidence()).extracting(RagEvidenceMetadata::kind).containsExactly("KG", "VECTOR");
        assertThat(result.evidence()).extracting(RagEvidenceMetadata::marker).containsExactly("V1", "V2");
        assertThat(TraceStore.get("rag.evidence.promotion.promotedCount")).isEqualTo(2);
    }

    @Test
    void deduplicatesExplicitMarkersByCanonicalLocatorAndPreservesFirstSeenOrder() {
        String firstUrl = "https://manual.example.org/pump%2frotor";
        String distinctUrl = "https://manual.example.org/pump/seal";
        String draft = "The rotor and seal can be serviced [W1][W2][W3].";

        String answer = service.appendFinalEvidenceAppendix(draft, List.of(
                web("W1", "Rotor manual", firstUrl), web("W2", "Same rotor", firstUrl.replace("%2f", "%2F")),
                web("W3", "Seal manual", distinctUrl), web("W4", "Uncited", "https://example.org/uncited")));

        assertThat(answer).startsWith(draft);
        assertThat(answer.substring(answer.indexOf("### Sources")).lines().skip(1).toList())
                .containsExactly("- [W1] Rotor manual - " + firstUrl, "- [W3] Seal manual - " + distinctUrl);
        assertThat(TraceStore.get("rag.evidence.appendix.count")).isEqualTo(2);
        assertThat(TraceStore.get("rag.evidence.appendix.dedupedCount")).isEqualTo(1);
        assertThat(TraceStore.get("rag.evidence.appendix.markerMismatch")).isNull();
    }

    @Test
    void keepsOneLocatorlessRowPerExplicitMarkerAndReportsOnlyGenuinelyMissingMarkers() {
        String answer = service.appendFinalEvidenceAppendix("Summary [W1][W2][W3].", List.of(
                web("W1", "First", null), web("W1", "Duplicate", null), web("W2", "Second", null)));

        assertThat(answer.substring(answer.indexOf("### Sources")).lines().skip(1).toList())
                .containsExactly("- [W1] First", "- [W2] Second");
        assertThat(TraceStore.get("rag.evidence.appendix.markerMismatch")).isEqualTo(true);
        assertThat(TraceStore.get("rag.evidence.appendix.requestedMarkerCount")).isEqualTo(3);
        assertThat(TraceStore.get("rag.evidence.appendix.matchedMarkerCount")).isEqualTo(2);
        assertThat(TraceStore.get("rag.evidence.appendix.dedupedCount")).isEqualTo(1);
    }

    private static Content content(String text, Map<String, Object> metadata) {
        return Content.from(TextSegment.from(text, Metadata.from(metadata)));
    }

    private static RagEvidenceMetadata web(String marker, String title, String url) {
        return new RagEvidenceMetadata(marker, "WEB", title, url, null, null, null, null, null, null);
    }
}
