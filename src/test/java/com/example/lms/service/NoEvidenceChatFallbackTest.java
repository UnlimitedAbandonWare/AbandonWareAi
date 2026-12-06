package com.example.lms.service;

import com.example.lms.dto.RagEvidenceMetadata;
import com.example.lms.search.TraceStore;
import dev.langchain4j.data.document.Metadata;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.rag.content.Content;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;

import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

class NoEvidenceChatFallbackTest {

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @Test
    void rejectsThirdPartyClaimWhenGenericOfficialSourcesOnlyIsDemanded() {
        String thirdPartyUrl = "https://thirdparty-blog.example.org/examplekit-release";
        var thirdPartyDoc = Content.from(TextSegment.from(
                "The latest stable version of ExampleKit is 8.9.1.",
                Metadata.from("url", thirdPartyUrl)));
        var thirdPartyMeta = new RagEvidenceMetadata(
                "W1", "WEB", "ThirdParty", thirdPartyUrl, null, null, null, 1, null, null);

        var rejected = NoEvidenceChatFallback.orEvidenceFallback(
                "What is the latest stable version of ExampleKit today? Official sources only.",
                "model", true, List.of(thirdPartyDoc), List.of(), List.of(),
                "8.9.1", List.of(thirdPartyMeta));

        assertFalse(rejected.content().contains("8.9.1"));
        assertTrue(rejected.evidenceMetadata().isEmpty());
        assertEquals(Boolean.TRUE, TraceStore.get("chat.llmFallback.evidenceNeeded"));

        String officialUrl = "https://examplekit.dev/releases";
        var officialDoc = Content.from(TextSegment.from(
                "The latest stable version of ExampleKit is 2.4.1.",
                Metadata.from("url", officialUrl)));
        var officialMeta = new RagEvidenceMetadata(
                "W1", "WEB", "Official", officialUrl, null, null, null, 1, null, null);

        var accepted = NoEvidenceChatFallback.orEvidenceFallback(
                "What is the latest stable version of ExampleKit today? Official sources only.",
                "model", true, List.of(officialDoc), List.of(), List.of(),
                "", List.of(officialMeta));

        assertTrue(accepted.content().contains("2.4.1"));
        assertEquals(List.of(officialMeta), accepted.evidenceMetadata());
    }

    @Test
    void rejectsArchivedOrStaleReleaseEvenFromOfficialHost() {
        String officialUrl = "https://examplekit.dev/releases";
        var archivedDoc = Content.from(TextSegment.from(
                "Archived in 2020. The latest stable version of ExampleKit is 2.1.0.",
                Metadata.from(Map.of("url", officialUrl, "archived", "true", "publishedAt", "2020-05-01"))));
        var meta = new RagEvidenceMetadata(
                "W1", "WEB", "Archived", officialUrl, null, null, null, 1, null, null);

        var result = NoEvidenceChatFallback.orEvidenceFallback(
                "What is the latest stable version of ExampleKit today?",
                "model", true, List.of(archivedDoc), List.of(), List.of(),
                "2.1.0", List.of(meta));

        assertTrue(result.content().contains("couldn't verify the current release"));
        assertFalse(result.content().contains("2.1.0"));
        assertTrue(result.evidenceMetadata().isEmpty());
        assertEquals("current_release_unconfirmed", TraceStore.get("chat.llmFallback.mode"));
    }
}
