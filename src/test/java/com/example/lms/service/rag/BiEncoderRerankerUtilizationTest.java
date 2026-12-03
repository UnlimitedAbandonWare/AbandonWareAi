package com.example.lms.service.rag;

import com.abandonware.ai.addons.budget.TimeBudgetContext;
import com.example.lms.search.TraceStore;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.sun.net.httpserver.HttpServer;
import dev.langchain4j.data.document.Metadata;
import dev.langchain4j.data.embedding.Embedding;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.model.embedding.EmbeddingModel;
import dev.langchain4j.model.output.Response;
import dev.langchain4j.rag.content.Content;
import java.io.IOException;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.Map;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicLong;
import java.util.concurrent.atomic.AtomicReference;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.test.util.ReflectionTestUtils;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;

class BiEncoderRerankerUtilizationTest {
    private static final String QUERY = "Which rotor fits the AX120 pump?";
    private static final String MODEL = "test-rerank-model";
    private static final String PARTIAL = "[{\"index\":1,\"relevance_score\":1}]";

    private final Content web = content("The pump uses a replaceable rotor.",
            Map.of("url", "https://manual.example.org/pump", "title", "Pump manual"));
    private final Content graph = content("The copper rotor fits the AX120.",
            Map.of("url", "https://manual.example.net/rotor", "graphPath", "pump -> rotor", "sourceRevision", 4L));
    private final List<Content> candidates = List.of(web, graph);

    @AfterEach
    void clearRequestState() {
        TraceStore.clear();
        TimeBudgetContext.clear();
    }

    @Test
    void acceptsPartialResultsAndPreservesOriginalContentAndMetadata() throws Exception {
        EmbeddingModel local = mock(EmbeddingModel.class);
        try (var api = new RerankServer(200, PARTIAL)) {
            var ranked = api.reranker(local).rerank(QUERY, candidates, 2);

            assertThat(ranked).containsExactly(graph);
            assertThat(ranked.get(0)).isSameAs(graph);
            assertThat(ranked.get(0).textSegment().metadata()).isSameAs(graph.textSegment().metadata());
            assertThat(ranked.get(0).textSegment().metadata().toMap())
                    .containsEntry("graphPath", "pump -> rotor").containsEntry("sourceRevision", 4L);
            assertThat(api.requests.get()).isEqualTo(1);
            assertThat(api.method.get()).isEqualTo("POST");
            var body = new ObjectMapper().readTree(api.requestBody.get());
            assertThat(body.path("query").asText()).isEqualTo(QUERY);
            assertThat(body.path("model").asText()).isEqualTo(MODEL);
            assertThat(body.path("top_n").asInt()).isEqualTo(2);
            assertThat(body.path("documents").get(0).asText()).isEqualTo(web.textSegment().text());
            assertThat(body.path("documents").get(1).asText()).isEqualTo(graph.textSegment().text());
            assertAttempt(true, "none", "cohere");
            assertThat(TraceStore.get("rerank.local.elapsedMs")).isNull();
            verifyNoInteractions(local);
        }
    }

    @Test
    void acceptsFullResultsInProviderOrderIncludingBothScoreBounds() throws Exception {
        String rows = "[{\"index\":1,\"relevance_score\":1},{\"index\":0,\"relevance_score\":0}]";
        try (var api = new RerankServer(200, rows)) {
            var reranker = api.reranker(null);
            ReflectionTestUtils.setField(reranker, "apiScoreCutoff", 0.0d);

            assertThat(reranker.rerank(QUERY, candidates, 2)).containsExactly(graph, web);
            assertAttempt(true, "none", "cohere");

            assertThat(reranker.rerank(QUERY, candidates, 1)).containsExactly(web);
            assertAttempt(true, "invalid_response", "original_order");
            assertThat(api.requests.get()).isEqualTo(2);
        }
    }

    @ParameterizedTest
    @ValueSource(strings = {
            "\"unexpected\"", "[]",
            "[{\"index\":1,\"relevance_score\":1},{\"index\":1,\"relevance_score\":0.8}]",
            "[{\"index\":2,\"relevance_score\":1}]",
            "[{\"index\":-1,\"relevance_score\":1}]",
            "[{\"index\":4294967296,\"relevance_score\":1}]",
            "[{\"index\":1.0,\"relevance_score\":1}]",
            "[{\"index\":\"1\",\"relevance_score\":1}]",
            "[{\"index\":1,\"relevance_score\":\"0.9\"}]",
            "[{\"index\":1,\"relevance_score\":1e309}]",
            "[{\"index\":1,\"relevance_score\":1.01}]",
            "[{\"index\":1,\"relevance_score\":-0.01}]"
    })
    void rejectsMalformedResultSets(String rows) throws Exception {
        try (var api = new RerankServer(200, rows)) {
            assertThat(api.reranker(null).rerank(QUERY, candidates, 2)).containsExactly(web, graph);
            assertThat(api.requests.get()).isEqualTo(1);
            assertAttempt(true, "invalid_response", "original_order");
        }
    }

    @ParameterizedTest
    @ValueSource(ints = {401, 403, 429})
    void usesFallbackWithNoRetryAndNoImmediateRepeatCall(int status) throws Exception {
        try (var api = new RerankServer(status, PARTIAL)) {
            var reranker = api.reranker(null);
            var heuristic = mock(LegacyLexicalReranker.class);
            when(heuristic.rerankFallback(candidates, 1)).thenReturn(List.of(graph));
            ReflectionTestUtils.setField(reranker, "lexicalReranker", heuristic);
            String reason = status == 429 ? "rate_limit_cooldown" : "auth_latched";

            assertThat(reranker.rerank(QUERY, candidates, 1)).containsExactly(graph);
            assertThat(api.requests.get()).isEqualTo(1);
            assertThat(TraceStore.get("rerank.api.httpStatus")).isEqualTo(status);
            assertAttempt(true, reason, "heuristic");

            assertThat(reranker.rerank(QUERY, candidates, 1)).containsExactly(graph);
            assertThat(api.requests.get()).isEqualTo(1);
            assertThat(TraceStore.get("rerank.api.httpStatus")).isNull();
            assertAttempt(false, reason, "heuristic");
        }
    }

    @Test
    void permitsANewRequestAfterRateLimitCooldownExpires() throws Exception {
        try (var api = new RerankServer(429, PARTIAL)) {
            var reranker = api.reranker(null);
            reranker.rerank(QUERY, candidates, 1);
            assertThat(api.requests.get()).isEqualTo(1);

            // Advance the cooldown deadline without making the suite sleep.
            var deadline = (AtomicLong) ReflectionTestUtils.getField(reranker, "rateLimitedUntilNs");
            assertThat(deadline.get() - System.nanoTime()).isPositive();
            deadline.set(System.nanoTime() - 1L);
            api.status.set(200);

            assertThat(reranker.rerank(QUERY, candidates, 1)).containsExactly(graph);
            assertThat(api.requests.get()).isEqualTo(2);
            assertAttempt(true, "none", "cohere");
        }
    }

    @Test
    void fallsBackToLocalBiEncoderAfterTheApiTimesOut() throws Exception {
        var local = mock(EmbeddingModel.class);
        var match = Embedding.from(new float[]{1, 0});
        when(local.embed(TextSegment.from(QUERY))).thenReturn(Response.from(match));
        when(local.embedAll(List.of(web.textSegment(), graph.textSegment())))
                .thenReturn(Response.from(List.of(Embedding.from(new float[]{0, 1}), match)));
        try (var api = new RerankServer(200, PARTIAL)) {
            api.blockResponse = true;
            var reranker = api.reranker(local);
            ReflectionTestUtils.setField(reranker, "apiTimeoutMs", 1000L);

            var ranked = reranker.rerank(QUERY, candidates, 1);

            assertThat(ranked).containsExactly(graph);
            assertThat(ranked.get(0)).isSameAs(graph);
            assertThat(api.requests.get()).isEqualTo(1);
            assertAttempt(true, "timeout", "embedding_cosine");
            assertThat(TraceStore.get("rerank.local.elapsedMs"))
                    .isInstanceOfSatisfying(Long.class, elapsed -> assertThat(elapsed).isNotNegative());
        }
    }

    private static Content content(String text, Map<String, Object> metadata) {
        return Content.from(TextSegment.from(text, Metadata.from(metadata)));
    }

    private static void assertAttempt(boolean attempted, String reason, String backend) {
        assertThat(TraceStore.get("rerank.api.attempted")).isEqualTo(attempted);
        assertThat(TraceStore.get("rerank.api.model")).isEqualTo(attempted ? MODEL : null);
        assertThat(TraceStore.get("rerank.api.disabledReason")).isEqualTo(reason);
        assertThat(TraceStore.get("rerank.chain.backend")).isEqualTo(backend);
    }

    private static final class RerankServer implements AutoCloseable {
        private final HttpServer server;
        private final CountDownLatch release = new CountDownLatch(1);
        private final AtomicInteger requests = new AtomicInteger();
        private final AtomicInteger status;
        private final AtomicReference<String> method = new AtomicReference<>();
        private final AtomicReference<String> requestBody = new AtomicReference<>();
        private volatile boolean blockResponse;

        private RerankServer(int status, String rows) throws IOException {
            this.status = new AtomicInteger(status);
            byte[] response = ("{\"results\":" + rows + "}").getBytes(StandardCharsets.UTF_8);
            server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
            server.createContext("/v2/rerank", exchange -> {
                try (exchange) {
                    requests.incrementAndGet();
                    method.set(exchange.getRequestMethod());
                    requestBody.set(new String(exchange.getRequestBody().readAllBytes(), StandardCharsets.UTF_8));
                    if (blockResponse && !release.await(5, TimeUnit.SECONDS)) return;
                    exchange.getResponseHeaders().set("Content-Type", "application/json");
                    exchange.sendResponseHeaders(this.status.get(), response.length);
                    exchange.getResponseBody().write(response);
                } catch (InterruptedException interrupted) {
                    Thread.currentThread().interrupt();
                }
            });
            server.start();
        }

        private BiEncoderReranker reranker(EmbeddingModel local) {
            var reranker = new BiEncoderReranker(local, null, null, null, null, null, null, null);
            ReflectionTestUtils.setField(reranker, "apiEnabled", true);
            ReflectionTestUtils.setField(reranker, "apiKey", "test-loopback-credential");
            ReflectionTestUtils.setField(reranker, "apiModel", MODEL);
            ReflectionTestUtils.setField(reranker, "apiEndpoint",
                    "http://127.0.0.1:" + server.getAddress().getPort() + "/v2/rerank");
            ReflectionTestUtils.setField(reranker, "apiTimeoutMs", 4000L);
            return reranker;
        }

        @Override
        public void close() {
            release.countDown();
            server.stop(0);
        }
    }
}
