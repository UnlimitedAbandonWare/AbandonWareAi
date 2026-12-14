package com.example.lms.search.provider;

import com.example.lms.dto.RagEvidenceMetadata;
import com.example.lms.guard.ProviderCredentialResolver;
import com.example.lms.search.TraceStore;
import com.example.lms.service.ChatWorkflow;
import com.example.lms.service.rag.WebSearchRetriever;
import com.example.lms.service.verification.ClaimVerifierService.WebPassage;
import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.sun.net.httpserver.HttpServer;
import dev.langchain4j.rag.content.Content;
import org.junit.jupiter.api.Test;
import org.springframework.core.env.StandardEnvironment;
import org.springframework.core.env.MapPropertySource;
import org.springframework.test.util.ReflectionTestUtils;

import java.net.InetSocketAddress;
import java.net.URI;
import java.net.http.HttpClient;
import java.nio.charset.StandardCharsets;
import java.time.Instant;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicLong;
import java.util.concurrent.atomic.AtomicReference;

import static org.junit.jupiter.api.Assertions.*;

class ExaWebSearchServiceTest {
    private static final String TEST_CREDENTIAL = "fixture-not-a-real-credential";
    private static final ObjectMapper MAPPER = new ObjectMapper();
    private static final String RESULT = """
            {"results":[{"title":"A study","url":"https://example.org/study",
            "highlights":["A distinctive finding"]},{"title":"Duplicate","url":"https://example.org/study",
            "highlights":["Same source"]},{"title":"No passage","url":"https://example.org/empty"},
            {"url":"javascript:alert(1)","highlights":["Invalid source"]}]}
            """;

    @Test
    void sendsExpectedRequestAndReusesOnlyValidCitableEvidence() throws Exception {
        try (var fixture = new Fixture()) {
            var service = fixture.service(10_000, true);
            var first = service.search("rare research method", 20, true, 2_000);
            assertEquals("NONE", first.outcome());
            assertEquals(200, first.httpStatus());
            assertEquals(4, first.returnedCount());
            assertEquals(1, first.snippets().size());
            assertTrue(first.snippets().get(0).contains("A distinctive finding"));
            assertTrue(first.snippets().get(0).endsWith("URL: https://example.org/study"));
            assertEquals("POST", fixture.method.get());
            assertTrue(fixture.authenticated.get());
            var body = MAPPER.readTree(fixture.body.get());
            assertEquals("rare research method", body.path("query").asText());
            assertEquals("auto", body.path("type").asText());
            assertEquals(10, body.path("numResults").asInt());
            assertTrue(body.path("contents").path("highlights").asBoolean());
            var cached = service.search("rare research method", 20, true, 2_000);
            assertTrue(cached.cacheHit());
            assertEquals("CACHE_HIT", cached.outcome());
            assertEquals(1, fixture.calls.get());
        }
    }

    @Test
    void carriesOnlyStructuredPublicationTimeOnTheRetainedLivePassage() throws Exception {
        var previousContext = TraceStore.context();
        TraceStore.installContext(new HashMap<>());
        try (var fixture = new Fixture()) {
            fixture.response = """
                    {"results":[
                       {"url":"https://example.org/news","publishedDate":"2025-11-08T02:12:00+09:00",
                        "highlights":["A distinctive headline"]},
                       {"url":"https://example.org/other","publishedDate":"2025-11-08",
                        "highlights":["2025-11-08T02:12:00+09:00 in the article text"]},
                       {"url":"https://example.org/future","publishedDate":"2999-11-08T18:00:00Z",
                        "highlights":["A future timestamp"]}
                    ]}
                    """;
            var service = fixture.service(10_000, true);
            var live = service.search("current news reports", 3, false, 2_000);
            assertEquals(1, live.publicationDates().size());
            var date = live.publicationDates().get(0);
            assertEquals(Instant.parse("2025-11-07T17:12:00Z"), date.publishedAt());
            assertSame(live.snippets().get(0), date.snippet());
            var copiedSnippet = new String(date.snippet());
            HybridWebSearchProvider.retainExaPublicationDates(live.publicationDates(), List.of(copiedSnippet));
            assertNull(HybridWebSearchProvider.exaPublicationTime(date.snippet(), "https://example.org/news"));
            HybridWebSearchProvider.retainExaPublicationDates(live.publicationDates(), live.snippets());
            assertNull(HybridWebSearchProvider.exaPublicationTime(copiedSnippet, "https://example.org/news"));
            assertNull(HybridWebSearchProvider.exaPublicationTime(date.snippet(), "https://example.org/other"));
            var retriever = new WebSearchRetriever(null, null, null, null, null, null, null);
            Content evidence = ReflectionTestUtils.invokeMethod(retriever, "toWebContent",
                    date.snippet(), "https://example.org/news", "hybrid", null);
            assertNotNull(evidence);
            assertEquals("2025-11-07T17:12:00Z", evidence.textSegment().metadata().getString("publishedAt"));
            assertTrue(evidence.textSegment().text().contains("Article publication time (Exa, UTC): 2025-11-07T17:12:00Z"));
            assertTrue(evidence.textSegment().text().contains("A distinctive headline"));
            assertFalse(TraceStore.getAll().containsKey("web.exa.adoptedPublicationDates"));

            var citation = new RagEvidenceMetadata("W1", "WEB", "Fixture article", "https://example.org/news",
                    null, null, null, 1, null, null);
            var verifierPassages = new HashMap<String, WebPassage>();
            String verifierContext = ReflectionTestUtils.invokeMethod(ChatWorkflow.class, "buildVerifierEvidenceContext",
                    List.of(evidence), List.of(), List.of(), List.of(citation), verifierPassages);
            assertNotNull(verifierContext);
            assertTrue(verifierContext.contains("[W1] https://example.org/news"));
            assertTrue(verifierPassages.get("W1").excerpt().contains("2025-11-07T17:12:00Z"));
            assertEquals("https://example.org/news", verifierPassages.get("W1").url());
            Content enrichedEvidence = ReflectionTestUtils.invokeMethod(retriever, "toWebContent",
                    date.snippet() + "\nA second paragraph from the linked article.",
                    "https://example.org/news", "hybrid", null, date.publishedAt());
            assertEquals("2025-11-07T17:12:00Z", enrichedEvidence.textSegment().metadata().getString("publishedAt"));
            assertTrue(enrichedEvidence.textSegment().text().contains("A distinctive headline"));
            assertTrue(enrichedEvidence.textSegment().text().contains("A second paragraph from the linked article."));

            var evergreen = service.search("editorial research methods", 3, false, 2_000);
            assertFalse(evergreen.publicationDates().isEmpty());
            var cached = service.search("editorial research methods", 3, false, 2_000);
            assertTrue(cached.cacheHit());
            assertTrue(cached.publicationDates().isEmpty());
        } finally {
            TraceStore.installContext(previousContext);
        }
    }

    @Test
    void reportsRequestEncodingFailureWithoutAProviderAttempt() throws Exception {
        try (var fixture = new Fixture()) {
            var brokenMapper = new ObjectMapper() {
                @Override
                public String writeValueAsString(Object value) throws JsonProcessingException {
                    throw new JsonProcessingException("fixture request serialization failure") {};
                }
            };
            var result = fixture.service(10_000, true, brokenMapper).search("fixture question", 1, false, 2_000);
            assertEquals("REQUEST_ENCODING_ERROR", result.outcome());
            assertFalse(result.attempted());
            assertEquals(0, result.httpStatus());
            assertEquals(0, fixture.calls.get());
        }
    }

    @Test
    void publicLightUsesOnlySupportedLiteFieldsEvenAtHighBalance() throws Exception {
        try (var fixture = new Fixture()) {
            var service = fixture.service(10_000, true);
            assertTrue(service.search("first search", 2, false, 2_000).attempted());
            assertEquals(MAPPER.readTree("""
                    {"query":"first search","numResults":2,"type":"lite","contents":{"highlights":true}}
                    """), MAPPER.readTree(fixture.body.get()));
        }
    }

    @Test
    void spendsOnlyAdmittedCreditAndUsesLiteAtLowBalance() throws Exception {
        try (var fixture = new Fixture()) {
            var service = fixture.service(4, true);
            assertTrue(service.canStartLiteSearch("first search"));
            assertTrue(service.canStartLiteSearch("first search"));
            assertEquals(0, fixture.calls.get());
            assertEquals(500L, service.liteWaitMs());
            assertTrue(service.search("first search", 1, true, 2_000).attempted());
            assertTrue(service.liteWaitMs() < 500L);
            assertEquals("lite", MAPPER.readTree(fixture.body.get()).path("type").asText());
            assertFalse(service.canStartLiteSearch("second search"));
            var blocked = service.search("second search", 1, true, 2_000);
            assertEquals("LOCAL_BUDGET_EXHAUSTED", blocked.outcome());
            assertFalse(blocked.attempted());
            assertEquals(0, blocked.httpStatus());
            assertEquals(1, fixture.calls.get());
        }
    }

    @Test
    void unusableResponsesDoNotChangeTheLiteWaitEstimate() throws Exception {
        try (var fixture = new Fixture()) {
            var service = fixture.service(10_000, true);
            fixture.response = "{\"results\":[]}";
            assertEquals("TRUE_ZERO", service.search("empty search", 1, false, 650).outcome());
            assertEquals(500L, service.liteWaitMs());
            fixture.response = "{";
            assertEquals("PARSE_ERROR", service.search("unreadable search", 1, false, 650).outcome());
            assertEquals(500L, service.liteWaitMs());
            for (int status : new int[] {408, 504}) {
                fixture.status.set(status);
                var result = service.search("http timeout " + status, 1, false, 650);
                assertEquals("TIMEOUT_OR_BUDGET", result.outcome());
                assertEquals(status, result.httpStatus());
                assertEquals(500L, service.liteWaitMs());
            }
        }
    }

    @Test
    void hardBoundsRollingWindowAndRejectsUnmappedOperators() throws Exception {
        try (var fixture = new Fixture()) {
            var service = fixture.service(10_000, true);
            for (int i = 0; i < 10; i++) assertTrue(service.search("query " + i, 1, false, 2_000).attempted());
            fixture.clock.addAndGet(999_999_999L);
            assertEquals("RATE_LIMIT", service.search("another query", 1, false, 2_000).outcome());
            fixture.clock.incrementAndGet();
            assertTrue(service.search("another query", 1, false, 2_000).attempted());
            assertEquals("UNSUPPORTED_QUERY", service.search("query site:example.org", 1, true, 2_000).outcome());
            assertEquals("UNSUPPORTED_QUERY", service.search("query (site:example.org)", 1, true, 2_000).outcome());
            assertEquals(11, fixture.calls.get());
        }
    }

    @Test
    void doesNotReplayAuthOrQuotaFailures() throws Exception {
        for (int status : new int[] {401, 402, 403, 429}) {
            try (var fixture = new Fixture()) {
                fixture.status.set(status);
                var service = fixture.service(10_000, true);
                var first = service.search("first search", 1, false, 2_000);
                assertEquals(status, first.httpStatus());
                String expectedOutcome = switch (status) {
                    case 401, 403 -> "AUTH_OR_CONFIG";
                    case 402 -> "PROVIDER_CREDITS_EXHAUSTED";
                    case 429 -> "RATE_LIMIT";
                    default -> throw new IllegalArgumentException("unmapped status " + status);
                };
                assertEquals(expectedOutcome, first.outcome());
                assertNotEquals("LOCAL_BUDGET_EXHAUSTED", first.outcome());
                var suppressed = service.search("alternate wording", 1, true, 2_000);
                assertFalse(suppressed.attempted());
                assertEquals(expectedOutcome, suppressed.outcome());
                assertEquals(1, fixture.calls.get());
            }
        }
    }

    @Test
    void a07LocalBudgetRefusalSkipsWithoutEscalationOrRetry() throws Exception {
        try (var fixture = new Fixture()) {
            var unfunded = fixture.service(0, true);
            var refused = unfunded.search("unfunded semantic search", 2, true, 2_000);
            assertEquals("LOCAL_BUDGET_EXHAUSTED", refused.outcome());
            assertFalse(refused.attempted());
            assertEquals(0, refused.httpStatus());
            assertTrue(refused.snippets().isEmpty());
            assertFalse(unfunded.canStartLiteSearch("unfunded lite search"));
            assertEquals(0, fixture.calls.get());

            var service = fixture.service(4, true);
            assertTrue(service.search("last free lite search", 1, false, 2_000).attempted());
            assertEquals("lite", MAPPER.readTree(fixture.body.get()).path("type").asText());
            assertEquals(1, fixture.calls.get());
            var semantic = service.search("semantic escalation probe", 2, true, 2_000);
            assertEquals("LOCAL_BUDGET_EXHAUSTED", semantic.outcome());
            assertFalse(semantic.attempted());
            assertEquals(0, semantic.httpStatus());
            var lite = service.search("lite retry probe", 2, false, 2_000);
            assertEquals("LOCAL_BUDGET_EXHAUSTED", lite.outcome());
            assertFalse(lite.attempted());
            assertEquals(1, fixture.calls.get());
        }
    }

    @Test
    void a07ClientAndRateFailuresFailSoftOnceWithoutRetryOrLaneBleed() throws Exception {
        for (int status : new int[] {401, 403, 429}) {
            try (var fixture = new Fixture(); var healthy = new Fixture()) {
                fixture.status.set(status);
                var service = fixture.service(10_000, true);
                String expectedOutcome = status == 429 ? "RATE_LIMIT" : "AUTH_OR_CONFIG";
                var first = service.search("failure probe " + status, 1, false, 2_000);
                assertTrue(first.attempted());
                assertEquals(status, first.httpStatus());
                assertEquals(expectedOutcome, first.outcome());
                assertNotEquals("LOCAL_BUDGET_EXHAUSTED", first.outcome());
                assertTrue(first.snippets().isEmpty());
                assertEquals(1, fixture.calls.get());

                var suppressed = service.search("automatic retry probe " + status, 1, false, 2_000);
                assertFalse(suppressed.attempted());
                assertEquals(0, suppressed.httpStatus());
                assertEquals(expectedOutcome, suppressed.outcome());
                assertNotEquals("LOCAL_BUDGET_EXHAUSTED", suppressed.outcome());
                assertEquals(1, fixture.calls.get());

                var unaffected = healthy.service(10_000, true).search("healthy lane probe " + status, 1, false, 2_000);
                assertTrue(unaffected.attempted());
                assertEquals(200, unaffected.httpStatus());
                assertEquals("NONE", unaffected.outcome());
                assertEquals(1, healthy.calls.get());
                assertEquals(1, fixture.calls.get());
            }
        }
    }

    @Test
    void disablesAbsentKeyAndValidatesManagedCatalog() throws Exception {
        try (var fixture = new Fixture()) {
            var service = fixture.service(10_000, false);
            assertEquals("AUTH_OR_CONFIG", service.search("a question", 1, true, 2_000).outcome());
            assertEquals(0, fixture.calls.get());
            var catalog = MAPPER.readTree(java.nio.file.Path.of("config/project-resources.json").toFile());
            assertEquals("EXA_API_KEY", catalog.path("providers").path("exa").get(0).asText());
        }
    }

    @Test
    void boundsStalledBodyAndDeduplicatesDifferentModesInFlight() throws Exception {
        try (var fixture = new Fixture()) {
            fixture.stall = true;
            var service = fixture.service(10_000, true);
            var first = CompletableFuture.supplyAsync(() -> service.search("same query", 1, false, 850));
            assertTrue(fixture.headersSent.await(750, TimeUnit.MILLISECONDS));
            assertEquals("DUPLICATE_IN_FLIGHT", service.search("same query", 1, true, 2_000).outcome());
            var result = first.get(1_250, TimeUnit.MILLISECONDS);
            assertEquals("TIMEOUT_OR_BUDGET", result.outcome());
            assertTrue(result.attempted());
            assertTrue(service.liteWaitMs() > 500L);
            assertEquals(1, fixture.calls.get());
        }
    }

    @Test
    void rejectsOverlargeBodies() throws Exception {
        try (var fixture = new Fixture()) {
            fixture.response = "x".repeat(280_000);
            var result = fixture.service(10_000, true).search("bounded evidence", 1, false, 2_000);
            assertEquals("PROVIDER_ERROR", result.outcome());
            assertTrue(result.snippets().isEmpty());
            assertEquals(1, fixture.calls.get());
        }
    }

    @Test
    void preservesRateLimitWhenTheErrorBodyStalls() throws Exception {
        try (var fixture = new Fixture()) {
            fixture.status.set(429);
            fixture.stall = true;
            var service = fixture.service(10_000, true);
            var result = service.search("original query", 1, false, 650);
            assertEquals("RATE_LIMIT", result.outcome());
            assertEquals(429, result.httpStatus());
            assertFalse(service.search("another query", 1, true, 2_000).attempted());
            assertEquals(1, fixture.calls.get());
        }
    }

    private static final class Fixture implements AutoCloseable {
        final AtomicInteger calls = new AtomicInteger();
        final AtomicInteger status = new AtomicInteger(200);
        final AtomicLong clock = new AtomicLong();
        final AtomicReference<String> method = new AtomicReference<>();
        final AtomicReference<String> body = new AtomicReference<>();
        final AtomicReference<Boolean> authenticated = new AtomicReference<>();
        final CountDownLatch headersSent = new CountDownLatch(1);
        final CountDownLatch bodyReady = new CountDownLatch(1);
        final HttpServer server;
        volatile String response = RESULT;
        volatile boolean stall;

        Fixture() throws Exception {
            server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
            server.createContext("/search", exchange -> {
                calls.incrementAndGet();
                method.set(exchange.getRequestMethod());
                authenticated.set(TEST_CREDENTIAL.equals(exchange.getRequestHeaders().getFirst("x-api-key")));
                body.set(new String(exchange.getRequestBody().readAllBytes(), StandardCharsets.UTF_8));
                byte[] result = response.getBytes(StandardCharsets.UTF_8);
                exchange.sendResponseHeaders(status.get(), result.length);
                headersSent.countDown();
                if (stall) {
                    try { bodyReady.await(); }
                    catch (InterruptedException interrupted) { Thread.currentThread().interrupt(); }
                }
                try (var response = exchange.getResponseBody()) { response.write(result); }
            });
            server.start();
        }

        ExaWebSearchService service(long credit, boolean configured) {
            return service(credit, configured, MAPPER);
        }

        ExaWebSearchService service(long credit, boolean configured, ObjectMapper mapper) {
            var environment = new StandardEnvironment();
            environment.getPropertySources().remove(StandardEnvironment.SYSTEM_ENVIRONMENT_PROPERTY_SOURCE_NAME);
            if (configured) {
                environment.getPropertySources().addFirst(new MapPropertySource("exa-test", Map.of("EXA_API_KEY", TEST_CREDENTIAL)));
            }
            return new ExaWebSearchService(new ProviderCredentialResolver(environment), mapper, credit,
                    HttpClient.newHttpClient(), URI.create("http://127.0.0.1:" + server.getAddress().getPort() + "/search"),
                    clock::get);
        }

        @Override
        public void close() {
            bodyReady.countDown();
            server.stop(0);
        }
    }
}
