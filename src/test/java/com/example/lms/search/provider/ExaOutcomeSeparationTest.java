package com.example.lms.search.provider;

import com.example.lms.guard.ProviderCredentialResolver;
import com.example.lms.search.TraceStore;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.sun.net.httpserver.HttpServer;
import org.junit.jupiter.api.Test;
import org.springframework.core.env.MapPropertySource;
import org.springframework.core.env.StandardEnvironment;
import org.springframework.test.util.ReflectionTestUtils;

import java.net.InetSocketAddress;
import java.net.URI;
import java.net.http.HttpClient;
import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.Map;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicLong;
import java.util.concurrent.atomic.AtomicReference;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.anyLong;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

class ExaOutcomeSeparationTest {
    private static final String TEST_CREDENTIAL = "fixture-not-a-real-credential";
    private static final ObjectMapper MAPPER = new ObjectMapper();
    private static final String EMPTY_RESULT = "{\"results\":[]}";

    @Test
    void constructorCreditZeroYieldsLocalBudgetExhausted() throws Exception {
        try (var fixture = new Fixture()) {
            var service = fixture.service(0, true);
            var result = service.search("local credit guard", 1, false, 2_000);
            assertEquals("LOCAL_BUDGET_EXHAUSTED", result.outcome());
            assertFalse(result.attempted());
            assertEquals(0, result.httpStatus());
            assertEquals(0, fixture.calls.get());
        }
    }

    @Test
    void http402YieldsProviderCreditsExhausted() throws Exception {
        assertHttpStatusOutcome(402, "PROVIDER_CREDITS_EXHAUSTED");
    }

    @Test
    void http429YieldsRateLimit() throws Exception {
        assertHttpStatusOutcome(429, "RATE_LIMIT");
    }

    @Test
    void http401YieldsAuthOrConfig() throws Exception {
        assertHttpStatusOutcome(401, "AUTH_OR_CONFIG");
    }

    @Test
    void http403YieldsAuthOrConfig() throws Exception {
        assertHttpStatusOutcome(403, "AUTH_OR_CONFIG");
    }

    @Test
    void interruptedCallerYieldsClientCancelledWithoutHttp() throws Exception {
        try (var fixture = new Fixture()) {
            var service = fixture.service(10_000, true);
            Thread.currentThread().interrupt();
            try {
                var result = service.search("cancelled before admission", 1, false, 2_000);
                assertEquals("CLIENT_CANCELLED", result.outcome());
                assertNotEquals("LOCAL_BUDGET_EXHAUSTED", result.outcome());
                assertFalse(result.attempted());
                assertEquals(0, result.httpStatus());
                assertEquals(0, fixture.calls.get());
            } finally {
                Thread.interrupted();
            }
        }
    }

    @Test
    void empty200YieldsTrueZeroAndLiteWhenNotPreferringSemantic() throws Exception {
        try (var fixture = new Fixture()) {
            var service = fixture.service(10_000, true);
            var result = service.search("empty public results", 2, false, 2_000);
            assertEquals("TRUE_ZERO", result.outcome());
            assertEquals(200, result.httpStatus());
            assertEquals(0, result.returnedCount());
            assertTrue(result.attempted());
            var body = MAPPER.readTree(fixture.body.get());
            assertEquals("lite", body.path("type").asText());
            assertEquals("empty public results", body.path("query").asText());
            assertEquals(2, body.path("numResults").asInt());
            assertEquals(1, fixture.calls.get());
        }
    }

    @Test
    void hybridEmitsStandardAttemptRowsForSeparatedExaOutcomes() {
        var exa = mock(ExaWebSearchService.class);
        var provider = new HybridWebSearchProvider(null, null);
        ReflectionTestUtils.setField(provider, "exaWebSearchService", exa);
        String query = "synthetic taxonomy query";
        try {
            for (var testCase : List.of(
                    attemptCase(List.of("valid evidence"), "NONE", 200, 1, true, false, "OK", null),
                    attemptCase(List.of(), "TRUE_ZERO", 200, 0, true, false, "TRUE_ZERO", null),
                    attemptCase(List.of(), "FILTER_ZERO", 200, 3, true, false, "FILTER_ZERO", null),
                    attemptCase(List.of(), "AUTH_OR_CONFIG", 0, 0, false, false, "SKIPPED", "AUTH_OR_CONFIG"),
                    attemptCase(List.of(), "LOCAL_BUDGET_EXHAUSTED", 0, 0, false, false, "SKIPPED", "LOCAL_BUDGET_EXHAUSTED"),
                    attemptCase(List.of(), "PROVIDER_CREDITS_EXHAUSTED", 402, 0, true, false, "FAIL_SOFT", "PROVIDER_CREDITS_EXHAUSTED"),
                    attemptCase(List.of(), "RATE_LIMIT", 429, 0, true, false, "FAIL_SOFT", "RATE_LIMIT"),
                    attemptCase(List.of(), "CLIENT_CANCELLED", 0, 0, false, false, "SKIPPED", "CLIENT_CANCELLED"),
                    attemptCase(List.of(), "TIMEOUT_OR_BUDGET", 0, 0, true, false, "FAIL_SOFT", "TIMEOUT_OR_BUDGET"),
                    attemptCase(List.of("cached evidence"), "CACHE_HIT", 0, 1, false, true, "CACHE_HIT", null))) {
                TraceStore.clear();
                TraceStore.put("requestId", "hash:aaaaaaaaaaaa");
                TraceStore.put("searchExecutionId", "hash:bbbbbbbbbbbb");
                when(exa.search(eq(query), eq(2), eq(false), anyLong())).thenReturn(testCase.result());

                ReflectionTestUtils.invokeMethod(provider, "lightSearch", "EXA", query, 2,
                        System.nanoTime() + TimeUnit.MILLISECONDS.toNanos(2_000));

                var attempts = TraceStore.get("web.exa.attempt.runs");
                assertTrue(attempts instanceof List<?>);
                assertEquals(1, ((List<?>) attempts).size());
                var row = (Map<?, ?>) ((List<?>) attempts).get(0);
                assertEquals("hash:aaaaaaaaaaaa", row.get("requestId"));
                assertEquals("hash:bbbbbbbbbbbb", row.get("searchExecutionId"));
                assertTrue(row.get("providerAttemptId") instanceof String);
                assertTrue(((String) row.get("providerAttemptId")).matches("hash:[a-f0-9]{12}"));
                assertEquals(testCase.result().attempted(), row.get("clientAttemptObserved"));
                assertEquals(testCase.result().httpStatus() != 0, row.get("providerReceiptObserved"));
                assertEquals(testCase.result().cacheHit(), row.get("cacheHit"));
                assertEquals(testCase.outcome(), row.get("outcome"));
                assertEquals(testCase.failureReason(), row.get("failureReason"));
                assertTrue(row.get("finishedAtEpochMs") instanceof Number);
                assertTrue(row.get("startedAtEpochMs") instanceof Number);
                assertTrue(((Number) row.get("finishedAtEpochMs")).longValue()
                        >= ((Number) row.get("startedAtEpochMs")).longValue());
                assertFalse(row.containsKey("query"));
                assertFalse(row.containsKey("apiKey"));

                var legacyRows = TraceStore.get("web.exa.runs");
                assertTrue(legacyRows instanceof List<?>);
                assertEquals(1, ((List<?>) legacyRows).size());
                var legacy = (Map<?, ?>) ((List<?>) legacyRows).get(0);
                assertEquals(testCase.result().outcome(), legacy.get("outcome"));
                assertEquals(testCase.result().outcome(), legacy.get("failureClass"));
                assertEquals(row.get("providerAttemptId"), legacy.get("providerAttemptId"));
            }
        } finally {
            TraceStore.clear();
        }
    }

    private static AttemptCase attemptCase(List<String> snippets, String exaOutcome, int status, int returned,
            boolean attempted, boolean cacheHit, String outcome, String failureReason) {
        return new AttemptCase(new ExaWebSearchService.SearchResult(snippets, exaOutcome, status, returned,
                attempted, cacheHit), outcome, failureReason);
    }

    private record AttemptCase(ExaWebSearchService.SearchResult result, String outcome, String failureReason) {}

    private static void assertHttpStatusOutcome(int status, String outcome) throws Exception {
        try (var fixture = new Fixture()) {
            fixture.status.set(status);
            var service = fixture.service(10_000, true);
            var result = service.search("status " + status, 1, false, 2_000);
            assertEquals(outcome, result.outcome());
            assertNotEquals("LOCAL_BUDGET_EXHAUSTED", result.outcome());
            assertEquals(status, result.httpStatus());
            assertTrue(result.attempted());
            assertEquals(1, fixture.calls.get());
        }
    }

    private static final class Fixture implements AutoCloseable {
        final AtomicInteger calls = new AtomicInteger();
        final AtomicInteger status = new AtomicInteger(200);
        final AtomicLong clock = new AtomicLong();
        final AtomicReference<String> body = new AtomicReference<>();
        final HttpServer server;
        volatile String response = EMPTY_RESULT;

        Fixture() throws Exception {
            server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
            server.createContext("/search", exchange -> {
                calls.incrementAndGet();
                body.set(new String(exchange.getRequestBody().readAllBytes(), StandardCharsets.UTF_8));
                byte[] bytes = response.getBytes(StandardCharsets.UTF_8);
                exchange.sendResponseHeaders(status.get(), bytes.length);
                try (var responseBody = exchange.getResponseBody()) {
                    responseBody.write(bytes);
                }
            });
            server.start();
        }

        ExaWebSearchService service(long credit, boolean configured) {
            var environment = new StandardEnvironment();
            environment.getPropertySources().remove(StandardEnvironment.SYSTEM_ENVIRONMENT_PROPERTY_SOURCE_NAME);
            if (configured) {
                environment.getPropertySources().addFirst(new MapPropertySource("exa-outcome-test",
                        Map.of("EXA_API_KEY", TEST_CREDENTIAL)));
            }
            return new ExaWebSearchService(new ProviderCredentialResolver(environment), MAPPER, credit,
                    HttpClient.newHttpClient(), URI.create("http://127.0.0.1:" + server.getAddress().getPort() + "/search"),
                    clock::get);
        }

        @Override
        public void close() {
            server.stop(0);
        }
    }
}
