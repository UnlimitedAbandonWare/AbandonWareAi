package com.example.lms.search.provider;

import com.example.lms.api.ChatApiController;
import com.example.lms.dto.ChatRequestDto;
import com.example.lms.gptsearch.dto.SearchMode;
import com.example.lms.search.TraceStore;
import com.example.lms.service.NaverSearchService;
import com.example.lms.service.web.BraveSearchResult;
import com.example.lms.service.web.BraveSearchService;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.test.util.ReflectionTestUtils;

import java.time.Duration;
import java.util.List;
import java.util.concurrent.TimeUnit;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyBoolean;
import static org.mockito.ArgumentMatchers.anyInt;
import static org.mockito.ArgumentMatchers.anyLong;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;

class HybridWebSearchOsoDynamicGateTest {
    private static final String QUERY = "Atlas Telescope";
    private static final String LEGACY_ONE = "Atlas Telescope overview\nURL: https://example.org/overview";
    private static final String LEGACY_TWO = "Atlas Telescope specifications\nURL: https://example.net/specifications";
    private static final String LEGACY_THREE = "Atlas Telescope operations\nURL: https://example.com/operations";
    private static final String NATIVE_SOURCE = "Atlas Telescope native verification\nURL: https://example.net/native";

    private final NaverSearchService naver = mock(NaverSearchService.class);
    private final BraveSearchService brave = mock(BraveSearchService.class);
    private final ExaWebSearchService exa = mock(ExaWebSearchService.class);
    private final CodexWebSearchService codex = mock(CodexWebSearchService.class);
    private final HybridWebSearchProvider provider = new HybridWebSearchProvider(naver, brave);

    @BeforeEach
    void configureProvider() {
        TraceStore.clear();
        ReflectionTestUtils.setField(provider, "exaWebSearchService", exa);
        ReflectionTestUtils.setField(provider, "codexWebSearchService", codex);
        ReflectionTestUtils.setField(provider, "skipNaverIfBraveSufficient", true);
        TraceStore.putInternal("web.publicLight", true);
        when(naver.isEnabled()).thenReturn(true);
        when(brave.isEnabled()).thenReturn(true);
        when(brave.isCoolingDown()).thenReturn(false);
    }

    @AfterEach
    void clearRequest() {
        com.abandonware.ai.addons.budget.TimeBudgetContext.clear();
        TraceStore.clear();
    }

    @Test
    void xAwxCodexWebSearchHeaderModesAreNormalizedAndUserDisableWins() {
        var enabled = new ChatRequestDto();
        assertThat(controlFor(null, enabled)).isEqualTo("auto");
        assertThat(controlFor("auto", enabled)).isEqualTo("auto");
        assertThat(controlFor(" LIVE ", enabled)).isEqualTo("live");
        assertThat(controlFor("1", enabled)).isEqualTo("live");
        assertThat(controlFor("true", enabled)).isEqualTo("live");
        assertThat(controlFor("off", enabled)).isEqualTo("off");
        assertThat(controlFor("0", enabled)).isEqualTo("off");
        assertThat(controlFor("false", enabled)).isEqualTo("off");
        assertThat(controlFor("only", enabled)).isEqualTo("only");
        assertThat(controlFor("unexpected", enabled)).isEqualTo("auto");

        var disabledFlag = new ChatRequestDto();
        disabledFlag.setUseWebSearch(false);
        var disabledMode = new ChatRequestDto();
        disabledMode.setSearchMode(SearchMode.OFF);
        assertThat(controlFor("only", disabledFlag)).isEqualTo("off");
        assertThat(controlFor("live", disabledMode)).isEqualTo("off");
    }

    @Test
    void offKeepsLegacyWebRoutingAndNeverStartsOso() {
        TraceStore.putInternal("web.codex.control", "off");
        when(brave.searchWithMeta(QUERY, 3)).thenReturn(BraveSearchResult.ok(List.of(LEGACY_ONE), 0));

        assertThat(provider.search(QUERY, 3)).containsExactly(LEGACY_ONE);

        verify(brave).searchWithMeta(QUERY, 3);
        verifyNoInteractions(codex);
        assertThat(TraceStore.get("chat.subsystem.legacyWebState")).isEqualTo("VERIFIED_OK");
        assertThat(TraceStore.get("chat.subsystem.codexWebState")).isEqualTo("SKIPPED_BY_POLICY");
        assertThat(TraceStore.get("web.codex.invoked")).isEqualTo(false);
        assertThat(TraceStore.get("web.codex.mode")).isEqualTo("off");
    }

    @Test
    void autoLiteRagSkipsOsoWhenThreeLegacySourcesAreGrounded() {
        TraceStore.putInternal("web.codex.control", "auto");
        TraceStore.put("rag.dynamic.route", "LITE_RAG");
        List<String> baseline = sufficientLegacyBaseline();
        when(brave.searchWithMeta(QUERY, 3)).thenReturn(BraveSearchResult.ok(baseline, 0));

        assertThat(provider.search(QUERY, 3)).containsExactlyElementsOf(baseline);

        verify(brave).searchWithMeta(QUERY, 3);
        verify(codex, never()).search(anyString(), any(), anyInt(), anyLong(), anyBoolean());
        assertThat(TraceStore.get("chat.subsystem.legacyWebState")).isEqualTo("VERIFIED_OK");
        assertThat(TraceStore.get("chat.subsystem.codexWebState")).isEqualTo("SKIPPED_BY_POLICY");
        assertThat(TraceStore.get("web.codex.invoked")).isEqualTo(false);
        assertThat(TraceStore.get("web.codex.skipReason")).isEqualTo("lite_rag_sufficient_legacy");
    }

    @Test
    void autoUsesOsoWhenLegacyEvidenceIsUndersourced() {
        TraceStore.putInternal("web.codex.control", "auto");
        when(brave.searchWithMeta(QUERY, 3)).thenReturn(BraveSearchResult.ok(List.of(LEGACY_ONE), 0));
        long deadline = allowNativeSearch();
        when(codex.search(QUERY, List.of(LEGACY_ONE), 3, deadline, true)).thenReturn(nativeResult(NATIVE_SOURCE));

        assertThat(provider.search(QUERY, 3)).containsExactly(LEGACY_ONE, NATIVE_SOURCE);

        verify(brave).searchWithMeta(QUERY, 3);
        verify(codex).search(QUERY, List.of(LEGACY_ONE), 3, deadline, true);
        assertThat(TraceStore.get("chat.subsystem.legacyWebState")).isEqualTo("VERIFIED_OK");
        assertThat(TraceStore.get("chat.subsystem.codexWebState")).isEqualTo("VERIFIED_OK");
        assertThat(TraceStore.get("web.codex.mode")).isEqualTo("live");
    }

    @Test
    void liveKeepsLegacyLaneAndCrossChecksEvenGroundedCoverage() {
        TraceStore.putInternal("web.codex.control", "live");
        List<String> baseline = sufficientLegacyBaseline();
        when(brave.searchWithMeta(QUERY, 3)).thenReturn(BraveSearchResult.ok(baseline, 0));
        long deadline = allowNativeSearch();
        when(codex.search(QUERY, baseline, 3, deadline, true)).thenReturn(nativeResult(NATIVE_SOURCE));

        assertThat(provider.search(QUERY, 3))
                .containsExactly(LEGACY_ONE, NATIVE_SOURCE, LEGACY_TWO, LEGACY_THREE);

        verify(brave).searchWithMeta(QUERY, 3);
        verify(codex).search(QUERY, baseline, 3, deadline, true);
        assertThat(TraceStore.get("chat.subsystem.legacyWebState")).isEqualTo("VERIFIED_OK");
        assertThat(TraceStore.get("chat.subsystem.codexWebState")).isEqualTo("VERIFIED_OK");
        assertThat(TraceStore.get("web.codex.invoked")).isEqualTo(true);
        assertThat(TraceStore.get("web.codex.mode")).isEqualTo("live");
    }

    @Test
    void onlySkipsLegacyProvidersAndUsesOsoAlone() {
        TraceStore.putInternal("web.codex.control", "only");
        long deadline = allowNativeSearch();
        when(codex.search(QUERY, List.of(), 3, deadline, true)).thenReturn(nativeResult(NATIVE_SOURCE));

        assertThat(provider.search(QUERY, 3)).containsExactly(NATIVE_SOURCE);

        verify(codex).search(QUERY, List.of(), 3, deadline, true);
        verifyNoInteractions(naver, brave, exa);
        assertThat(TraceStore.get("web.codex.control")).isEqualTo("only");
        assertThat(TraceStore.get("chat.subsystem.legacyWebState")).isEqualTo("SKIPPED_BY_POLICY");
        assertThat(TraceStore.get("chat.subsystem.codexWebState")).isEqualTo("VERIFIED_OK");
        assertThat(TraceStore.get("web.codex.rescuedLegacyFailure")).isNotEqualTo(true);
    }

    @Test
    void osoSuccessDoesNotMaskLegacyFailureState() {
        TraceStore.putInternal("web.codex.control", "live");
        when(brave.searchWithMeta(QUERY, 3)).thenReturn(new BraveSearchResult(
                List.of(), BraveSearchResult.Status.HTTP_503, 503, 0, null, 0));
        var naverTrace = new NaverSearchService.SearchTrace();
        naverTrace.outcomeClass = "TIMEOUT_OR_BUDGET";
        when(naver.searchWithTraceSync(eq(QUERY), eq(3), any(Duration.class)))
                .thenReturn(new NaverSearchService.SearchResult(List.of(), naverTrace));
        when(exa.search(eq(QUERY), eq(3), eq(false), anyLong()))
                .thenReturn(new ExaWebSearchService.SearchResult(List.of(), "TRUE_ZERO", 200, 0, true, false));
        long deadline = allowNativeSearch();
        when(codex.search(QUERY, List.of(), 3, deadline, true)).thenReturn(nativeResult(NATIVE_SOURCE));

        assertThat(provider.search(QUERY, 3)).containsExactly(NATIVE_SOURCE);

        verify(brave).searchWithMeta(QUERY, 3);
        verify(naver).searchWithTraceSync(eq(QUERY), eq(3), any(Duration.class));
        verify(codex).search(QUERY, List.of(), 3, deadline, true);
        assertThat(TraceStore.get("chat.subsystem.legacyWebState")).isEqualTo("EXECUTION_FAILED");
        assertThat(TraceStore.get("chat.subsystem.codexWebState")).isEqualTo("VERIFIED_OK");
        assertThat(TraceStore.get("web.codex.rescuedLegacyFailure")).isEqualTo(true);
    }

    private static String controlFor(String header, ChatRequestDto dto) {
        var request = new MockHttpServletRequest();
        if (header != null) request.addHeader("X-Awx-Codex-Web-Search", header);
        return ReflectionTestUtils.invokeMethod(ChatApiController.class, "resolveCodexWebSearchControl", request, dto);
    }

    private static List<String> sufficientLegacyBaseline() {
        return List.of(LEGACY_ONE, LEGACY_TWO, LEGACY_THREE);
    }

    private long allowNativeSearch() {
        long deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(10);
        when(codex.deadline(anyString())).thenReturn(deadline);
        return deadline;
    }

    private static CodexWebSearchService.Attempt nativeResult(String snippet) {
        var result = new CodexWebSearchEvents.Result(List.of(snippet), 1, "ok", "", null, 0, null, null, null);
        return new CodexWebSearchService.Attempt(CodexWebSearchService.Mode.LIVE, result, 0,
                System.currentTimeMillis(), null, null);
    }
}
