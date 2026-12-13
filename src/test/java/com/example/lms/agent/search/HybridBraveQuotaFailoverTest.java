package com.example.lms.agent.search;

import ai.abandonware.nova.orch.web.brave.BraveRateLimitState;
import com.abandonware.ai.addons.budget.TimeBudget;
import com.abandonware.ai.addons.budget.TimeBudgetContext;
import com.example.lms.agent.roster.ProductAgent.AgentResult;
import com.example.lms.agent.roster.ProductAgent.Citation;
import com.example.lms.learning.gemini.GeminiGateway;
import com.example.lms.search.TraceStore;
import com.example.lms.search.provider.HybridWebSearchProvider;
import com.example.lms.service.NaverSearchService;
import com.example.lms.service.web.BraveSearchResult;
import com.example.lms.service.web.BraveSearchService;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.beans.factory.support.StaticListableBeanFactory;
import org.springframework.context.annotation.AnnotationConfigApplicationContext;
import org.springframework.mock.env.MockEnvironment;
import org.springframework.test.util.ReflectionTestUtils;

import java.nio.file.Path;
import java.time.Clock;
import java.time.Duration;
import java.util.List;
import java.util.Map;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

/** Offline Hybrid integration: real admission/metering, synthetic provider responses. */
class HybridBraveQuotaFailoverTest {
    private static final String QUERY = "synthetic official search";
    private static final String GENERATED = "GENERATED_ANSWER_MUST_NOT_ENTER_RAG";
    private static final String NAVER = "Naver evidence\nURL: https://example.org/naver";
    @TempDir Path state;

    @AfterEach void clearContexts() {
        TraceStore.clear();
        TimeBudgetContext.clear();
    }

    @ParameterizedTest
    @ValueSource(strings = {"quota", "lane", "first429", "legacyCooldown"})
    void braveLimitUsesSearchOnlyNaverWithoutBraveRetryOrGeminiDispatch(String mode) {
        try (var fixture = fixture(mode)) {
            assertEquals(List.of(NAVER), fixture.provider.search(QUERY, 3));
            verify(fixture.backends, never()).gemini(anyString(), anyString(), any(Duration.class));
            verify(fixture.brave, times(mode.equals("first429") ? 1 : 0)).searchWithMeta(QUERY, 3);
            verify(fixture.brave, times(mode.equals("first429") ? 1 : 0)).searchCacheOnly(QUERY, 3);
            verify(fixture.brave, never()).search(anyString(), anyInt());
            verify(fixture.naver).searchWithTraceSync(eq(QUERY), eq(3), any(Duration.class));
            verifyNoInteractions(fixture.cli);
        }
    }

    @Test void naverFallbackDoesNotDependOnGeminiAvailability() {
        try (var fixture = fixture("quota")) {
            doReturn(SearchFallbackChain.Answer.failed("rate_limited", true, true))
                    .when(fixture.backends).gemini(anyString(), anyString(), any(Duration.class));
            assertEquals(List.of(NAVER), fixture.provider.search(QUERY, 3));
            verify(fixture.naver).searchWithTraceSync(eq(QUERY), eq(3), any(Duration.class));
            verify(fixture.backends, never()).gemini(anyString(), anyString(), any(Duration.class));
            verify(fixture.brave, never()).searchWithMeta(anyString(), anyInt());
            verifyNoInteractions(fixture.cli);
        }
    }

    @Test void dailyCapDeniesGroundedDispatchAndRetainsNaverFallback() {
        try (var fixture = fixture("quota")) {
            fixture.env.withProperty("gemini.search.daily-krw-cap", "0");
            assertEquals(List.of(NAVER), fixture.provider.search(QUERY, 3));
            verify(fixture.backends, never()).gemini(anyString(), anyString(), any(Duration.class));
            verify(fixture.brave, never()).searchWithMeta(anyString(), anyInt());
            verifyNoInteractions(fixture.cli);
        }
    }

    @Test void privacyBlockPreventsEveryProviderDispatch() {
        try (var fixture = fixture("quota")) {
            ReflectionTestUtils.setField(fixture.provider, "blockWebSearch", true);
            assertTrue(fixture.provider.search(QUERY, 3).isEmpty());
            verify(fixture.backends, never()).gemini(anyString(), anyString(), any(Duration.class));
            verify(fixture.brave, never()).searchWithMeta(anyString(), anyInt());
            verify(fixture.naver, never()).searchWithTraceSync(anyString(), anyInt(), any(Duration.class));
        }
    }

    @Test void disabledGroundingRetainsNaverWithoutDispatchingGemini() {
        try (var fixture = fixture("quota")) {
            fixture.env.withProperty("gemini.search.enabled", "false");
            assertEquals(List.of(NAVER), fixture.provider.search(QUERY, 3));
            verify(fixture.backends, never()).gemini(anyString(), anyString(), any(Duration.class));
            verify(fixture.brave, never()).searchWithMeta(anyString(), anyInt());
        }
    }

    @Test void unobservedGroundingCannotPromoteCitationMetadataIntoEvidence() {
        try (var fixture = fixture("quota")) {
            doReturn(new SearchFallbackChain.Answer(new AgentResult("gemini-search", "OK", GENERATED,
                    List.of(new Citation("Unverified", "https://example.org/unverified", "gemini")),
                    "gemini", "fixture-pro", 0, "synthetic", Map.of("groundingObserved", false)),
                    new GeminiSearchSpendGovernor.Usage(10, 10, 0), true, false))
                    .when(fixture.backends).gemini(anyString(), anyString(), any(Duration.class));
            assertEquals(List.of(NAVER), fixture.provider.search(QUERY, 3));
            verify(fixture.backends, never()).gemini(anyString(), anyString(), any(Duration.class));
        }
    }

    @Test void exhaustedRequestBudgetPreventsGroundedDispatch() {
        try (var fixture = fixture("quota")) {
            TimeBudgetContext.set(new TimeBudget(0));
            assertTrue(fixture.provider.search(QUERY, 3).isEmpty());
            verify(fixture.backends, never()).gemini(anyString(), anyString(), any(Duration.class));
            verify(fixture.brave, never()).searchWithMeta(anyString(), anyInt());
            verify(fixture.naver, never()).searchWithTraceSync(anyString(), anyInt(), any(Duration.class));
        }
    }

    @ParameterizedTest
    @ValueSource(strings = {"healthy", "baseHealthy"})
    void healthyBraveResultDoesNotDispatchGroundedSearch(String mode) {
        try (var fixture = fixture(mode)) {
            assertEquals(List.of("Brave evidence"), fixture.provider.search(QUERY, 3));
            verify(fixture.brave, times(1)).searchWithMeta(QUERY, 3);
            verify(fixture.backends, never()).gemini(anyString(), anyString(), any(Duration.class));
            verify(fixture.naver, never()).searchWithTraceSync(anyString(), anyInt(), any(Duration.class));
        }
    }

    @Test void searchFallbackChainAllowsBraveBaseLaneWhenFreeQuotaIsExhausted() {
        try (var fixture = fixture("baseHealthy")) {
            when(fixture.brave.searchWithMeta(QUERY, 8))
                    .thenReturn(BraveSearchResult.ok(List.of("Brave base evidence\nURL: https://example.org/brave"), 0));
            assertEquals("", fixture.backends.braveSkipReason());
            assertFalse(fixture.backends.braveLimitActive());
            var answer = fixture.backends.brave(QUERY, Duration.ofSeconds(2));
            assertTrue(answer.result().ok());
            assertEquals("fallback_brave", answer.result().reasonCode());
            assertEquals(1, answer.result().citations().size());
            verify(fixture.brave, times(1)).searchWithMeta(QUERY, 8);
        }
    }

    private Fixture fixture(String mode) {
        var brave = mock(BraveSearchService.class);
        var naver = mock(NaverSearchService.class);
        var lanes = new BraveRateLimitState();
        var env = new MockEnvironment()
                .withProperty("gemini.search.enabled", "true")
                .withProperty("gemini.search.model", "fixture-pro")
                .withProperty("gemini.search.daily-krw-cap", "2000")
                .withProperty("gemini.search.pricing.input-usd-per-million", "1")
                .withProperty("gemini.search.pricing.output-usd-per-million", "1")
                .withProperty("gemini.search.pricing.thinking-usd-per-million", "1")
                .withProperty("gemini.search.pricing.usd-krw", "1000");
        when(brave.isEnabled()).thenReturn(true);
        boolean baseHealthy = mode.equals("baseHealthy");
        when(brave.isQuotaExhausted()).thenReturn(mode.equals("quota") || baseHealthy);
        when(brave.hasIndependentKeyLanes()).thenReturn(mode.equals("lane") || baseHealthy);
        when(brave.selectedKeyLane()).thenReturn(baseHealthy ? "base" : "free");
        when(brave.isCoolingDown()).thenReturn(mode.equals("legacyCooldown"));
        if (mode.equals("lane")) lanes.forLane("free").cooldownUntilEpochMs()
                .set(System.currentTimeMillis() + 60_000);
        when(brave.searchWithMeta(anyString(), anyInt())).thenReturn(mode.equals("healthy") || baseHealthy
                ? BraveSearchResult.ok(List.of("Brave evidence"), 0)
                : new BraveSearchResult(List.of(), BraveSearchResult.Status.HTTP_429, 429, 60_000, "synthetic", 0));
        when(naver.isEnabled()).thenReturn(true);
        when(naver.searchWithTraceSync(anyString(), anyInt(), any(Duration.class)))
                .thenReturn(new NaverSearchService.SearchResult(List.of(NAVER), new NaverSearchService.SearchTrace()));
        var beans = new StaticListableBeanFactory(Map.of("brave", brave, "naver", naver, "lanes", lanes));
        var backends = spy(new SearchFallbackChain.Backends(beans.getBeanProvider(GeminiGateway.class),
                beans.getBeanProvider(BraveSearchService.class), beans.getBeanProvider(NaverSearchService.class),
                beans.getBeanProvider(BraveRateLimitState.class), env));
        doReturn(true).when(backends).geminiReady(anyString());
        doReturn(new SearchFallbackChain.Answer(new AgentResult("gemini-search", "OK", GENERATED,
                List.of(new Citation("Official source", "https://example.org/grounded", "gemini")),
                "gemini", "fixture-pro", 0, "gemini_grounded", Map.of("groundingObserved", true)),
                new GeminiSearchSpendGovernor.Usage(10, 10, 0), true, false))
                .when(backends).gemini(anyString(), anyString(), any(Duration.class));
        var cli = mock(CliSearchBridge.class);
        var governor = new GeminiSearchSpendGovernor(env, Clock.systemUTC(), state.resolve(mode));
        var chain = new SearchFallbackChain(backends, cli, governor, env);
        var context = new AnnotationConfigApplicationContext();
        context.getBeanFactory().registerSingleton("braveSearchService", brave);
        context.getBeanFactory().registerSingleton("naverSearchService", naver);
        context.registerBean("searchIoExecutor", ExecutorService.class, () -> Executors.newSingleThreadExecutor(),
                definition -> definition.setDestroyMethodName("shutdownNow"));
        context.registerBean(SearchFallbackChain.class, () -> chain);
        context.registerBean(HybridWebSearchProvider.class);
        context.refresh();
        return new Fixture(context, context.getBean(HybridWebSearchProvider.class), backends, brave, naver, cli, env);
    }

    private record Fixture(AnnotationConfigApplicationContext context, HybridWebSearchProvider provider,
                           SearchFallbackChain.Backends backends, BraveSearchService brave,
                           NaverSearchService naver, CliSearchBridge cli, MockEnvironment env) implements AutoCloseable {
        @Override public void close() { context.close(); }
    }
}
