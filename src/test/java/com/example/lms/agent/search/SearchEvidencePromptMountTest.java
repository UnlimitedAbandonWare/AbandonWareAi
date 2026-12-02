package com.example.lms.agent.search;

import com.example.lms.agent.roster.ProductAgent.Citation;
import org.junit.jupiter.api.Test;

import java.util.List;

import static org.junit.jupiter.api.Assertions.*;

class SearchEvidencePromptMountTest {
    @Test void mountsOneProviderAndDropsRestrictedChunks() {
        var mixed = List.of(
                new Citation("RESTRICTED_CHUNK", "https://example.org/restricted", "gemini"),
                new Citation("Brave evidence", "https://example.org/brave", "brave"));
        String gemini = SearchEvidencePromptMount.mount("gemini", "일반 추론", mixed, true);
        assertEquals("일반 추론", gemini);
        assertFalse(gemini.contains("RESTRICTED_CHUNK"));
        String brave = SearchEvidencePromptMount.mount("brave", "일반 추론", mixed, true);
        assertTrue(brave.contains("일반 추론"));
        assertTrue(brave.contains("https://example.org/brave"));
        assertFalse(brave.contains("RESTRICTED_CHUNK"));
        assertFalse(brave.contains("example.org/restricted"));
    }
}
