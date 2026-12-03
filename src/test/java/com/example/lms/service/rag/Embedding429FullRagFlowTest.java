package com.example.lms.service.rag;

import com.example.lms.guard.GuardProfileProps;
import com.example.lms.prompt.PromptContext;
import com.example.lms.prompt.StandardPromptBuilder;
import com.example.lms.rag.model.QueryDomain;
import com.example.lms.search.TraceStore;
import com.example.lms.service.embedding.ApiLaneEmbeddingModel;
import com.example.lms.service.embedding.DecoratingEmbeddingModel;
import com.example.lms.service.guard.CitationGate;
import com.example.lms.service.rag.guard.EvidenceGate;
import com.example.lms.vector.EffectiveEmbeddingFingerprint;
import com.example.lms.vector.EmbeddingFingerprint;
import com.example.lms.vector.FingerprintAwareEmbeddingStore;
import com.example.lms.vector.FingerprintedEmbedding;
import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpServer;
import dev.langchain4j.data.document.Metadata;
import dev.langchain4j.data.embedding.Embedding;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.model.embedding.EmbeddingModel;
import dev.langchain4j.model.openai.OpenAiEmbeddingModel;
import dev.langchain4j.model.output.Response;
import dev.langchain4j.rag.content.Content;
import dev.langchain4j.store.embedding.EmbeddingSearchRequest;
import dev.langchain4j.store.embedding.inmemory.InMemoryEmbeddingStore;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;

import java.io.IOException;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.List;
import java.util.concurrent.atomic.AtomicInteger;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertInstanceOf;
import static org.junit.jupiter.api.Assertions.assertTrue;

class Embedding429FullRagFlowTest {

    private static final int DIMENSIONS = 4;
    private static final String API_MODEL = "text-embedding-3-small";
    private static final String TRACE = "embed.apiLane.";
    private static final String FIRST_QUERY = "How does a greenhouse retain heat?";
    private static final String SECOND_QUERY = "How does a rooftop cistern collect rainwater?";
    private static final String FIRST_URL = "https://example.org/guides/greenhouse";
    private static final String FIRST_PASSAGE = "A greenhouse retains heat by reducing convective heat loss.";
    private static final String SECOND_PASSAGE = "A rooftop cistern collects rainwater through a screened inlet.";
    private static final EmbeddingFingerprint LOCAL_FP =
            EmbeddingFingerprint.laneView("ollama", "local-429-fixture", DIMENSIONS, null);
    private static final EmbeddingFingerprint API_FP =
            EmbeddingFingerprint.laneView("openai", API_MODEL, DIMENSIONS, LOCAL_FP);

    @Test
    void rateLimitedEmbeddingStillBuildsCitablePromptAndNextQueryStaysLocal() throws IOException {
        AtomicInteger httpCalls = new AtomicInteger();
        HttpServer server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        TraceStore.clear();
        try {
            server.createContext("/v1/embeddings", exchange -> sendRateLimit(exchange, httpCalls));
            server.start();
            var api = OpenAiEmbeddingModel.builder()
                    .baseUrl("http://127.0.0.1:" + server.getAddress().getPort() + "/v1")
                    .apiKey("loopback-fixture")
                    .modelName(API_MODEL)
                    .dimensions(DIMENSIONS)
                    .maxRetries(0)
                    .timeout(Duration.ofSeconds(3))
                    .build();
            EmbeddingModel localStub = segments -> Response.from(segments.stream()
                    .map(segment -> Embedding.from(localVector(segment.text())))
                    .toList());
            var lane = new ApiLaneEmbeddingModel("query-embed-api", api, localStub, API_FP, LOCAL_FP);
            var effectiveFp = new EffectiveEmbeddingFingerprint(LOCAL_FP, () -> lane.isLaneDown() ? LOCAL_FP : API_FP);
            var model = new DecoratingEmbeddingModel(lane, null, Duration.ofMinutes(15), effectiveFp);
            var store = new FingerprintAwareEmbeddingStore(new InMemoryEmbeddingStore<>(), effectiveFp);
            seed(store, FIRST_QUERY, FIRST_PASSAGE, "Greenhouse heat retention", FIRST_URL);
            seed(store, SECOND_QUERY, SECOND_PASSAGE, "Rooftop rainwater collection",
                    "https://example.org/guides/cistern");

            Content first = retrieve(model, store, FIRST_QUERY, FIRST_PASSAGE);
            assertEquals(1, httpCalls.get(), "the first 429 must not be retried");
            assertEquals(1, TraceStore.get(TRACE + "attempts"));
            assertEquals(Boolean.TRUE, TraceStore.get(TRACE + "fallbackUsed"));
            assertEquals("rate_limit", TraceStore.get(TRACE + "fallbackCategory"));
            assertEquals("http_429", TraceStore.get(TRACE + "fallbackReason"));
            assertEquals("local", TraceStore.get(TRACE + "servingProvider"));
            assertTrue(assertInstanceOf(Number.class, TraceStore.get(TRACE + "fallbackEntryMs")).longValue() >= 0);
            assertCitablePrompt(first);

            TraceStore.clear();
            retrieve(model, store, SECOND_QUERY, SECOND_PASSAGE);
            assertEquals(1, httpCalls.get(), "a distinct query must skip the tripped API lane");
            assertEquals(0, TraceStore.get(TRACE + "attempts"));
            assertEquals("local", TraceStore.get(TRACE + "servingProvider"));
        } finally {
            server.stop(0);
            TraceStore.clear();
        }
    }

    private static void sendRateLimit(HttpExchange exchange, AtomicInteger httpCalls) throws IOException {
        httpCalls.incrementAndGet();
        try (exchange) {
            exchange.getRequestBody().readAllBytes();
            byte[] body = """
                    {"error":{"message":"Fixture rate limit","type":"rate_limit_error","code":"rate_limit_exceeded"}}
                    """.getBytes(StandardCharsets.UTF_8);
            exchange.getResponseHeaders().set("Content-Type", "application/json; charset=utf-8");
            exchange.sendResponseHeaders(429, body.length);
            exchange.getResponseBody().write(body);
        }
    }

    private static void seed(FingerprintAwareEmbeddingStore store, String query, String passage,
                             String title, String url) {
        Metadata metadata = Metadata.from("url", url).put("title", title).put("source", url);
        store.add(new FingerprintedEmbedding(localVector(query), LOCAL_FP), TextSegment.from(passage, metadata));
    }

    private static float[] localVector(String query) {
        return switch (query) {
            case FIRST_QUERY -> new float[]{1, 0, 0, 0};
            case SECOND_QUERY -> new float[]{0, 1, 0, 0};
            default -> throw new AssertionError("Unexpected local embedding query: " + query);
        };
    }

    private static Content retrieve(DecoratingEmbeddingModel model, FingerprintAwareEmbeddingStore store,
                                    String query, String expectedPassage) {
        Embedding embedding = model.embed(query).content();
        var result = store.search(EmbeddingSearchRequest.builder()
                .queryEmbedding(embedding)
                .maxResults(2)
                .minScore(0.9)
                .build());

        assertEquals(1, result.matches().size(), "only the matching local segment should be retrieved");
        TextSegment segment = result.matches().get(0).embedded();
        assertEquals(expectedPassage, segment.text());
        assertEquals(LOCAL_FP.fingerprint(), segment.metadata().getString(EmbeddingFingerprint.META_EMB_FP));
        assertEquals(0, TraceStore.get("vector.fp.dropped"));
        return Content.from(segment);
    }

    private static void assertCitablePrompt(Content retrieved) {
        var gate = new EvidenceGate(0.20, 0.02, 0.60, 0.80, false);
        var profile = new GuardProfileProps();
        profile.setProfile("PROFILE_HEX");
        ReflectionTestUtils.setField(gate, "guardProfileProps", profile);
        var attribution = new RagEvidenceAttributionService(gate, new CitationGate(false), null);
        List<Content> vectorDocs = List.of(retrieved);
        var promotion = attribution.promoteForPromptDetailed(
                FIRST_QUERY, List.of(), vectorDocs, List.of(), QueryDomain.GENERAL, false);
        assertEquals(RagEvidenceAttributionService.PromotionStatus.PROMOTED, promotion.status(),
                () -> "evidence promotion reason: " + promotion.reason());
        assertEquals(1, promotion.evidence().size());
        assertEquals(FIRST_URL, promotion.evidence().get(0).source());

        String prompt = new StandardPromptBuilder().build(PromptContext.builder()
                .userQuery(FIRST_QUERY)
                .queryDomain(QueryDomain.GENERAL)
                .ragEnabled(true)
                .rag(vectorDocs)
                .evidence(promotion.evidence())
                .build());
        assertTrue(prompt.contains("[V1] kind=VECTOR; title=Greenhouse heat retention; source=" + FIRST_URL));
        assertTrue(prompt.contains("[V1]\n| " + FIRST_PASSAGE));
        assertTrue(prompt.endsWith("### USER QUESTION\n" + FIRST_QUERY));
    }
}
