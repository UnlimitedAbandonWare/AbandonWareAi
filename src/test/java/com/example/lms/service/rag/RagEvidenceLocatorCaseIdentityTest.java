package com.example.lms.service.rag;

import com.example.lms.dto.RagEvidenceMetadata;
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
import static org.junit.jupiter.api.Assertions.assertTrue;

class RagEvidenceLocatorCaseIdentityTest {
    @AfterEach
    void clear() {
        TraceStore.clear();
        GuardContextHolder.clear();
    }

    @Test
    void pathAndDocumentIdCasePreserveDistinctCitableSources() {
        for (List<String> urls : List.of(
                List.of("https://example.test/Guide", "https://example.test/guide"),
                List.of("https://example.test/article?id=Alpha", "https://example.test/article?id=alpha"),
                List.of("https://example.test/article?ID=Alpha", "https://example.test/article?id=Alpha"))) {
            List<RagEvidenceMetadata> evidence = promote(urls, 2);
            assertEquals(2, evidence.size(), urls.toString());
            assertEquals(urls, evidence.stream().map(RagEvidenceMetadata::source).toList());
        }
    }

    @Test
    void canonicalDuplicatesCannotSatisfyTwoSourceMinimum() {
        for (List<String> urls : List.of(
                List.of("https://example.test/Guide", "https://example.test/Guide"),
                List.of("HTTPS://EXAMPLE.TEST/Guide", "https://example.test/Guide"),
                List.of("https://example.test/a%2Fb", "https://example.test/a%2fb"),
                List.of("https://example.test/Guide?utm_source=fixture", "https://example.test/Guide"),
                List.of("https://example.test/Guide#section", "https://example.test/Guide"))) {
            assertTrue(promote(urls, 2).isEmpty(), urls.toString());
        }
    }

    @Test
    void encodedSeparatorIsNotDecodedIntoAnotherDocumentPath() {
        List<String> urls = List.of("https://example.test/a%2Fb", "https://example.test/a/b");
        List<RagEvidenceMetadata> evidence = promote(urls, 2);
        assertEquals(2, evidence.size());
        assertEquals(urls, evidence.stream().map(RagEvidenceMetadata::source).toList());
    }

    @Test
    void keyNormalizationDoesNotRewritePublicEscapeSpelling() {
        List<String> urls = List.of("https://example.test/a%2Fb", "https://example.test/a%2fb");
        List<RagEvidenceMetadata> evidence = promote(urls, 1);
        assertEquals(urls, evidence.stream().map(RagEvidenceMetadata::source).toList());
    }

    private static List<RagEvidenceMetadata> promote(List<String> urls, int minimum) {
        GuardContext context = GuardContext.defaultContext();
        context.setMinCitations(minimum);
        GuardContextHolder.set(context);
        EvidenceGate coverage = new EvidenceGate(0, 0, 0, 0, false) {
            @Override
            public boolean hasSufficientCoverage(String question, List<String> rag, List<String> memory,
                    List<String> kb, boolean followUp, QueryDomain domain) {
                return true;
            }
        };
        List<Content> documents = urls.stream().map(url -> Content.from(TextSegment.from(
                "Synthetic document evidence", Metadata.from(Map.of("url", url))))).toList();
        return new RagEvidenceAttributionService(coverage, new CitationGate(), null)
                .promoteForPrompt("Compare the supplied synthetic documents", documents,
                        List.of(), List.of(), QueryDomain.GENERAL, false);
    }
}
