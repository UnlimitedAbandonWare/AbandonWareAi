package com.example.lms.service.rag;

import com.example.lms.search.TraceStore;
import com.sun.net.httpserver.HttpServer;
import dev.langchain4j.model.embedding.EmbeddingModel;
import dev.langchain4j.rag.content.Content;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.boot.test.context.runner.ApplicationContextRunner;

import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.concurrent.atomic.AtomicInteger;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.*;

class BiEncoderRerankerApiFirstTest {
    private static final List<Content> DOCS = List.of(
            Content.from("Synthetic unrelated material with no matching subject."),
            Content.from("Aurora Cedar relationship provides the requested supporting evidence."));
    private HttpServer server;
    private final AtomicInteger calls = new AtomicInteger();
    private final EmbeddingModel local = mock(EmbeddingModel.class);

    @AfterEach void cleanup() {
        if (server != null) server.stop(0);
        TraceStore.clear();
    }

    @Test void apiRanksOriginalContentBeforeLocalEmbedding() throws Exception {
        endpoint(200, "{\"results\":[{\"index\":1,\"relevance_score\":0.95}]}", 0);
        context("true", java.util.UUID.randomUUID().toString()).run(ctx -> {
            assertSame(DOCS.get(1), ctx.getBean(BiEncoderReranker.class).rerank("Aurora Cedar", DOCS, 1).get(0));
            assertEquals(1, calls.get());
            verifyNoInteractions(local);
            assertEquals("api", TraceStore.get("rerank.chain.backend"));
        });
    }

    @Test void terminalStatusesDisableFurtherApiCallsAndUseHeuristic() throws Exception {
        for (int status : List.of(401, 403, 429)) {
            if (server != null) server.stop(0);
            calls.set(0);
            endpoint(status, "{}", 0);
            when(local.embed(any(dev.langchain4j.data.segment.TextSegment.class)))
                    .thenThrow(new IllegalStateException("synthetic local unavailable"));
            context("true", java.util.UUID.randomUUID().toString()).run(ctx -> {
                var reranker = ctx.getBean(BiEncoderReranker.class);
                assertSame(DOCS.get(1), reranker.rerank("Aurora Cedar", DOCS, 1).get(0));
                assertSame(DOCS.get(1), reranker.rerank("Aurora Cedar", DOCS, 1).get(0));
                assertEquals(1, calls.get());
                assertEquals("heuristic", TraceStore.get("rerank.chain.backend"));
            });
        }
    }

    @Test void missingOrDummyCredentialsNeverSend() throws Exception {
        endpoint(200, "{}", 0);
        for (String key : List.of("", "dummy", "changeme")) {
            context("true", key).run(ctx -> ctx.getBean(BiEncoderReranker.class).rerank("Aurora Cedar", DOCS, 1));
        }
        assertEquals(0, calls.get());
    }

    @Test void disabledApiNeverSends() throws Exception {
        endpoint(200, "{}", 0);
        context("false", java.util.UUID.randomUUID().toString())
                .run(ctx -> ctx.getBean(BiEncoderReranker.class).rerank("Aurora Cedar", DOCS, 1));
        assertEquals(0, calls.get());
    }

    @Test void localEmbeddingRemainsSecondChoice() throws Exception {
        endpoint(503, "{}", 0);
        when(local.embed(any(dev.langchain4j.data.segment.TextSegment.class))).thenReturn(
                dev.langchain4j.model.output.Response.from(dev.langchain4j.data.embedding.Embedding.from(new float[]{1, 0})));
        when(local.embedAll(anyList())).thenReturn(dev.langchain4j.model.output.Response.from(List.of(
                dev.langchain4j.data.embedding.Embedding.from(new float[]{0, 1}),
                dev.langchain4j.data.embedding.Embedding.from(new float[]{1, 0}))));
        context("true", java.util.UUID.randomUUID().toString()).run(ctx -> {
            assertSame(DOCS.get(1), ctx.getBean(BiEncoderReranker.class).rerank("Aurora Cedar", DOCS, 1).get(0));
            assertEquals(1, calls.get());
            assertEquals("local", TraceStore.get("rerank.chain.backend"));
        });
    }

    @Test void incompleteEmbeddingBatchUsesExistingHeuristic() throws Exception {
        endpoint(200, "{}", 0);
        when(local.embed(any(dev.langchain4j.data.segment.TextSegment.class))).thenReturn(
                dev.langchain4j.model.output.Response.from(dev.langchain4j.data.embedding.Embedding.from(new float[]{1, 0})));
        when(local.embedAll(anyList())).thenReturn(dev.langchain4j.model.output.Response.from(List.of()));
        context("false", "").run(ctx -> {
            assertSame(DOCS.get(1), ctx.getBean(BiEncoderReranker.class).rerank("Aurora Cedar", DOCS, 1).get(0));
            assertEquals("heuristic", TraceStore.get("rerank.chain.backend"));
        });
        assertEquals(0, calls.get());
    }

    @Test void invalidIndexFallsBackWithoutPromotingProviderText() throws Exception {
        endpoint(200, "{\"results\":[{\"index\":17,\"relevance_score\":0.95}]}", 0);
        when(local.embed(any(dev.langchain4j.data.segment.TextSegment.class)))
                .thenThrow(new IllegalStateException("synthetic local unavailable"));
        context("true", java.util.UUID.randomUUID().toString()).run(ctx -> {
            assertSame(DOCS.get(1), ctx.getBean(BiEncoderReranker.class).rerank("Aurora Cedar", DOCS, 1).get(0));
            assertEquals(1, calls.get());
            assertEquals("invalid_response", TraceStore.get("rerank.api.disabledReason"));
        });
    }

    @Test void timeoutFallsBackWithinBound() throws Exception {
        endpoint(200, "{}", 600);
        when(local.embed(any(dev.langchain4j.data.segment.TextSegment.class)))
                .thenThrow(new IllegalStateException("synthetic local unavailable"));
        context("true", java.util.UUID.randomUUID().toString()).withPropertyValues("rerank.api.timeout-ms=80").run(ctx -> {
            long start = System.nanoTime();
            assertSame(DOCS.get(1), ctx.getBean(BiEncoderReranker.class).rerank("Aurora Cedar", DOCS, 1).get(0));
            assertTrue((System.nanoTime() - start) / 1_000_000 < 1500);
            assertEquals("timeout", TraceStore.get("rerank.api.disabledReason"));
        });
    }

    @Test void gatewayEndpointRequiresItsOwnCredentialWithoutSending() throws Exception {
        endpoint(200, "{}", 0);
        context("true", "synthetic-direct-provider-key")
                .withPropertyValues("rerank.api.endpoint=https://ai-gateway.vercel.sh/v2/rerank",
                        "rerank.api.gateway-key=").run(ctx -> {
                    ctx.getBean(BiEncoderReranker.class).rerank("Aurora Cedar", DOCS, 1);
                    assertEquals("missing_configuration", TraceStore.get("rerank.api.disabledReason"));
                    assertNull(TraceStore.get("rerank.api.calls"));
                });
        assertEquals(0, calls.get());
    }

    @Test void gatewayCredentialNeverSubstitutesForDirectProviderKey() throws Exception {
        endpoint(200, "{}", 0);
        context("true", "").withPropertyValues("rerank.api.gateway-key=synthetic-gateway-key").run(ctx -> {
            ctx.getBean(BiEncoderReranker.class).rerank("Aurora Cedar", DOCS, 1);
            assertEquals("missing_configuration", TraceStore.get("rerank.api.disabledReason"));
            assertNull(TraceStore.get("rerank.api.calls"));
        });
        assertEquals(0, calls.get());
    }

    @Test void gatewayEndpointFenceRejectsAlternateHostsAndUrlComponents() throws Exception {
        endpoint(200, "{}", 0);
        for (String url : List.of("http://ai-gateway.vercel.sh/v2/rerank",
                "https://ai-gateway.vercel.sh.invalid/v2/rerank", "https://ai-gateway.vercel.sh:8443/v2/rerank",
                "https://ai-gateway.vercel.sh/v1/rerank", "https://user@ai-gateway.vercel.sh/v2/rerank",
                "https://ai-gateway.vercel.sh/v2/rerank?other=1", "https://ai-gateway.vercel.sh/v2/rerank#other")) {
            TraceStore.clear();
            context("true", "synthetic-direct-provider-key")
                    .withPropertyValues("rerank.api.gateway-key=synthetic-gateway-key", "rerank.api.endpoint=" + url)
                    .run(ctx -> {
                        ctx.getBean(BiEncoderReranker.class).rerank("Aurora Cedar", DOCS, 1);
                        assertEquals("invalid_endpoint", TraceStore.get("rerank.api.disabledReason"));
                        assertNull(TraceStore.get("rerank.api.calls"));
                    });
        }
        assertEquals(0, calls.get());
    }

    @Test
    @org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable(named = "Q2_RERANK_GATEWAY_CANARY", matches = "true")
    void officialGatewaySyntheticCanaryUsesApiWithoutLocalEmbedding() throws Exception {
        endpoint(200, "{}", 0);
        String model = System.getenv("Q2_RERANK_GATEWAY_MODEL");
        assertNotNull(model, "A model from the freshly checked public Gateway catalog is required");
        when(local.embed(any(dev.langchain4j.data.segment.TextSegment.class)))
                .thenThrow(new IllegalStateException("synthetic local unavailable"));
        context("true", "").withPropertyValues("rerank.api.endpoint=https://ai-gateway.vercel.sh/v2/rerank",
                "rerank.api.model=" + model, "rerank.api.timeout-ms=5000").run(ctx -> {
            List<Content> ranked = ctx.getBean(BiEncoderReranker.class).rerank("Aurora Cedar relationship", DOCS, 1);
            System.out.println("Q2_GATEWAY_CANARY backend=" + TraceStore.get("rerank.chain.backend")
                    + " status=" + TraceStore.get("rerank.api.httpStatus")
                    + " reason=" + TraceStore.get("rerank.api.disabledReason")
                    + " calls=" + TraceStore.get("rerank.api.calls")
                    + " elapsedMs=" + TraceStore.get("rerank.api.elapsedMs"));
            assertEquals("api", TraceStore.get("rerank.chain.backend"));
            assertEquals(200, TraceStore.get("rerank.api.httpStatus"));
            assertEquals(1, TraceStore.get("rerank.api.calls"));
            assertSame(DOCS.get(1), ranked.get(0));
            verifyNoInteractions(local);
        });
        assertEquals(0, calls.get());
    }

    private ApplicationContextRunner context(String enabled, String key) {
        return new ApplicationContextRunner()
                .withBean(LegacyLexicalReranker.class)
                .withBean(BiEncoderReranker.class, () -> new BiEncoderReranker(local, null, null, null, null, null, null, null))
                .withPropertyValues("rerank.api.enabled=" + enabled, "rerank.api.model=synthetic-test-model",
                        "rerank.api.key=" + key, "rerank.api.endpoint=http://127.0.0.1:" + server.getAddress().getPort() + "/v2/rerank");
    }

    private void endpoint(int status, String body, long delay) throws Exception {
        server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        server.createContext("/v2/rerank", exchange -> {
            calls.incrementAndGet();
            exchange.getRequestBody().readAllBytes();
            try { Thread.sleep(delay); } catch (InterruptedException interrupted) { Thread.currentThread().interrupt(); }
            byte[] bytes = body.getBytes(StandardCharsets.UTF_8);
            exchange.sendResponseHeaders(status, bytes.length);
            try (var output = exchange.getResponseBody()) { output.write(bytes); }
            exchange.close();
        });
        server.start();
    }
}
