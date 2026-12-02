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
import org.springframework.beans.factory.support.StaticListableBeanFactory;
import org.springframework.mock.env.MockEnvironment;

import java.nio.file.Path;
import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.time.ZoneOffset;
import java.util.List;
import java.util.Map;
import java.util.concurrent.atomic.AtomicInteger;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.*;

class SearchFallbackChainSunsetTest {
    @TempDir Path spend;

    @Test
    void postCutoffSkipsGrokAndFallsBackToSecondaryGeminiFlashWithModelTrace() {
        var postClock = Clock.fixed(Instant.parse("2026-12-12T15:00:00Z"), ZoneOffset.UTC); // 2026-12-13 00:00 KST
        var env = new MockEnvironment()
                .withProperty("gemini.search.model", "gemini-3.8-flash")
                .withProperty("gemini.search.flash-model", "gemini-2.5-flash-lite")
                .withProperty("gemini.search.free-tier", "true")
                .withProperty(GrokCliSearchBridge.FLAG, "true");
        var grokCalls = new AtomicInteger();
        var grok = new GrokCliSearchBridge(env, postClock) {
            @Override public boolean usableAdapter() { return true; }
            @Override public SearchFallbackChain.Answer search(String query, Duration budget) {
                grokCalls.incrementAndGet();
                return SearchFallbackChain.Answer.failed("unexpected", true, true);
            }
        };

        var beans = new StaticListableBeanFactory();
        var backends = spy(new SearchFallbackChain.Backends(
                beans.getBeanProvider(GeminiGateway.class), beans.getBeanProvider(BraveSearchService.class),
                beans.getBeanProvider(NaverSearchService.class), beans.getBeanProvider(BraveRateLimitState.class), env));
        doReturn(true).when(backends).geminiReady(anyString());
        doReturn(SearchFallbackChain.Answer.failed("rate_limited", true, true))
                .when(backends).gemini(anyString(), eq("gemini-3.8-flash"), any(Duration.class));
        doReturn(new SearchFallbackChain.Answer(new AgentResult("gemini-search", "OK", "flash grounded",
                List.of(new Citation("Doc", "https://ai.google.dev/docs", "gemini")),
                "gemini", "gemini-2.5-flash-lite", 0, "gemini_grounded", Map.of("groundingObserved", true)),
                new GeminiSearchSpendGovernor.Usage(5, 5, 0), true, false))
                .when(backends).gemini(anyString(), eq("gemini-2.5-flash-lite"), any(Duration.class));

        var cli = mock(CliSearchBridge.class);
        when(cli.enabled()).thenReturn(false);
        var gov = new GeminiSearchSpendGovernor(env, postClock, spend.resolve("spend"));
        var chain = new SearchFallbackChain(backends, cli, gov, env, grok, postClock);

        AgentResult res = chain.search(new AgentRequest("latest policy", List.of(), "api", "api", Duration.ofSeconds(15), Map.of()));
        assertEquals("OK", res.status());
        assertEquals("gemini", res.provider());
        assertEquals("gemini-2.5-flash-lite", res.model());
        assertEquals(0, grokCalls.get());
        assertEquals("gemini-3.8-flash", res.trace().get("requestedModel"));
        assertEquals("gemini-2.5-flash-lite", res.trace().get("observedModel"));
        assertEquals("rate_limited", res.trace().get("fallbackReason"));
        assertEquals(GrokCliSunsetPolicy.REASON_AUTO_DISABLED, res.trace().get("transitionState"));
    }
}
