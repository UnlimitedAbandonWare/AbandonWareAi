package com.example.lms.search.provider;

import com.example.lms.search.TraceStore;
import com.example.lms.service.NaverSearchService;
import com.example.lms.service.web.BraveSearchResult;
import com.example.lms.service.web.BraveSearchService;
import java.time.Duration;
import java.util.List;
import java.util.concurrent.Executors;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

class HybridWebSearchProviderDynamicCostTest {
    private static final String QUERY = "circuit board cooling";
    private static final String PRIMARY = "Circuit board cooling uses a passive copper heat sink.\nURL: https://example.org/cooling";
    private static final String COPY = "Circuit board cooling uses a passive copper heat sink.\nURL: https://mirror.example.org/cooling";
    private static final String SECONDARY = "Circuit board cooling also uses fan ducts for continuous forced air.\nURL: https://example.net/air";
    private enum Route { LITE_RAG }

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @Test
    void positiveLocalAllowanceRequiresVerifiedStarterAccount() {
        var credentials = mock(com.example.lms.guard.ProviderCredentialResolver.class);
        var client = mock(java.net.http.HttpClient.class);
        var provider = new ExaWebSearchService(credentials, new com.fasterxml.jackson.databind.ObjectMapper(),
                10_000L, false, client, java.net.URI.create("https://example.org/search"), System::nanoTime);
        assertThat(provider.canStartLiteSearch(QUERY)).isFalse();
        verifyNoInteractions(credentials, client);
    }

    @Test
    void followsEnumRouteAndSuppressesAlternateEvenWithDualProviderDefault() {
        TraceStore.put("rag.dynamic.route", Route.LITE_RAG);
        var naver = mock(NaverSearchService.class);
        var brave = braveWith(PRIMARY, COPY);
        assertThat(search(naver, brave, 3)).containsExactly(PRIMARY);
        verify(naver, never()).searchWithTraceSync(anyString(), anyInt(), any(Duration.class));
        assertThat(TraceStore.getLong("rag.dynamic.dedupedCount")).isEqualTo(1);
        assertThat(TraceStore.get("rag.dynamic.duplicateSearchSuppressed")).isEqualTo(true);
    }

    @Test
    void canonicalAndSemanticCopiesCannotSatisfyLargerCitationFloor() {
        TraceStore.put("rag.dynamic.route", "LIGHT");
        var naver = mock(NaverSearchService.class);
        when(naver.isEnabled()).thenReturn(true);
        var trace = new NaverSearchService.SearchTrace();
        trace.outcomeClass = "NONE";
        when(naver.searchWithTraceSync(eq(QUERY), eq(4), any(Duration.class)))
                .thenReturn(new NaverSearchService.SearchResult(List.of(SECONDARY), trace));
        var brave = braveWith(PRIMARY, COPY, PRIMARY + "?utm_source=feed");
        assertThat(search(naver, brave, 4)).containsExactlyInAnyOrder(PRIMARY, SECONDARY);
        verify(naver, times(1)).searchWithTraceSync(eq(QUERY), eq(4), any(Duration.class));
        assertThat(TraceStore.getLong("rag.dynamic.dedupedCount")).isEqualTo(2);
        assertThat(TraceStore.get("rag.dynamic.duplicateSearchSuppressed")).isEqualTo(false);
    }

    @Test
    void disabledBraveSufficiencySwitchDoesNotSuppressSecondary() {
        TraceStore.put("rag.dynamic.route", Route.LITE_RAG);
        var naver = mock(NaverSearchService.class);
        when(naver.isEnabled()).thenReturn(true);
        var trace = new NaverSearchService.SearchTrace();
        trace.outcomeClass = "NONE";
        when(naver.searchWithTraceSync(eq(QUERY), eq(3), any(Duration.class)))
                .thenReturn(new NaverSearchService.SearchResult(List.of(SECONDARY), trace));
        var provider = provider(naver, braveWith(PRIMARY));
        ReflectionTestUtils.setField(provider, "skipNaverIfBraveSufficient", false);

        assertThat(search(provider, 3)).containsExactlyInAnyOrder(PRIMARY, SECONDARY);
        verify(naver, times(1)).searchWithTraceSync(eq(QUERY), eq(3), any(Duration.class));
        assertThat(TraceStore.get("rag.dynamic.duplicateSearchSuppressed")).isEqualTo(false);
    }

    @Test
    void degradedPrimaryCoverageDoesNotSuppressSecondary() {
        TraceStore.put("rag.dynamic.route", Route.LITE_RAG);
        var naver = mock(NaverSearchService.class);
        when(naver.isEnabled()).thenReturn(true);
        var trace = new NaverSearchService.SearchTrace();
        trace.outcomeClass = "NONE";
        when(naver.searchWithTraceSync(eq(QUERY), eq(3), any(Duration.class)))
                .thenReturn(new NaverSearchService.SearchResult(List.of(SECONDARY), trace));
        var brave = mock(BraveSearchService.class);
        when(brave.isEnabled()).thenReturn(true);
        when(brave.searchWithMeta(eq(QUERY), eq(3))).thenReturn(new BraveSearchResult(
                List.of(PRIMARY), BraveSearchResult.Status.HTTP_429, 429, 0, "synthetic", 1));
        var provider = provider(naver, brave);

        assertThat(search(provider, 3)).containsExactlyInAnyOrder(PRIMARY, SECONDARY);
        verify(naver, times(1)).searchWithTraceSync(eq(QUERY), eq(3), any(Duration.class));
        assertThat(TraceStore.get("rag.dynamic.duplicateSearchSuppressed")).isEqualTo(false);
    }

    @Test
    void naverPrimaryEscalatesWhileBelowSkipBraveThreshold() {
        TraceStore.put("rag.dynamic.route", "LIGHT");
        var naver = mock(NaverSearchService.class);
        when(naver.isEnabled()).thenReturn(true);
        var trace = new NaverSearchService.SearchTrace();
        trace.outcomeClass = "NONE";
        when(naver.searchWithTraceSync(eq(QUERY), eq(3), any(Duration.class)))
                .thenReturn(new NaverSearchService.SearchResult(List.of(PRIMARY), trace));
        var brave = braveWith(SECONDARY);
        var provider = provider(naver, brave);
        ReflectionTestUtils.setField(provider, "primary", "NAVER");
        ReflectionTestUtils.setField(provider, "skipBraveIfNaverMinResults", 2);

        assertThat(search(provider, 3)).containsExactlyInAnyOrder(PRIMARY, SECONDARY);
        verify(brave, times(1)).searchWithMeta(eq(QUERY), eq(3));
        assertThat(TraceStore.get("rag.dynamic.duplicateSearchSuppressed")).isEqualTo(false);
    }

    @Test
    void naverPrimaryAtSkipBraveThresholdSuppressesSecondary() {
        TraceStore.put("rag.dynamic.route", "LIGHT");
        var naver = mock(NaverSearchService.class);
        when(naver.isEnabled()).thenReturn(true);
        var trace = new NaverSearchService.SearchTrace();
        trace.outcomeClass = "NONE";
        String secondNaver = "Circuit board cooling needs clean airflow paths.\nURL: https://example.org/airflow";
        when(naver.searchWithTraceSync(eq(QUERY), eq(3), any(Duration.class)))
                .thenReturn(new NaverSearchService.SearchResult(List.of(PRIMARY, secondNaver), trace));
        var brave = braveWith(SECONDARY);
        var provider = provider(naver, brave);
        ReflectionTestUtils.setField(provider, "primary", "NAVER");
        ReflectionTestUtils.setField(provider, "skipBraveIfNaverMinResults", 2);

        assertThat(search(provider, 3)).containsExactlyInAnyOrder(PRIMARY, secondNaver);
        verify(brave, never()).searchWithMeta(anyString(), anyInt());
        assertThat(TraceStore.get("rag.dynamic.duplicateSearchSuppressed")).isEqualTo(true);
    }

    @Test
    void webSearchRagWithoutDeepDecisionDoesNotForceSecondary() {
        TraceStore.put("rag.dynamic.route", "WEB_SEARCH_RAG");
        TraceStore.putInternal("web.publicLight", true);
        var naver = mock(NaverSearchService.class);
        when(naver.isEnabled()).thenReturn(true);
        var provider = provider(naver, braveWith(PRIMARY));

        assertThat(search(provider, 3)).containsExactly(PRIMARY);
        verify(naver, never()).searchWithTraceSync(anyString(), anyInt(), any(Duration.class));
    }

    @Test
    void deepDecisionEscalatesEvenWhenPrimarySatisfiesCitationFloor() {
        TraceStore.put("rag.dynamic.route", "WEB_SEARCH_RAG");
        TraceStore.putInternal("web.publicLight", true);
        TraceStore.put("chat.search.autoDecision.depth", "DEEP");
        var naver = mock(NaverSearchService.class);
        when(naver.isEnabled()).thenReturn(true);
        var trace = new NaverSearchService.SearchTrace();
        trace.outcomeClass = "NONE";
        when(naver.searchWithTraceSync(eq(QUERY), eq(3), any(Duration.class)))
                .thenReturn(new NaverSearchService.SearchResult(List.of(SECONDARY), trace));
        var provider = provider(naver, braveWith(PRIMARY));

        assertThat(search(provider, 3)).containsExactlyInAnyOrder(PRIMARY, SECONDARY);
        verify(naver, times(1)).searchWithTraceSync(eq(QUERY), eq(3), any(Duration.class));
    }

    private static BraveSearchService braveWith(String... snippets) {
        var brave = mock(BraveSearchService.class);
        when(brave.isEnabled()).thenReturn(true);
        when(brave.searchWithMeta(eq(QUERY), anyInt())).thenReturn(BraveSearchResult.ok(List.of(snippets), 0));
        return brave;
    }

    private static HybridWebSearchProvider provider(NaverSearchService naver, BraveSearchService brave) {
        var provider = new HybridWebSearchProvider(naver, brave);
        ReflectionTestUtils.setField(provider, "primary", "BRAVE");
        ReflectionTestUtils.setField(provider, "alwaysSearchNaverBrave", true);
        ReflectionTestUtils.setField(provider, "skipNaverIfBraveSufficient", true);
        ReflectionTestUtils.setField(provider, "skipBraveIfNaverMinResults", 6);
        return provider;
    }

    private static List<String> search(NaverSearchService naver, BraveSearchService brave, int limit) {
        return search(provider(naver, brave), limit);
    }

    private static List<String> search(HybridWebSearchProvider provider, int limit) {
        var executor = Executors.newFixedThreadPool(2);
        try {
            ReflectionTestUtils.setField(provider, "searchIoExecutor", executor);
            return provider.searchWithTrace(QUERY, limit).snippets();
        } finally {
            executor.shutdownNow();
        }
    }
}
