package com.example.lms.learning.gemini;

import com.example.lms.guard.ProviderCredentialResolver;
import org.junit.jupiter.api.Test;
import org.springframework.http.HttpStatus;
import org.springframework.mock.http.client.reactive.MockClientHttpRequest;
import org.springframework.mock.env.MockEnvironment;
import org.springframework.web.reactive.function.client.ClientResponse;
import org.springframework.web.reactive.function.client.ExchangeStrategies;
import org.springframework.web.reactive.function.client.WebClient;

import java.time.Duration;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

class ChatGeminiSearchPolicyTest {
    private final AtomicInteger outboundRequests = new AtomicInteger();

    @Test
    void legacyQueryExpansionCannotDispatchGeminiEvenWithAnOldEnabledOverride() {
        var gateway = gateway(new MockEnvironment()
                .withProperty("gemini.gateway.purpose.search-expansion.enabled", "true"));

        var expansion = gateway.expandSearchQueryOnce("synthetic query").block(Duration.ofSeconds(2));

        assertEquals("", expansion.query());
        assertEquals("purpose-disabled", expansion.status().fallbackReason());
        assertEquals(0, outboundRequests.get());
    }

    @Test
    void chatSearchRescueRejectsEvenASupportedAlternativeModelWithoutDispatch() {
        var gateway = gateway(new MockEnvironment()
                .withProperty("gemini.gateway.models.search-rescue", "gemini-3.5-flash"));

        var result = gateway.searchRescue("synthetic query", "synthetic query", true, true, 10_000)
                .block(Duration.ofSeconds(2));

        assertFalse(result.attempted());
        assertEquals("SEARCH_MODEL_NOT_ALLOWED", result.reasonCode());
        assertEquals(0, outboundRequests.get());
    }

    @Test
    void retryAfterUsesProviderDeadlineAndFallsBackForMalformedValues() {
        long now = java.time.Instant.parse("2026-12-05T00:00:00Z").toEpochMilli();
        long twoDaysLater = now + Duration.ofDays(2).toMillis();

        assertEquals(twoDaysLater, GeminiGateway.retryAfterDeadline("172800", now));
        assertEquals(twoDaysLater, GeminiGateway.retryAfterDeadline("Mon, 07 Dec 2026 00:00:00 GMT", now));
        assertEquals(twoDaysLater, GeminiGateway.retryAfterDeadline("Monday, 07-Dec-26 00:00:00 GMT", now));
        assertEquals(twoDaysLater, GeminiGateway.retryAfterDeadline("Mon Dec  7 00:00:00 2026", now));
        assertEquals(Long.MAX_VALUE, GeminiGateway.retryAfterDeadline("9223372036854775807", now));
        assertEquals(Long.MAX_VALUE, GeminiGateway.retryAfterDeadline("9".repeat(310), now));
        assertEquals(now + 60_000, GeminiGateway.retryAfterDeadline("1e3", now));
        assertEquals(now + 60_000, GeminiGateway.retryAfterDeadline("invalid", now));
        assertEquals(now + 60_000, GeminiGateway.retryAfterDeadline(null, now));
    }

    @Test
    void quotaRejectionSuppressesFreshRequestsUntilRetryAfterExpires() throws InterruptedException {
        var env = new MockEnvironment().withProperty("GEMINI_API_KEY", "synthetic-gemini-key");
        var client = WebClient.builder().exchangeFunction(request -> {
            if (outboundRequests.incrementAndGet() == 1) {
                return reactor.core.publisher.Mono.just(ClientResponse.create(HttpStatus.TOO_MANY_REQUESTS)
                        .header("Retry-After", "1").build());
            }
            return reactor.core.publisher.Mono.just(ClientResponse.create(HttpStatus.OK)
                    .header("Content-Type", "application/json").body("{}").build());
        });
        var gateway = new GeminiGateway(client, new ProviderCredentialResolver(env), env);

        var first = gateway.searchRescue("first question", "first query", true, true, 10_000)
                .block(Duration.ofSeconds(2));
        var next = gateway.searchRescue("new question", "new query", true, true, 10_000)
                .block(Duration.ofSeconds(2));

        assertEquals("HTTP_429", first.reasonCode());
        assertTrue(first.attempted());
        assertEquals("QUOTA_COOLDOWN", next.reasonCode());
        assertFalse(next.attempted());
        assertEquals(1, outboundRequests.get());

        Thread.sleep(1_050);
        var recovered = gateway.searchRescue("later question", "later query", true, true, 10_000)
                .block(Duration.ofSeconds(2));
        assertTrue(recovered.attempted());
        assertEquals(2, outboundRequests.get());
    }

    @Test
    void approvedSearchDispatchesGoogleSearchOnceAndKeepsAttributionDisplayOnly() {
        String fixture = """
                {"modelVersion":"gemini-3.8-flash","candidates":[{
                  "content":{"parts":[{"text":"Synthetic"}]},"finishReason":"STOP",
                  "groundingMetadata":{
                    "webSearchQueries":["synthetic"],
                    "groundingChunks":[{"web":{"uri":"https://example.org/source","title":"Source"}}],
                    "groundingSupports":[{"segment":{"partIndex":0,"startIndex":0,"endIndex":9,"text":"Synthetic"},"groundingChunkIndices":[0]}],
                    "searchEntryPoint":{"renderedContent":"<div>Search suggestions</div>"}
                  }}]}
                """;
        var env = new MockEnvironment()
                .withProperty("GEMINI_API_KEY", "synthetic-gemini-key")
                .withProperty("gemini.gateway.grounding.usage-ledger", "");
        var requestPath = new AtomicReference<String>();
        var body = new AtomicReference<String>();
        var webClient = WebClient.builder().exchangeFunction(request -> {
            outboundRequests.incrementAndGet();
            requestPath.set(request.url().getPath());
            var output = new MockClientHttpRequest(request.method(), request.url());
            return request.writeTo(output, ExchangeStrategies.withDefaults())
                    .then(reactor.core.publisher.Mono.defer(output::getBodyAsString))
                    .map(value -> {
                        body.set(value);
                        return ClientResponse.create(HttpStatus.OK)
                                .header("Content-Type", "application/json")
                                .body(fixture).build();
                    });
        });
        var gateway = new GeminiGateway(webClient, new ProviderCredentialResolver(env), env);

        var result = gateway.searchRescue("synthetic query", "synthetic query", true, true, 10_000)
                .block(Duration.ofSeconds(2));

        assertEquals(1, outboundRequests.get());
        assertTrue(requestPath.get().endsWith("/models/gemini-3.8-flash:generateContent"));
        assertTrue(body.get().contains("\"google_search\""));
        assertEquals("READY_FOR_DISPLAY", result.reasonCode());
        assertEquals("https://example.org/source", result.answer().metadata().groundingChunks().get(0).web().uri());
        assertFalse(result.mainPromptPermission());
        assertFalse(result.memoryEligible());
    }

    private GeminiGateway gateway(MockEnvironment env) {
        env.withProperty("GEMINI_API_KEY", "synthetic-gemini-key")
                .withProperty("gemini.gateway.preflight.enabled", "false");
        var webClient = WebClient.builder().exchangeFunction(request -> {
            outboundRequests.incrementAndGet();
            return reactor.core.publisher.Mono.error(new IllegalStateException("unexpected Gemini dispatch"));
        });
        return new GeminiGateway(webClient, new ProviderCredentialResolver(env), env);
    }
}
