package com.example.lms.agent.search;

import ai.abandonware.nova.orch.web.brave.BraveRateLimitState;
import com.example.lms.agent.roster.ProductAgent.AgentRequest;
import com.example.lms.agent.roster.ProductAgent.AgentResult;
import com.example.lms.agent.roster.ProductAgent.Citation;
import com.example.lms.learning.gemini.GeminiGateway;
import com.example.lms.service.NaverSearchService;
import com.example.lms.service.web.BraveSearchService;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.beans.factory.support.StaticListableBeanFactory;
import org.springframework.mock.env.MockEnvironment;

import java.nio.file.Path;
import java.time.Clock;
import java.time.Duration;
import java.util.List;
import java.util.Map;
import java.util.concurrent.atomic.AtomicInteger;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

/** Fake cards only. No public flag, no 18180, no live provider. */
class SearchHandoffScenariosTest {
    @TempDir Path spend;

    @ParameterizedTest
    @ValueSource(strings = {"rate_limited", "quota_exceeded"})
    void quotaHandsOffToOneLiveGrokCard(String geminiReason) {
        var card = card(cited("grok", "grok_ok"));
        var rig = rig(card);
        doReturn(SearchFallbackChain.Answer.failed(geminiReason, true, true))
                .when(rig.backends).gemini(anyString(), anyString(), any(Duration.class));
        AgentResult result = rig.chain.search(request());
        assertEquals("PARTIAL", result.status());
        assertEquals("grok", result.provider());
        assertEquals(1, card.calls.get());
        verify(rig.backends, times(1)).gemini(anyString(), anyString(), any(Duration.class));
        verify(rig.backends, never()).brave(anyString(), any(Duration.class));
        verify(rig.cli, never()).search(anyString(), anyString(), any(Duration.class));
    }

    @Test void quotaWithoutAdapterUsesIndependentTier() {
        var rig = rig(null);
        doReturn(SearchFallbackChain.Answer.failed("rate_limited", true, true))
                .when(rig.backends).gemini(anyString(), anyString(), any(Duration.class));
        AgentResult result = rig.chain.search(request());
        assertEquals("brave", result.provider());
        Map<String, Object> grok = stage(result, "grok");
        assertEquals("grok_public_disabled", grok.get("reasonCode"));
        assertEquals(false, grok.get("attempted"));
        assertEquals("independent", grok.get("handoffTo"));
        assertEquals("gemini", grok.get("handoffFrom"));
    }

    @Test void unprovenFlagDoesNotCallGrok() {
        var bridge = spy(new GrokCliSearchBridge(new MockEnvironment().withProperty(GrokCliSearchBridge.FLAG, "true")));
        var rig = rig(bridge);
        doReturn(SearchFallbackChain.Answer.failed("quota_exceeded", true, true))
                .when(rig.backends).gemini(anyString(), anyString(), any(Duration.class));
        AgentResult result = rig.chain.search(request());
        assertEquals("brave", result.provider());
        assertEquals("independent", stage(result, "grok").get("handoffTo"));
        assertFalse(bridge.processStarted());
        verify(bridge, never()).search(anyString(), any(Duration.class));
    }

    @ParameterizedTest
    @ValueSource(strings = {"provider_unauthorized", "provider_not_configured"})
    void geminiAuthSkipsGrok(String reason) {
        var card = card(cited("grok", "grok_ok"));
        var rig = rig(card);
        doReturn(SearchFallbackChain.Answer.failed(reason, true, true))
                .when(rig.backends).gemini(anyString(), anyString(), any(Duration.class));
        AgentResult result = rig.chain.search(request());
        assertEquals(0, card.calls.get());
        assertEquals("brave", result.provider());
        assertTrue(stages(result).stream().noneMatch(row -> "grok".equals(row.get("stage"))));
        verify(rig.backends, times(1)).gemini(anyString(), anyString(), any(Duration.class));
    }

    @ParameterizedTest
    @ValueSource(strings = {"rate_limited", "grok_unauthorized", "grok_entitlement_expired", "grok_timeout", "grok_empty"})
    void grokFailureFallsThroughOnce(String grokReason) {
        var card = card(SearchFallbackChain.Answer.failed(grokReason, true, true));
        var rig = rig(card);
        doReturn(SearchFallbackChain.Answer.failed("rate_limited", true, true))
                .when(rig.backends).gemini(anyString(), anyString(), any(Duration.class));
        AgentResult result = rig.chain.search(request());
        assertEquals(1, card.calls.get());
        assertEquals("brave", result.provider());
        verify(rig.backends, times(1)).gemini(anyString(), anyString(), any(Duration.class));
        verify(rig.cli, never()).search(anyString(), anyString(), any(Duration.class));
    }

    @Test void groundingRestrictionMakesZeroGrokCalls() {
        var card = card(cited("grok", "grok_ok"));
        var rig = rig(card);
        doReturn(SearchFallbackChain.Answer.failed("gemini_grounding_missing", true, false))
                .when(rig.backends).gemini(anyString(), anyString(), any(Duration.class));
        AgentResult result = rig.chain.search(request());
        assertEquals(0, card.calls.get());
        assertEquals("brave", result.provider());
        assertEquals(true, stage(result, "grounding-isolated").get("groundingIsolated"));
        assertFalse(result.text().contains("RESTRICTED"));
        assertTrue(result.citations().stream().noneMatch(citation -> "gemini".equals(citation.source())));
    }

    @Test void bothProvidersDownKeepTheGeminiReason() {
        var card = card(SearchFallbackChain.Answer.failed("grok_entitlement_expired", true, true));
        var rig = rig(card);
        doReturn(SearchFallbackChain.Answer.failed("rate_limited", true, true))
                .when(rig.backends).gemini(anyString(), anyString(), any(Duration.class));
        doReturn(SearchFallbackChain.Answer.failed("brave_empty", true, false))
                .when(rig.backends).brave(anyString(), any(Duration.class));
        doReturn(SearchFallbackChain.Answer.failed("naver_empty", true, false))
                .when(rig.backends).hybrid(anyString(), any(Duration.class));
        AgentResult result = rig.chain.search(request());
        assertEquals("FAILED", result.status());
        assertEquals("rate_limited", result.reasonCode());
        assertEquals(1, card.calls.get());
        verify(rig.cli, never()).search(anyString(), anyString(), any(Duration.class));
    }

    @Test void laterRequestRecoversToHealthyGemini() {
        var card = card(SearchFallbackChain.Answer.failed("rate_limited", true, true));
        var rig = rig(card);
        doReturn(SearchFallbackChain.Answer.failed("rate_limited", true, true)).doReturn(healthy())
                .when(rig.backends).gemini(anyString(), anyString(), any(Duration.class));
        AgentResult first = rig.chain.search(request());
        AgentResult second = rig.chain.search(request());
        assertEquals("brave", first.provider());
        assertEquals("OK", second.status());
        assertEquals("gemini", second.provider());
        assertEquals(1, card.calls.get());
    }

    @Test void healthyGeminiNeverCallsGrok() {
        var card = card(cited("grok", "grok_ok"));
        var rig = rig(card);
        doReturn(healthy()).when(rig.backends).gemini(anyString(), anyString(), any(Duration.class));
        AgentResult result = rig.chain.search(request());
        assertEquals("OK", result.status());
        assertEquals("gemini", result.provider());
        assertEquals(0, card.calls.get());
        assertTrue(stages(result).stream().noneMatch(row -> "grok".equals(row.get("stage"))));
    }

    private Rig rig(GrokCliSearchBridge grok) {
        var env = new MockEnvironment()
                .withProperty("gemini.search.model", "fixture-pro")
                .withProperty("gemini.search.daily-krw-cap", "2000")
                .withProperty("gemini.search.pricing.input-usd-per-million", "1")
                .withProperty("gemini.search.pricing.output-usd-per-million", "1")
                .withProperty("gemini.search.pricing.thinking-usd-per-million", "1")
                .withProperty("gemini.search.pricing.usd-krw", "1000");
        var beans = new StaticListableBeanFactory();
        var backends = spy(new SearchFallbackChain.Backends(
                beans.getBeanProvider(GeminiGateway.class), beans.getBeanProvider(BraveSearchService.class),
                beans.getBeanProvider(NaverSearchService.class), beans.getBeanProvider(BraveRateLimitState.class), env));
        doReturn(true).when(backends).geminiReady(anyString());
        doReturn("").when(backends).braveSkipReason();
        doReturn(cited("brave", "fallback_brave")).when(backends).brave(anyString(), any(Duration.class));
        doReturn(cited("naver", "fallback_naver")).when(backends).hybrid(anyString(), any(Duration.class));
        var cli = mock(CliSearchBridge.class);
        when(cli.enabled()).thenReturn(false);
        var governor = new GeminiSearchSpendGovernor(env, Clock.systemUTC(), spend.resolve("spend-" + System.nanoTime()));
        return new Rig(new SearchFallbackChain(backends, cli, governor, env, grok), backends, cli);
    }

    private static Card card(SearchFallbackChain.Answer answer) { return new Card(answer); }

    private static SearchFallbackChain.Answer cited(String provider, String reason) {
        return new SearchFallbackChain.Answer(new AgentResult("gemini-search", "OK", provider + " evidence",
                List.of(new Citation("Evidence", "https://example.org/" + provider, provider)),
                provider, "fixture", 0, reason, Map.of("groundingObserved", false)), null, true, false);
    }

    private static SearchFallbackChain.Answer healthy() {
        return new SearchFallbackChain.Answer(new AgentResult("gemini-search", "OK", "grounded evidence",
                List.of(new Citation("Official", "https://example.org/gemini", "gemini")),
                "gemini", "fixture-pro", 0, "gemini_grounded", Map.of("groundingObserved", true)),
                new GeminiSearchSpendGovernor.Usage(10, 10, 0), true, false);
    }

    private static AgentRequest request() {
        return new AgentRequest("synthetic handoff", List.of(), "fixture", "api", Duration.ofSeconds(20), Map.of());
    }

    @SuppressWarnings("unchecked")
    private static List<Map<String, Object>> stages(AgentResult result) {
        Object raw = result.trace().get("stages");
        return raw instanceof List<?> list ? (List<Map<String, Object>>) list : List.of();
    }

    private static Map<String, Object> stage(AgentResult result, String name) {
        return stages(result).stream().filter(row -> name.equals(row.get("stage"))).findFirst().orElseThrow();
    }

    private record Rig(SearchFallbackChain chain, SearchFallbackChain.Backends backends, CliSearchBridge cli) {}

    static final class Card extends GrokCliSearchBridge {
        final AtomicInteger calls = new AtomicInteger();
        private final SearchFallbackChain.Answer answer;

        Card(SearchFallbackChain.Answer answer) {
            super(new MockEnvironment().withProperty(FLAG, "true"));
            this.answer = answer;
        }

        @Override public boolean enabled() { return true; }
        @Override public boolean usableAdapter() { return true; }

        @Override public SearchFallbackChain.Answer search(String query, Duration budget) {
            calls.incrementAndGet();
            return answer;
        }
    }
}
