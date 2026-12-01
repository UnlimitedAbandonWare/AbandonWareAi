package com.example.lms.search;

import com.example.lms.infra.resilience.NightmareBreaker;
import com.example.lms.infra.resilience.NightmareKeys;
import com.example.lms.search.provider.HybridWebSearchProvider;
import com.example.lms.service.NaverSearchService;
import com.example.lms.service.web.BraveSearchResult;
import com.example.lms.service.web.BraveSearchService;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;

import java.time.Duration;
import java.util.List;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.when;

class HybridWebSearchRetentionFocusedTest {
    private static final String QUERY = "synthetic primary evidence";
    private static final int TOP_K = 3;
    private static final List<String> BRAVE_HITS = List.of("primary snippet one", "primary snippet two");

    private BraveSearchService brave;
    private NaverSearchService naver;
    private HybridWebSearchProvider provider;

    @BeforeEach
    void setUp() {
        TraceStore.clear();
        brave = mock(BraveSearchService.class);
        naver = mock(NaverSearchService.class);
        when(brave.isEnabled()).thenReturn(true);
        when(naver.isEnabled()).thenReturn(true);
        provider = new HybridWebSearchProvider(naver, brave);
        ReflectionTestUtils.setField(provider, "primary", "BRAVE");
        ReflectionTestUtils.setField(provider, "boundedFallbackEnabled", true);
        ReflectionTestUtils.setField(provider, "alwaysSearchNaverBrave", true);
    }

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @Test
    void retainsBraveHitsWhenNaverThrows() {
        stubBrave(BRAVE_HITS);
        when(naver.searchWithTraceSync(eq(QUERY), eq(TOP_K), any(Duration.class)))
                .thenThrow(new IllegalStateException("synthetic provider failure"));

        assertEquals(BRAVE_HITS, provider.search(QUERY, TOP_K));
        verify(naver).searchWithTraceSync(eq(QUERY), eq(TOP_K), any(Duration.class));
    }

    @Test
    void retainsBraveHitsWhenNaverReportsTimeout() {
        stubBrave(BRAVE_HITS);
        stubEmptyNaver("TIMEOUT_OR_BUDGET");

        assertEquals(BRAVE_HITS, provider.search(QUERY, TOP_K));
        verify(naver).searchWithTraceSync(eq(QUERY), eq(TOP_K), any(Duration.class));
    }

    @Test
    void retainsBraveHitsWhenNaverBreakerIsOpen() {
        stubBrave(BRAVE_HITS);
        NightmareBreaker breaker = mock(NightmareBreaker.class);
        when(breaker.isOpen(NightmareKeys.WEBSEARCH_NAVER)).thenReturn(true);
        ReflectionTestUtils.setField(provider, "nightmareBreaker", breaker);

        assertEquals(BRAVE_HITS, provider.search(QUERY, TOP_K));
        verify(naver, never()).searchWithTraceSync(eq(QUERY), eq(TOP_K), any(Duration.class));
    }

    @Test
    void returnsEmptyWhenBraveIsEmptyAndNaverFails() {
        stubBrave(List.of());
        when(naver.searchWithTraceSync(eq(QUERY), eq(TOP_K), any(Duration.class)))
                .thenThrow(new IllegalStateException("synthetic provider failure"));

        assertEquals(List.of(), provider.search(QUERY, TOP_K));
        verify(naver).searchWithTraceSync(eq(QUERY), eq(TOP_K), any(Duration.class));
    }

    private void stubBrave(List<String> hits) {
        when(brave.searchWithMeta(QUERY, TOP_K)).thenReturn(BraveSearchResult.ok(hits, 0));
    }

    private void stubEmptyNaver(String outcome) {
        var trace = new NaverSearchService.SearchTrace();
        trace.outcomeClass = outcome;
        when(naver.searchWithTraceSync(eq(QUERY), eq(TOP_K), any(Duration.class)))
                .thenReturn(new NaverSearchService.SearchResult(List.of(), trace));
    }
}
