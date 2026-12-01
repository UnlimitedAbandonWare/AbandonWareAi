package com.example.lms.search.provider;

import com.example.lms.learning.gemini.GeminiGateway;
import com.example.lms.search.TraceStore;
import com.example.lms.service.NaverSearchService;
import com.example.lms.service.guard.GuardContext;
import com.example.lms.service.guard.GuardContextHolder;
import com.example.lms.service.web.BraveSearchService;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;

import java.util.List;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

class HybridWebSearchAlwaysDualTest {

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
        GuardContextHolder.clear();
    }

    @Test
    void braveHitStillCallsNaverAndMergesDistinctResults() {
        var naver = usableNaver();
        var brave = usableBrave();
        var gateway = mock(GeminiGateway.class);
        when(brave.search(anyString(), eq(3))).thenReturn(List.of("brave-one", "shared-hit"));
        when(naver.searchSnippetsSync(anyString(), eq(3))).thenReturn(List.of("shared-hit", "naver-one"));

        assertEquals(List.of("brave-one", "shared-hit", "naver-one"),
                dualProvider(naver, brave, gateway).search("dual provider subject", 3));

        verify(brave, times(1)).searchWithMeta(anyString(), eq(3));
        verify(naver, times(1)).searchWithTraceSync(anyString(), eq(3),
                org.mockito.ArgumentMatchers.any(java.time.Duration.class));
        verify(gateway, never()).expandSearchQueryOnce(anyString());
        assertEquals("initial-hit", TraceStore.get("web.boundedRoute.terminalReason"));
        assertEquals(true, TraceStore.get("web.hybrid.dualProvider.active"));
    }

    @Test
    void braveHitKeepsBraveResultsWhenNaverFails() {
        var naver = usableNaver();
        var brave = usableBrave();
        when(brave.search(anyString(), eq(3))).thenReturn(List.of("brave-one", "brave-two"));
        var failure = new NaverSearchService.SearchTrace();
        ReflectionTestUtils.setField(failure, "outcomeClass", "PROVIDER_ERROR");
        org.mockito.Mockito.doReturn(new NaverSearchService.SearchResult(List.of(), failure))
                .when(naver).searchWithTraceSync(anyString(), eq(3),
                        org.mockito.ArgumentMatchers.any(java.time.Duration.class));

        assertEquals(List.of("brave-one", "brave-two"),
                dualProvider(naver, brave, null).search("dual provider subject", 3));
        verify(naver, times(1)).searchWithTraceSync(anyString(), eq(3),
                org.mockito.ArgumentMatchers.any(java.time.Duration.class));
        assertEquals("initial-hit", TraceStore.get("web.boundedRoute.terminalReason"));
    }

    @Test
    void braveHitKeepsBraveResultsWhenNaverIsDisabled() {
        var naver = usableNaver();
        var brave = usableBrave();
        when(brave.search(anyString(), eq(3))).thenReturn(List.of("brave-one"));
        when(naver.isEnabled()).thenReturn(false);

        assertEquals(List.of("brave-one"),
                dualProvider(naver, brave, null).search("dual provider subject", 3));
        verify(brave, times(1)).searchWithMeta(anyString(), eq(3));
        verify(naver, never()).searchWithTraceSync(anyString(),
                org.mockito.ArgumentMatchers.anyInt(),
                org.mockito.ArgumentMatchers.any(java.time.Duration.class));
        assertEquals("initial-hit", TraceStore.get("web.boundedRoute.terminalReason"));
    }

    @Test
    void flagOffKeepsBraveEarlyReturn() {
        var naver = usableNaver();
        var brave = usableBrave();
        when(brave.search(anyString(), eq(3))).thenReturn(List.of("brave-one"));
        var provider = new HybridWebSearchProvider(naver, brave);
        ReflectionTestUtils.setField(provider, "boundedFallbackEnabled", true);

        assertEquals(List.of("brave-one"), provider.search("dual provider subject", 3));
        verify(brave, times(1)).searchWithMeta(anyString(), eq(3));
        verify(naver, never()).searchWithTraceSync(anyString(),
                org.mockito.ArgumentMatchers.anyInt(),
                org.mockito.ArgumentMatchers.any(java.time.Duration.class));
        verify(naver, never()).searchSnippetsSync(anyString(),
                org.mockito.ArgumentMatchers.anyInt());
    }

    @Test
    void guardContextPlanOverrideEnablesDual() {
        var naver = usableNaver();
        var brave = usableBrave();
        when(brave.search(anyString(), eq(3))).thenReturn(List.of("brave-one"));
        when(naver.searchSnippetsSync(anyString(), eq(3))).thenReturn(List.of("naver-one"));
        var provider = new HybridWebSearchProvider(naver, brave);
        ReflectionTestUtils.setField(provider, "boundedFallbackEnabled", true);
        var context = new GuardContext();
        context.putPlanOverride("alwaysSearchNaverBrave", true);
        GuardContextHolder.set(context);

        assertEquals(List.of("brave-one", "naver-one"), provider.search("dual provider subject", 3));
        verify(naver, times(1)).searchWithTraceSync(anyString(), eq(3),
                org.mockito.ArgumentMatchers.any(java.time.Duration.class));
    }

    @Test
    void guardContextPlanOverrideDisablesDual() {
        var naver = usableNaver();
        var brave = usableBrave();
        when(brave.search(anyString(), eq(3))).thenReturn(List.of("brave-one"));
        when(naver.searchSnippetsSync(anyString(), eq(3))).thenReturn(List.of("naver-one"));
        var provider = dualProvider(naver, brave, null);
        var context = new GuardContext();
        context.putPlanOverride("alwaysSearchNaverBrave", false);
        GuardContextHolder.set(context);

        assertEquals(List.of("brave-one"), provider.search("dual provider subject", 3));
        verify(naver, never()).searchWithTraceSync(anyString(),
                org.mockito.ArgumentMatchers.anyInt(),
                org.mockito.ArgumentMatchers.any(java.time.Duration.class));
    }

    @Test
    void ownerOptOutWinsOverUnscopedProviderDefault() {
        var naver = usableNaver();
        var brave = usableBrave();
        when(brave.search(anyString(), eq(3))).thenReturn(List.of("brave-one"));
        when(naver.searchSnippetsSync(anyString(), eq(3))).thenReturn(List.of("naver-one"));
        var context = new GuardContext();
        context.setAlwaysSearchNaverBrave(false);
        GuardContextHolder.set(context);

        assertEquals(List.of("brave-one"), dualProvider(naver, brave, null).search("dual provider subject", 3));
        verify(naver, never()).searchWithTraceSync(anyString(),
                org.mockito.ArgumentMatchers.anyInt(),
                org.mockito.ArgumentMatchers.any(java.time.Duration.class));
    }

    @Test
    void ownerOptInEnablesDualWithUnscopedDefaultOff() {
        var naver = usableNaver();
        var brave = usableBrave();
        when(brave.search(anyString(), eq(3))).thenReturn(List.of("brave-one"));
        when(naver.searchSnippetsSync(anyString(), eq(3))).thenReturn(List.of("naver-one"));
        var provider = new HybridWebSearchProvider(naver, brave);
        ReflectionTestUtils.setField(provider, "boundedFallbackEnabled", true);
        var context = new GuardContext();
        context.setAlwaysSearchNaverBrave(true);
        GuardContextHolder.set(context);

        assertEquals(List.of("brave-one", "naver-one"), provider.search("dual provider subject", 3));
        verify(naver, times(1)).searchWithTraceSync(anyString(), eq(3),
                org.mockito.ArgumentMatchers.any(java.time.Duration.class));
    }

    @Test
    void conversateSingleCycleStaysSelectiveUnderDualFlag() {
        TraceStore.put("conversate.web.singleCycle", true);
        var naver = usableNaver();
        var brave = usableBrave();
        var gateway = mock(GeminiGateway.class);
        var hits = List.of("서울 지하철 이용 방법 안내", "서울 지하철 노선 이용 안내", "서울 지하철 승차권 안내");
        when(naver.searchSnippetsSync(anyString(), eq(3))).thenReturn(hits);

        assertEquals(hits, dualProvider(naver, brave, gateway).search("서울 지하철 이용 방법", 3));
        verify(brave, never()).searchWithMeta(anyString(), eq(3));
        verify(naver, times(1)).searchWithTraceSync(anyString(), eq(3),
                org.mockito.ArgumentMatchers.any(java.time.Duration.class));
        verify(gateway, never()).expandSearchQueryOnce(anyString());
    }

    @Test
    void braveEmptyThenNaverHitStillMergesWithoutDualHits() {
        var naver = usableNaver();
        var brave = usableBrave();
        when(brave.search(anyString(), eq(3))).thenReturn(List.of());
        when(naver.searchSnippetsSync(anyString(), eq(3))).thenReturn(List.of("naver-one"));

        assertEquals(List.of("naver-one"),
                dualProvider(naver, brave, null).search("dual provider subject", 3));
        verify(brave, times(1)).searchWithMeta(anyString(), eq(3));
        verify(naver, times(1)).searchWithTraceSync(anyString(), eq(3),
                org.mockito.ArgumentMatchers.any(java.time.Duration.class));
        assertEquals("initial-hit", TraceStore.get("web.boundedRoute.terminalReason"));
    }

    private static HybridWebSearchProvider dualProvider(
            NaverSearchService naver,
            BraveSearchService brave,
            GeminiGateway gateway) {
        HybridWebSearchProvider provider = new HybridWebSearchProvider(naver, brave);
        ReflectionTestUtils.setField(provider, "boundedFallbackEnabled", true);
        ReflectionTestUtils.setField(provider, "alwaysSearchNaverBrave", true);
        ReflectionTestUtils.setField(provider, "geminiGateway", gateway);
        return provider;
    }

    private static BraveSearchService usableBrave() {
        BraveSearchService brave = mock(BraveSearchService.class);
        when(brave.isEnabled()).thenReturn(true);
        when(brave.isCoolingDown()).thenReturn(false);
        when(brave.searchWithMeta(anyString(), org.mockito.ArgumentMatchers.anyInt())).thenAnswer(call ->
                com.example.lms.service.web.BraveSearchResult.ok(brave.search(call.getArgument(0), call.getArgument(1)), 0));
        return brave;
    }

    private static NaverSearchService usableNaver() {
        NaverSearchService naver = mock(NaverSearchService.class);
        when(naver.isEnabled()).thenReturn(true);
        when(naver.searchWithTraceSync(anyString(), org.mockito.ArgumentMatchers.anyInt(),
                org.mockito.ArgumentMatchers.any(java.time.Duration.class))).thenAnswer(call -> {
            List<String> snippets = naver.searchSnippetsSync(call.getArgument(0), call.getArgument(1));
            var trace = new NaverSearchService.SearchTrace();
            ReflectionTestUtils.setField(trace, "outcomeClass", snippets.isEmpty() ? "TRUE_ZERO" : "NONE");
            return new NaverSearchService.SearchResult(snippets, trace);
        });
        return naver;
    }
}
