package com.example.lms.prompt;

import com.example.lms.dto.RagEvidenceMetadata;
import com.example.lms.search.TraceStore;
import dev.langchain4j.data.document.Document;
import dev.langchain4j.data.document.Metadata;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * Public-builder contract: source ranks survive render-time XML normalization.
 */
class StandardPromptBuilderLocalDocumentMarkerContractTest {
    private final StandardPromptBuilder builder = new StandardPromptBuilder();

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @Test
    void ordinaryDocumentsRetainTheirOwnMarkersAndSources() {
        String prompt = render(List.of(doc("BODY_A", "a"), doc("BODY_B", "b")),
                List.of(evidence(1, "a"), evidence(2, "b")));

        assertTrue(localSection(prompt).contains("[D1] BODY_A"));
        assertTrue(localSection(prompt).contains("[D2] BODY_B"));
        assertTrue(prompt.contains("[D1] kind=LOCAL_DOC; source=https://example.test/a"));
        assertTrue(prompt.contains("[D2] kind=LOCAL_DOC; source=https://example.test/b"));
        assertEquals(2, TraceStore.get("prompt.localDocsRenderedCount"));
        assertEquals(12, TraceStore.get("prompt.localDocsRenderedChars"));
    }

    @Test
    void xmlOnlyFirstDocumentDoesNotDonateItsMarkerToTheNextSource() {
        String prompt = render(List.of(xml("xml"), doc("BODY_B", "b")),
                List.of(evidence(1, "xml"), evidence(2, "b")));

        assertTrue(localSection(prompt).contains("[D2] BODY_B"));
        assertFalse(localSection(prompt).contains("[D1]"));
        assertTrue(prompt.contains("[D1] kind=LOCAL_DOC; source=https://example.test/xml"));
        assertTrue(prompt.contains("[D2] kind=LOCAL_DOC; source=https://example.test/b"));
        assertEquals(1, TraceStore.get("prompt.localDocsRenderedCount"));
        assertEquals(6, TraceStore.get("prompt.localDocsRenderedChars"));
    }

    @Test
    void xmlOnlyMiddleAndRepeatedDocumentsPreserveLaterSourceRanks() {
        String prompt = render(
                List.of(doc("BODY_A", "a"), xml("xml1"), xml("xml2"), doc("BODY_B", "b")),
                List.of(evidence(1, "a"), evidence(2, "xml1"), evidence(3, "xml2"), evidence(4, "b")));

        assertTrue(localSection(prompt).contains("[D1] BODY_A"));
        assertTrue(localSection(prompt).contains("[D4] BODY_B"));
        assertFalse(localSection(prompt).contains("[D2]"));
        assertFalse(localSection(prompt).contains("[D3]"));
        assertEquals(2, TraceStore.get("prompt.localDocsRenderedCount"));
        assertEquals(12, TraceStore.get("prompt.localDocsRenderedChars"));
    }

    @Test
    void nullDocumentDoesNotConsumeTheAttributionRank() {
        List<Document> documents = new ArrayList<>();
        documents.add(null);
        documents.add(doc("BODY_B", "b"));
        String prompt = render(documents, List.of(evidence(1, "b")));

        assertTrue(localSection(prompt).contains("[D1] BODY_B"));
        assertFalse(localSection(prompt).contains("[D2]"));
        assertEquals(1, TraceStore.get("prompt.localDocsRenderedCount"));
    }

    @Test
    void filteredMetadataDoesNotRenumberAStillRenderableDocument() {
        String prompt = render(List.of(xml("xml"), doc("BODY_B", "b")), List.of(evidence(2, "b")));

        assertTrue(localSection(prompt).contains("[D2] BODY_B"));
        assertFalse(prompt.contains("[D1]"));
        assertTrue(prompt.contains("[D2] kind=LOCAL_DOC; source=https://example.test/b"));
        assertEquals(1, TraceStore.get("prompt.localDocsRenderedCount"));
    }

    @Test
    void absentPublicMetadataDoesNotChangeDocumentRanks() {
        String prompt = render(List.of(xml("xml"), doc("BODY_B", "b")), List.of());

        assertTrue(localSection(prompt).contains("[D2] BODY_B"));
        assertFalse(localSection(prompt).contains("[D1]"));
        assertEquals(1, TraceStore.get("prompt.localDocsRenderedCount"));
    }

    @Test
    void skippedXmlConsumesNoCharacterBudgetOrRenderedCount() {
        List<Document> documents = new ArrayList<>();
        List<RagEvidenceMetadata> evidence = new ArrayList<>();
        documents.add(xml("xml"));
        evidence.add(evidence(1, "xml"));
        for (int i = 0; i < 5; i++) {
            documents.add(doc(String.valueOf((char) ('A' + i)).repeat(5_000), "long" + i));
            evidence.add(evidence(i + 2, "long" + i));
        }
        String prompt = render(documents, evidence);
        String local = localSection(prompt);

        for (int i = 0; i < 4; i++) {
            assertTrue(local.contains("[D" + (i + 2) + "] "
                    + StandardPromptBuilder.truncate(String.valueOf((char) ('A' + i)).repeat(5_000), 4_000)));
        }
        assertFalse(local.contains("[D1]"));
        assertFalse(local.contains("[D6]"));
        assertEquals(4, TraceStore.get("prompt.localDocsRenderedCount"));
        assertEquals(16_000, TraceStore.get("prompt.localDocsRenderedChars"));
    }

    @Test
    void xmlOnlyDocumentsDoNotBecomeRenderedEvidence() {
        String prompt = render(List.of(xml("xml1"), xml("xml2")),
                List.of(evidence(1, "xml1"), evidence(2, "xml2")));

        assertFalse(prompt.contains("### LOCAL DOCUMENTS"));
        assertEquals(0, TraceStore.get("prompt.localDocsRenderedCount"));
        assertEquals(0, TraceStore.get("prompt.localDocsRenderedChars"));
    }

    private String render(List<Document> documents, List<RagEvidenceMetadata> evidence) {
        TraceStore.clear();
        return builder.build(PromptContext.builder()
                .userQuery("Summarize the supplied synthetic documents.")
                .localDocs(documents)
                .evidence(evidence)
                .build());
    }

    private static Document xml(String source) {
        return doc("<xml></xml>", source);
    }

    private static Document doc(String text, String source) {
        return Document.from(text, Metadata.from(Map.of("url", "https://example.test/" + source)));
    }

    private static RagEvidenceMetadata evidence(int rank, String source) {
        return new RagEvidenceMetadata("D" + rank, "LOCAL_DOC", null,
                "https://example.test/" + source, null, null, null, rank, null, null);
    }

    private static String localSection(String prompt) {
        int start = prompt.indexOf("### LOCAL DOCUMENTS\n");
        if (start < 0) {
            return "";
        }
        int end = prompt.indexOf("\n### ", start + 1);
        return end < 0 ? prompt.substring(start) : prompt.substring(start, end);
    }
}
