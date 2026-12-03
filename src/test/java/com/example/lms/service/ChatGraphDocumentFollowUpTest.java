package com.example.lms.service;

import com.example.lms.dto.RagEvidenceMetadata;
import dev.langchain4j.data.document.Metadata;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.rag.content.Content;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

class ChatGraphDocumentFollowUpTest {
    @Test
    void onlyAnExplicitConversationDocumentWithAnAdmittedMatchingGraphPassageUsesFollowUpVerification() {
        String question = "What relationship does our conversation document establish between Lumen and RelayBoard? Cite the source.";
        var current = graphPassage(2);
        var provenance = RagEvidenceMetadata.AttachmentProvenance.from(current.textSegment().metadata().toMap());
        var match = new RagEvidenceMetadata("V1", "KG", provenance.filename(), null, null,
                null, null, 1, null, "unavailable", provenance);

        assertTrue(ChatWorkflow.isGraphDocumentFollowUp(question, List.of(match), List.of(current)));
        assertTrue(ChatWorkflow.isGraphDocumentFollowUp("이번 대화의 문서에서 두 장치의 관계를 알려줘.",
                List.of(match), List.of(current)));
        assertFalse(ChatWorkflow.isGraphDocumentFollowUp(question, List.of(), List.of(current)));
        assertFalse(ChatWorkflow.isGraphDocumentFollowUp(question, List.of(match), List.of(graphPassage(3))));
        assertFalse(ChatWorkflow.isGraphDocumentFollowUp("Search the web for Lumen and RelayBoard.",
                List.of(match), List.of(current)));
    }

    private static Content graphPassage(long revision) {
        var metadata = Metadata.from(Map.of("source", "attachment", "retrieval_source", "kg",
                "sourceId", "attachment:" + new UUID(0, 3), "sourceRevision", revision,
                "displayName", "board.md", "documentRole", "REFERENCE", "locator", "L1-1"));
        return Content.from(TextSegment.from("Lumen operates the RelayBoard test panel.", metadata));
    }
}
