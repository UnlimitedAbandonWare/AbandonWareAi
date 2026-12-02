package com.example.lms.agent.search;

import com.example.lms.agent.roster.ProductAgent.Citation;
import com.example.lms.learning.gemini.GeminiGateway;
import com.example.lms.learning.gemini.GeminiGateway.ProviderStatus;
import com.example.lms.learning.gemini.GeminiGateway.SearchExpansion;
import org.junit.jupiter.api.Test;
import org.springframework.mock.env.MockEnvironment;
import reactor.core.publisher.Mono;

import java.time.Duration;
import java.util.List;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.*;

class GeminiFlashSearchAugmenterTest {

    @Test
    void queryExpansionPreservesConstraintsAndFallsBackDeterministically() {
        var env = new MockEnvironment()
                .withProperty("gemini.search.augmentation.expansion-enabled", "true")
                .withProperty("gemini.gateway.models.search-expansion", "gemini-2.5-flash");
        var gateway = mock(GeminiGateway.class);
        when(gateway.expandSearchQueryOnce("spring boot 3.3 site:spring.io"))
                .thenReturn(Mono.just(new SearchExpansion(
                        "spring boot 3.3 site:spring.io official release notes",
                        new ProviderStatus("gemini", "search-expansion", "gemini-2.5-flash",
                                true, true, 1, 200, 12L, false, "allowed", "", ""))));

        var augmenter = new GeminiFlashSearchAugmenter(env);
        var expanded = augmenter.expandQuery("spring boot 3.3 site:spring.io", Duration.ofSeconds(4), gateway);
        assertTrue(expanded.expanded());
        assertEquals("gemini-2.5-flash", expanded.actualModel());
        assertTrue(expanded.query().contains("site:spring.io"));

        // Constraint-violating candidate must be rejected
        when(gateway.expandSearchQueryOnce("java 17 site:oracle.com"))
                .thenReturn(Mono.just(new SearchExpansion(
                        "java 17 release",
                        new ProviderStatus("gemini", "search-expansion", "gemini-2.5-flash",
                                true, true, 1, 200, 10L, false, "allowed", "", ""))));
        var rejected = augmenter.expandQuery("java 17 site:oracle.com", Duration.ofSeconds(4), gateway);
        assertFalse(rejected.expanded());
        assertEquals("expansion_constraint_rejected", rejected.fallbackReason());
    }

    @Test
    void deduplicatesCanonicalUrlsCrossChecksHostsAndDetectsConflicts() {
        var augmenter = new GeminiFlashSearchAugmenter(new MockEnvironment());
        var c1 = new Citation("Google Antigravity Terms", "https://www.antigravity.google/terms/?utm_source=test", "gemini");
        var c2 = new Citation("Google Antigravity Terms", "https://antigravity.google/terms", "brave");
        var c3 = new Citation("Official Gemini Grounding Docs", "https://ai.google.dev/gemini-api/docs/grounding", "brave");

        var result = augmenter.deduplicateAndCrossCheck(
                List.of(c1), List.of(c2, c3),
                List.of("https://antigravity.google/terms is available", "https://ai.google.dev/gemini-api/docs/grounding is supported"),
                "2026년 Antigravity 최신 정책 확인");

        assertEquals(2, result.citations().size());
        assertEquals(1, result.dedupedCount());
        assertEquals(2, result.crossCheckedCount());
        assertTrue(result.freshnessChecked());
        assertEquals("FRESH_VERIFIED", result.freshnessState());
        assertFalse(result.conflictDetected());
    }

    @Test
    void reexploreRespectsAuthAndRateLimitStops() {
        var augmenter = new GeminiFlashSearchAugmenter(new MockEnvironment());
        assertTrue(augmenter.shouldReexplore("최신 Java 17 릴리스", List.of(), "brave_empty", Duration.ofSeconds(4)));
        assertFalse(augmenter.shouldReexplore("최신 Java 17 릴리스", List.of(), "rate_limited", Duration.ofSeconds(4)));
        assertFalse(augmenter.shouldReexplore("최신 Java 17 릴리스", List.of(), "http_401", Duration.ofSeconds(4)));
        assertFalse(augmenter.shouldReexplore("최신 Java 17 릴리스", List.of(), "brave_empty", Duration.ofMillis(500)));
    }
}
