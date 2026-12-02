package com.example.lms.agent.search;

import com.example.lms.agent.roster.ProductAgent.Citation;
import org.junit.jupiter.api.Test;

import java.util.List;

import static org.junit.jupiter.api.Assertions.*;

class SearchCitationPartitionTest {
    @Test void oneProviderAndRestrictedGeminiChunksStayOut() {
        var mixed = List.of(
                new Citation("RESTRICTED_CHUNK", "https://example.org/restricted", "gemini"),
                new Citation("Brave", "https://example.org/brave", "brave"),
                new Citation("Bad", "javascript:alert(1)", "brave"));
        assertTrue(SearchCitationPartition.admit("gemini", mixed, true).isEmpty());
        var brave = SearchCitationPartition.admit("brave", mixed, true);
        assertEquals(1, brave.size());
        assertEquals("https://example.org/brave", brave.get(0).url());
        assertTrue(SearchCitationPartition.admit(null, mixed, false).isEmpty());
    }
}
