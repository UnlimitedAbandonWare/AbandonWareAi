package com.example.lms.service.rag.graph.reasoning;

import com.example.lms.guard.ProviderCredentialResolver;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.Test;
import org.springframework.core.env.MapPropertySource;
import org.springframework.core.env.StandardEnvironment;

import java.io.ByteArrayOutputStream;
import java.net.URI;
import java.net.http.HttpRequest;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.Map;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.Flow;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.junit.jupiter.api.Assertions.fail;

class ExaRelationSearchTest {
    private static final String TEST_CREDENTIAL = "fixture-not-a-real-credential";
    private static final ObjectMapper MAPPER = new ObjectMapper();
    private static final byte[] RESULT = """
            {"results":[{"title":"A study","url":"https://example.org/study","publishedDate":"2025-01-02",
            "highlights":["A distinctive finding"]},{"title":"Duplicate","url":"https://example.org/study",
            "highlights":["Same source"]},{"title":"No passage","url":"https://example.org/empty"},
            {"url":"javascript:alert(1)","highlights":["Invalid source"]}]}
            """.getBytes(StandardCharsets.UTF_8);

    @Test
    void sendsBoundedOfficialRequestAndMapsCitationMetadata() throws Exception {
        SyntheticTransport transport = new SyntheticTransport(200, RESULT);
        ExaRelationSearch search = search(resolver(TEST_CREDENTIAL), transport);
        String query = "supabase row level security design rationale";

        ExaRelationSearch.SearchResult result = search.search(query, 25, 2_000);

        assertEquals(ExaRelationSearch.Outcome.OK, result.outcome());
        assertTrue(result.attempted());
        assertEquals(200, result.httpStatus());
        assertEquals(4, result.returnedCount());
        assertEquals(1, result.contents().size());
        var content = result.contents().get(0);
        assertTrue(content.textSegment().text().contains("A distinctive finding"));
        assertTrue(content.textSegment().text().length() <= 700);
        var metadata = content.textSegment().metadata();
        assertEquals("A study", metadata.getString("title"));
        assertEquals("https://example.org/study", metadata.getString("url"));
        assertEquals("https://example.org/study", metadata.getString("source"));
        assertEquals("exa", metadata.getString("provider"));
        assertEquals("2025-01-02", metadata.getString("publishedDate"));
        assertEquals(1, transport.calls.get());

        HttpRequest request = transport.request.get();
        assertEquals("POST", request.method());
        assertEquals(TEST_CREDENTIAL, request.headers().firstValue("x-api-key").orElseThrow());
        assertTrue(request.headers().firstValue("Content-Type").orElse("").contains("application/json"));
        assertTrue(request.timeout().orElseThrow().toMillis() <= 1_800);
        JsonNode body = MAPPER.readTree(bodyString(request));
        assertEquals(query, body.path("query").asText());
        assertEquals("auto", body.path("type").asText());
        assertEquals(ExaRelationSearch.MAX_RESULTS, body.path("numResults").asInt());
        assertTrue(body.path("contents").path("highlights").asBoolean());
    }

    @Test
    void absentAndDummyCredentialsDisableBeforeTransport() {
        for (String credential : new String[]{null, "dummy", "changeme"}) {
            SyntheticTransport transport = new SyntheticTransport(200, RESULT);
            ExaRelationSearch search = search(resolver(credential), transport);

            ExaRelationSearch.SearchResult result = search.search("bounded public query", 2, 2_000);

            assertEquals(ExaRelationSearch.Outcome.AUTH_OR_CONFIG, result.outcome());
            assertFalse(result.attempted());
            assertEquals(0, transport.calls.get());
        }
    }

    @Test
    void invalidEndpointDeadlineOversizeAndTimeoutFailSoft() {
        SyntheticTransport invalidEndpointTransport = new SyntheticTransport(200, RESULT);
        ExaRelationSearch invalidEndpoint = new ExaRelationSearch(resolver(TEST_CREDENTIAL), MAPPER,
                invalidEndpointTransport, URI.create("ftp://example.org/search"), 1_800);
        assertEquals(ExaRelationSearch.Outcome.INVALID_ENDPOINT,
                invalidEndpoint.search("bounded public query", 2, 2_000).outcome());
        assertEquals(0, invalidEndpointTransport.calls.get());

        SyntheticTransport deadlineTransport = new SyntheticTransport(200, RESULT);
        ExaRelationSearch.SearchResult deadline = search(resolver(TEST_CREDENTIAL), deadlineTransport)
                .search("bounded public query", 2, 0);
        assertEquals(ExaRelationSearch.Outcome.TIMEOUT_OR_BUDGET, deadline.outcome());
        assertFalse(deadline.attempted());
        assertEquals(0, deadlineTransport.calls.get());

        SyntheticTransport oversizedTransport = new SyntheticTransport(200,
                new byte[ExaRelationSearch.MAX_RESPONSE_BYTES + 1]);
        ExaRelationSearch.SearchResult oversized = search(resolver(TEST_CREDENTIAL), oversizedTransport)
                .search("bounded public query", 2, 2_000);
        assertEquals(ExaRelationSearch.Outcome.RESPONSE_TOO_LARGE, oversized.outcome());
        assertTrue(oversized.attempted());
        assertEquals(1, oversizedTransport.calls.get());

        SyntheticTransport timeoutTransport = new SyntheticTransport(new TimeoutException("fixture-timeout"));
        ExaRelationSearch.SearchResult timeout = search(resolver(TEST_CREDENTIAL), timeoutTransport)
                .search("bounded public query", 2, 2_000);
        assertEquals(ExaRelationSearch.Outcome.TIMEOUT_OR_BUDGET, timeout.outcome());
        assertTrue(timeout.attempted());
        assertEquals(1, timeoutTransport.calls.get());
    }

    @Test
    void authAndQuotaStatusesUseExactlyOneAttempt() {
        for (int status : new int[]{401, 403, 429}) {
            SyntheticTransport transport = new SyntheticTransport(status, new byte[0]);
            ExaRelationSearch.SearchResult result = search(resolver(TEST_CREDENTIAL), transport)
                    .search("bounded public query", 2, 2_000);

            ExaRelationSearch.Outcome expected = status == 429
                    ? ExaRelationSearch.Outcome.RATE_LIMIT : ExaRelationSearch.Outcome.AUTH_OR_CONFIG;
            assertEquals(expected, result.outcome());
            assertEquals(status, result.httpStatus());
            assertTrue(result.attempted());
            assertEquals(1, transport.calls.get());
        }
    }

    @Test
    void payloadResultMetadataAndDiagnosticsStayBoundedWithoutSecrets() throws Exception {
        String longTitle = "t".repeat(300);
        String longHighlight = "x".repeat(2_000);
        byte[] largeFields = MAPPER.writeValueAsBytes(Map.of("results", List.of(Map.of(
                "title", longTitle,
                "url", "https://example.org/long",
                "highlights", List.of(longHighlight)))));
        SyntheticTransport transport = new SyntheticTransport(200, largeFields);
        ExaRelationSearch search = search(resolver(TEST_CREDENTIAL), transport);
        String query = "q".repeat(ExaRelationSearch.MAX_QUERY_CHARS);

        ExaRelationSearch.SearchResult result = search.search(query, 999, 2_000);

        assertEquals(ExaRelationSearch.Outcome.OK, result.outcome());
        String payload = bodyString(transport.request.get());
        JsonNode body = MAPPER.readTree(payload);
        assertTrue(payload.getBytes(StandardCharsets.UTF_8).length <= ExaRelationSearch.MAX_PAYLOAD_BYTES);
        assertEquals(ExaRelationSearch.MAX_RESULTS, body.path("numResults").asInt());
        assertEquals(ExaRelationSearch.MAX_QUERY_CHARS, body.path("query").asText().length());
        var content = result.contents().get(0);
        assertTrue(content.textSegment().text().length() <= 700);
        assertTrue(content.textSegment().metadata().getString("title").length() <= 160);
        String diagnostics = result.toString();
        assertFalse(diagnostics.contains(query));
        assertFalse(diagnostics.contains(TEST_CREDENTIAL));
        assertFalse(diagnostics.contains("x-api-key"));

        assertEquals(ExaRelationSearch.Outcome.UNSUPPORTED_QUERY,
                search.search("q".repeat(ExaRelationSearch.MAX_QUERY_CHARS + 1), 1, 2_000).outcome());
        assertEquals(1, transport.calls.get());
    }

    private static ExaRelationSearch search(ProviderCredentialResolver resolver, SyntheticTransport transport) {
        return new ExaRelationSearch(resolver, MAPPER, transport,
                URI.create("https://api.exa.ai/search"), 1_800);
    }

    private static ProviderCredentialResolver resolver(String credential) {
        var environment = new StandardEnvironment();
        environment.getPropertySources().remove(StandardEnvironment.SYSTEM_ENVIRONMENT_PROPERTY_SOURCE_NAME);
        if (credential != null) {
            environment.getPropertySources().addFirst(new MapPropertySource("exa-test", Map.of("EXA_API_KEY", credential)));
        }
        return new ProviderCredentialResolver(environment);
    }

    private static String bodyString(HttpRequest request) throws Exception {
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        CountDownLatch done = new CountDownLatch(1);
        AtomicReference<Throwable> error = new AtomicReference<>();
        request.bodyPublisher().orElseThrow().subscribe(new Flow.Subscriber<>() {
            @Override
            public void onSubscribe(Flow.Subscription subscription) {
                subscription.request(Long.MAX_VALUE);
            }

            @Override
            public void onNext(ByteBuffer item) {
                byte[] bytes = new byte[item.remaining()];
                item.get(bytes);
                out.write(bytes, 0, bytes.length);
            }

            @Override
            public void onError(Throwable throwable) {
                error.set(throwable);
                done.countDown();
            }

            @Override
            public void onComplete() {
                done.countDown();
            }
        });
        assertTrue(done.await(2, TimeUnit.SECONDS));
        if (error.get() != null) {
            fail(error.get());
        }
        return out.toString(StandardCharsets.UTF_8);
    }

    private static final class SyntheticTransport implements ExaRelationSearch.Transport {
        final AtomicInteger calls = new AtomicInteger();
        final AtomicReference<HttpRequest> request = new AtomicReference<>();
        private final int status;
        private final byte[] body;
        private final Exception failure;

        SyntheticTransport(int status, byte[] body) {
            this.status = status;
            this.body = body;
            this.failure = null;
        }

        SyntheticTransport(Exception failure) {
            this.status = 0;
            this.body = new byte[0];
            this.failure = failure;
        }

        @Override
        public ExaRelationSearch.TransportResponse send(HttpRequest request) throws Exception {
            calls.incrementAndGet();
            this.request.set(request);
            if (failure != null) {
                throw failure;
            }
            return new ExaRelationSearch.TransportResponse(status, body);
        }
    }
}
