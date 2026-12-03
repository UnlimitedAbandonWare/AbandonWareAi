package com.example.lms.agent.search;

import ai.abandonware.nova.orch.web.brave.BraveRateLimitState;
import com.abandonware.ai.addons.budget.TimeBudget;
import com.abandonware.ai.addons.budget.TimeBudgetContext;
import com.example.lms.agent.roster.ProductAgent.AgentRequest;
import com.example.lms.learning.gemini.GeminiGateway;
import com.example.lms.search.TraceStore;
import com.example.lms.service.NaverSearchService;
import com.example.lms.service.web.BraveSearchResult;
import com.example.lms.service.web.BraveSearchService;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.beans.factory.support.StaticListableBeanFactory;
import org.springframework.mock.env.MockEnvironment;

import java.nio.file.Path;
import java.time.Clock;
import java.time.Duration;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.CancellationException;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

/** Offline normalization/cancellation contract: real Backends methods, synthetic provider responses. */
class SearchFallbackChainNormalizationTest {
    private static final String QUERY = "synthetic normalization query";
    @TempDir Path spend;

    @AfterEach void clearThreadState() {
        TraceStore.clear();
        TimeBudgetContext.clear();
        Thread.interrupted();
    }

    @Test void braveDeclaredUrlSnippetNormalizesToSafeCitation() {
        String url = "https://openjdk.org/jeps/444";
        String snippet = "Title: OpenJDK JEP 444\nVirtual Threads final in Java 21.\nURL: " + url;
        var backends = realBackends(usableBrave(List.of(snippet)), null, env());

        var answer = backends.brave(QUERY, Duration.ofSeconds(5));

        assertSafePartial(answer, "brave", url);
        assertEquals("OpenJDK JEP 444", answer.result().citations().get(0).title());
        assertTrue(answer.result().text().contains("Virtual Threads final"));
    }

    @Test void naverDeclaredSourceSnippetNormalizesToSafeCitation() {
        String url = "https://example.org/naver/full/path";
        String snippet = "- <a href=\"" + url + "\" target=\"_blank\" rel=\"noopener\">"
                + "Naver Official Title</a>: Detailed evidence body";
        var backends = realBackends(null, naverReturning(List.of(snippet), "NONE"), env());

        var answer = backends.hybrid(QUERY, Duration.ofSeconds(5));

        assertSafePartial(answer, "naver", url);
        assertEquals("Naver Official Title", answer.result().citations().get(0).title());
        assertTrue(answer.result().text().contains("Detailed evidence body"));
    }

    @ParameterizedTest
    @ValueSource(strings = {"javascript:alert(1)", "ftp://example.org/file", "https://user:pw@example.org/path"})
    void braveRejectsUnsafeSchemesAndUserinfoUrls(String url) {
        String snippet = "Title: Unsafe\nEvidence body\nURL: " + url;
        var backends = realBackends(usableBrave(List.of(snippet)), null, env());

        assertRejected(backends.brave(QUERY, Duration.ofSeconds(5)), "brave");
    }

    @ParameterizedTest
    @ValueSource(strings = {"javascript:alert(1)", "ftp://example.org/file", "https://user:pw@example.org/path"})
    void naverRejectsUnsafeSchemesAndUserinfoUrls(String url) {
        String snippet = "- <a href=\"" + url + "\">Unsafe title</a>: detail";
        var backends = realBackends(null, naverReturning(List.of(snippet), "NONE"), env());

        assertRejected(backends.hybrid(QUERY, Duration.ofSeconds(5)), "naver");
    }

    @Test void arbitraryMidBodyUrlWithoutDeclaredSourceHeaderIsRejected() {
        String snippet = "Evidence body mentions https://example.org/path without a declared source locator";

        assertRejected(realBackends(usableBrave(List.of(snippet)), null, env())
                .brave(QUERY, Duration.ofSeconds(5)), "brave");
        assertRejected(realBackends(null, naverReturning(List.of(snippet), "NONE"), env())
                .hybrid(QUERY, Duration.ofSeconds(5)), "naver");
    }

    @ParameterizedTest
    @ValueSource(strings = {"RATE_LIMIT", "AUTH_OR_CONFIG", "TRUE_ZERO"})
    void naverTraceOutcomeClassSurvivesEmptyNormalization(String outcome) {
        var backends = realBackends(null, naverReturning(List.of(), outcome), env());

        var answer = backends.hybrid(QUERY, Duration.ofSeconds(5));

        assertFalse(answer.result().ok());
        assertEquals(outcome, answer.result().reasonCode());
    }

    @Test void threadInterruptDuringGeminiHaltsDownstreamFallbacks() {
        var rig = cancellationRig();
        doAnswer(call -> {
            Thread.currentThread().interrupt();
            return SearchFallbackChain.Answer.failed("provider_error", true, false);
        }).when(rig.backends).gemini(anyString(), anyString(), any(Duration.class));

        try {
            assertThrows(CancellationException.class, () -> rig.chain.search(request()));
        } finally {
            Thread.interrupted();
        }

        assertNoDownstreamFallbacks(rig);
    }

    @Test void budgetCancellationDuringGeminiHaltsDownstreamFallbacks() {
        var rig = cancellationRig();
        var budget = new TimeBudget(10_000);
        TimeBudgetContext.set(budget);
        doAnswer(call -> {
            budget.cancel();
            return SearchFallbackChain.Answer.failed("provider_error", true, false);
        }).when(rig.backends).gemini(anyString(), anyString(), any(Duration.class));

        try {
            assertThrows(CancellationException.class, () -> rig.chain.search(request()));
        } finally {
            TimeBudgetContext.clear();
        }

        assertNoDownstreamFallbacks(rig);
    }

    private static void assertSafePartial(SearchFallbackChain.Answer answer, String provider, String url) {
        assertNotNull(answer);
        assertTrue(answer.result().ok());
        assertEquals("PARTIAL", answer.result().status());
        assertEquals(provider, answer.result().provider());
        assertEquals("fallback_" + provider, answer.result().reasonCode());
        assertEquals(false, answer.result().trace().get("groundingObserved"));
        assertEquals(1, answer.result().citations().size());
        var citation = answer.result().citations().get(0);
        assertEquals(url, citation.url());
        assertNotNull(citation.title());
        assertFalse(citation.title().isBlank());
        assertEquals(provider, citation.source());
    }

    private static void assertRejected(SearchFallbackChain.Answer answer, String provider) {
        assertNotNull(answer);
        assertFalse(answer.result().ok());
        assertEquals(provider + "_empty", answer.result().reasonCode());
        assertTrue(answer.result().citations().isEmpty());
    }

    private void assertNoDownstreamFallbacks(Rig rig) {
        verify(rig.backends, times(1)).gemini(anyString(), anyString(), any(Duration.class));
        verify(rig.backends, never()).brave(anyString(), any(Duration.class));
        verify(rig.backends, never()).hybrid(anyString(), any(Duration.class));
        verify(rig.cli, never()).search(anyString(), anyString(), any(Duration.class));
    }

    private Rig cancellationRig() {
        var env = env();
        var backends = spy(realBackends(null, null, env));
        doReturn(true).when(backends).geminiReady(anyString());
        var cli = mock(CliSearchBridge.class);
        when(cli.enabled()).thenReturn(false);
        var governor = new GeminiSearchSpendGovernor(env, Clock.systemUTC(), spend.resolve("spend"));
        return new Rig(new SearchFallbackChain(backends, cli, governor, env), backends, cli);
    }

    private static SearchFallbackChain.Backends realBackends(
            BraveSearchService brave, NaverSearchService naver, MockEnvironment env) {
        var services = new LinkedHashMap<String, Object>();
        if (brave != null) services.put("brave", brave);
        if (naver != null) services.put("naver", naver);
        services.put("lanes", new BraveRateLimitState());
        var beans = new StaticListableBeanFactory(services);
        return new SearchFallbackChain.Backends(beans.getBeanProvider(GeminiGateway.class),
                beans.getBeanProvider(BraveSearchService.class), beans.getBeanProvider(NaverSearchService.class),
                beans.getBeanProvider(BraveRateLimitState.class), env);
    }

    private static BraveSearchService usableBrave(List<String> snippets) {
        var brave = mock(BraveSearchService.class);
        when(brave.isEnabled()).thenReturn(true);
        when(brave.isQuotaExhausted()).thenReturn(false);
        when(brave.hasIndependentKeyLanes()).thenReturn(false);
        when(brave.isCoolingDown()).thenReturn(false);
        when(brave.searchWithMeta(anyString(), eq(8))).thenReturn(BraveSearchResult.ok(snippets, 0));
        return brave;
    }

    private static NaverSearchService naverReturning(List<String> snippets, String outcome) {
        var naver = mock(NaverSearchService.class);
        var trace = new NaverSearchService.SearchTrace();
        trace.outcomeClass = outcome;
        when(naver.searchWithTraceSync(anyString(), eq(8), any(Duration.class)))
                .thenReturn(new NaverSearchService.SearchResult(snippets, trace));
        return naver;
    }

    private static MockEnvironment env() {
        return new MockEnvironment()
                .withProperty("gemini.search.model", "fixture-pro")
                .withProperty("gemini.search.free-tier", "true");
    }

    private static AgentRequest request() {
        return new AgentRequest(QUERY, List.of(), "fixture", "api", Duration.ofSeconds(20), Map.of());
    }

    private record Rig(SearchFallbackChain chain, SearchFallbackChain.Backends backends, CliSearchBridge cli) {}
}
