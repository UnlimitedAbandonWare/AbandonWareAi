package com.example.lms.vector;

import com.example.lms.config.PineconeProps;
import com.example.lms.service.vector.PineconeVectorStoreAdapter;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import dev.langchain4j.data.embedding.Embedding;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.store.embedding.EmbeddingSearchRequest;
import dev.langchain4j.store.embedding.EmbeddingSearchResult;
import dev.langchain4j.store.embedding.filter.Filter;
import dev.langchain4j.store.embedding.filter.comparison.IsEqualTo;
import dev.langchain4j.store.embedding.filter.logical.And;
import dev.langchain4j.store.embedding.inmemory.InMemoryEmbeddingStore;
import org.junit.jupiter.api.Test;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpMethod;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.mock.http.client.reactive.MockClientHttpRequest;
import org.springframework.web.reactive.function.client.ClientRequest;
import org.springframework.web.reactive.function.client.ClientResponse;
import org.springframework.web.reactive.function.client.ExchangeFunction;
import org.springframework.web.reactive.function.client.ExchangeStrategies;
import org.springframework.web.reactive.function.client.WebClient;
import reactor.core.publisher.Mono;

import java.time.Duration;
import java.util.List;
import java.util.Map;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.concurrent.atomic.AtomicReference;
import java.util.function.Supplier;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

class EmbeddingStoreProducerFingerprintTest {
    private static final EmbeddingFingerprint LOCAL =
            EmbeddingFingerprint.laneView("ollama", "local-producer-test", 2, null);
    private static final EmbeddingFingerprint API =
            EmbeddingFingerprint.laneView("openai", "api-producer-test", 2, LOCAL);
    private static final ObjectMapper JSON = new ObjectMapper();

    @Test
    void laneTrip429AfterEmbedBeforeAddAllKeepsProducerValidationAndMetadata() {
        Fixture fixture = new Fixture();
        Embedding apiVector = new FingerprintedEmbedding(new float[]{1.0f, 0.0f}, API);
        TextSegment segment = TextSegment.from("lane drift passage");
        segment.metadata().put("owner", "owner-1");

        fixture.current.set(LOCAL);
        String id = fixture.store.add(apiVector, segment);

        assertFalse(id.isBlank());
        JsonNode metadata = fixture.exchange.last("/vectors/upsert").body()
                .path("vectors").get(0).path("metadata");
        assertEquals(API.fingerprint(), metadata.path(EmbeddingFingerprint.META_EMB_FP).asText());
        assertEquals(API.embId(), metadata.path(EmbeddingFingerprint.META_EMB_ID).asText());
        assertEquals(API.provider(), metadata.path(EmbeddingFingerprint.META_EMB_PROVIDER).asText());
        assertEquals(API.model(), metadata.path(EmbeddingFingerprint.META_EMB_MODEL).asText());
        assertEquals(API.dimensions(), metadata.path(EmbeddingFingerprint.META_EMB_DIM).asInt());
        assertEquals("owner-1", metadata.path("owner").asText());
        assertEquals("lane drift passage", metadata.path("text_segment").asText());
    }

    @Test
    void mixedBatchKeepsEachVectorsProducerAfterLaneFlip() {
        Fixture fixture = new Fixture();
        Embedding apiVector = new FingerprintedEmbedding(new float[]{1.0f, 0.0f}, API);
        Embedding localVector = new FingerprintedEmbedding(new float[]{0.0f, 1.0f}, LOCAL);

        fixture.current.set(LOCAL);
        List<String> ids = fixture.store.addAll(List.of(apiVector, localVector),
                List.of(TextSegment.from("api row"), TextSegment.from("local row")));

        assertEquals(2, ids.size());
        JsonNode vectors = fixture.exchange.last("/vectors/upsert").body().path("vectors");
        assertEquals(API.fingerprint(), vectors.get(0).path("metadata").path(EmbeddingFingerprint.META_EMB_FP).asText());
        assertEquals(LOCAL.fingerprint(), vectors.get(1).path("metadata").path(EmbeddingFingerprint.META_EMB_FP).asText());
        assertEquals(API.model(), vectors.get(0).path("metadata").path(EmbeddingFingerprint.META_EMB_MODEL).asText());
        assertEquals(LOCAL.model(), vectors.get(1).path("metadata").path(EmbeddingFingerprint.META_EMB_MODEL).asText());
    }

    @Test
    void taggedQueryAfterLaneFlipUsesProducerFingerprintAndPreservesCallerFilters() {
        Fixture fixture = new Fixture();
        Embedding queryVector = new FingerprintedEmbedding(new float[]{1.0f, 0.0f}, API);
        Filter ownerSessionRevision = new And(
                new IsEqualTo("owner", "owner-1"),
                new And(new IsEqualTo("sid", "session-1"), new IsEqualTo("revision", "rev-7")));

        fixture.current.set(LOCAL);
        EmbeddingSearchResult<TextSegment> result = fixture.store.search(EmbeddingSearchRequest.builder()
                .queryEmbedding(queryVector)
                .maxResults(3)
                .minScore(0.0)
                .filter(ownerSessionRevision)
                .build());

        assertEquals(1, result.matches().size());
        assertEquals("hit-1", result.matches().get(0).embeddingId());
        JsonNode body = fixture.exchange.last("/query").body();
        assertEquals("ns-test", body.path("namespace").asText());
        JsonNode and = body.path("filter").path("$and");
        String callerJson = and.get(0).toString();
        assertTrue(callerJson.contains("\"owner\":{\"$eq\":\"owner-1\"}"));
        assertTrue(callerJson.contains("\"sid\":{\"$eq\":\"session-1\"}"));
        assertTrue(callerJson.contains("\"revision\":{\"$eq\":\"rev-7\"}"));
        String accepted = and.get(1).path(EmbeddingFingerprint.META_EMB_FP).path("$in").toString();
        assertTrue(accepted.contains(API.fingerprint()));
        assertFalse(accepted.contains(LOCAL.fingerprint()));
    }

    @Test
    void activeApiLaneFiltersOtherSpaceBeforeInMemoryTopK() {
        Fixture fixture = new Fixture();
        var memory = new FingerprintAwareEmbeddingStore(
                new InMemoryEmbeddingStore<TextSegment>(), fixture.effective);
        String apiId = memory.add(new FingerprintedEmbedding(new float[]{0.8f, 0.6f}, API),
                TextSegment.from("api row"));
        memory.add(new FingerprintedEmbedding(new float[]{1.0f, 0.0f}, LOCAL),
                TextSegment.from("local row"));
        EmbeddingSearchRequest request = EmbeddingSearchRequest.builder()
                .queryEmbedding(new FingerprintedEmbedding(new float[]{1.0f, 0.0f}, API))
                .maxResults(1)
                .minScore(0.0)
                .build();

        assertEquals(List.of(apiId), memory.search(request).matches().stream()
                .map(match -> match.embeddingId()).toList());
    }

    @Test
    void activeApiLaneSendsOnlyItsFingerprintToPinecone() {
        Fixture fixture = new Fixture();
        EmbeddingSearchRequest request = EmbeddingSearchRequest.builder()
                .queryEmbedding(new FingerprintedEmbedding(new float[]{1.0f, 0.0f}, API))
                .maxResults(2)
                .minScore(0.0)
                .build();

        assertEquals(1, fixture.store.search(request).matches().size());
        JsonNode accepted = fixture.exchange.last("/query").body().path("filter").path("$and").get(1)
                .path(EmbeddingFingerprint.META_EMB_FP).path("$in");
        assertEquals(1, accepted.size());
        assertEquals(API.fingerprint(), accepted.get(0).asText());
    }

    @Test
    void taggedApiSearchKeepsItsSpaceEvenIfTheEffectiveLaneChangesDuringSearch() {
        Fixture fixture = new Fixture();
        var memory = new FingerprintAwareEmbeddingStore(
                new InMemoryEmbeddingStore<TextSegment>(), fixture.effective);
        String apiId = memory.add(new FingerprintedEmbedding(new float[]{0.8f, 0.6f}, API),
                TextSegment.from("api row"));
        memory.add(new FingerprintedEmbedding(new float[]{1.0f, 0.0f}, LOCAL),
                TextSegment.from("local row"));
        EmbeddingSearchRequest request = EmbeddingSearchRequest.builder()
                .queryEmbedding(new FingerprintedEmbedding(new float[]{1.0f, 0.0f}, API))
                .maxResults(2)
                .minScore(0.0)
                .build();

        fixture.current.set(API);
        fixture.readEffective.set(() -> fixture.current.getAndSet(LOCAL));
        var memoryIds = memory.search(request).matches().stream().map(match -> match.embeddingId()).toList();
        fixture.current.set(API);
        fixture.store.search(request);
        JsonNode pineconeFingerprints = fixture.exchange.last("/query").body().path("filter").path("$and").get(1)
                .path(EmbeddingFingerprint.META_EMB_FP).path("$in");

        assertEquals(List.of(apiId), memoryIds);
        assertEquals(1, pineconeFingerprints.size());
        assertEquals(API.fingerprint(), pineconeFingerprints.get(0).asText());
    }

    private static final class Fixture {
        private final AtomicReference<EmbeddingFingerprint> current = new AtomicReference<>(API);
        private final AtomicReference<Supplier<EmbeddingFingerprint>> readEffective =
                new AtomicReference<>(current::get);
        private final EffectiveEmbeddingFingerprint effective =
                new EffectiveEmbeddingFingerprint(LOCAL, () -> readEffective.get().get());
        private final FakePineconeExchange exchange = new FakePineconeExchange();
        private final PineconeVectorStoreAdapter pinecone = new PineconeVectorStoreAdapter(
                WebClient.builder().exchangeFunction(exchange).build(), props(), effective, Duration.ofSeconds(2));
        private final FingerprintAwareEmbeddingStore store = new FingerprintAwareEmbeddingStore(pinecone, effective);
    }

    private static PineconeProps props() {
        PineconeProps props = new PineconeProps();
        props.getApi().setKey("fixture-key-present");
        PineconeProps.Index index = new PineconeProps.Index();
        index.setName("unit-index");
        props.setIndex(index);
        props.setNamespace("ns-test");
        return props;
    }

    private static final class FakePineconeExchange implements ExchangeFunction {
        private final List<RecordedRequest> requests = new CopyOnWriteArrayList<>();

        @Override
        public Mono<ClientResponse> exchange(ClientRequest request) {
            try {
                String bodyText = "";
                if (!HttpMethod.GET.equals(request.method())) {
                    MockClientHttpRequest copy = new MockClientHttpRequest(request.method(), request.url());
                    request.writeTo(copy, ExchangeStrategies.withDefaults()).block(Duration.ofSeconds(2));
                    bodyText = copy.getBodyAsString().block(Duration.ofSeconds(2));
                }
                JsonNode body = bodyText == null || bodyText.isBlank() ? null : JSON.readTree(bodyText);
                requests.add(new RecordedRequest(request.method(), request.url().toString(), bodyText, body));

                String path = request.url().getPath();
                String response;
                if (HttpMethod.GET.equals(request.method()) && path.startsWith("/indexes/")) {
                    response = "{\"status\":{\"ready\":true},\"dimension\":2,\"metric\":\"cosine\","
                            + "\"vector_type\":\"dense\",\"host\":\"unit-test.pinecone.io\"}";
                } else if (path.endsWith("/vectors/upsert")) {
                    response = "{\"upsertedCount\":" + body.path("vectors").size() + "}";
                } else if (path.endsWith("/query")) {
                    response = queryResponse();
                } else {
                    response = "{}";
                }
                return Mono.just(ClientResponse.create(HttpStatus.OK)
                        .header(HttpHeaders.CONTENT_TYPE, MediaType.APPLICATION_JSON_VALUE)
                        .body(response)
                        .build());
            } catch (Exception error) {
                return Mono.error(error);
            }
        }

        private RecordedRequest last(String pathSuffix) {
            return requests.stream()
                    .filter(request -> request.url().endsWith(pathSuffix))
                    .reduce((first, second) -> second)
                    .orElseThrow(() -> new AssertionError("no request captured for " + pathSuffix));
        }
    }

    private static String queryResponse() throws Exception {
        return JSON.writeValueAsString(Map.of("matches", List.of(Map.of(
                "id", "hit-1",
                "score", 1.0,
                "metadata", Map.of(
                        "text_segment", "producer hit",
                        EmbeddingFingerprint.META_EMB_FP, API.fingerprint(),
                        EmbeddingFingerprint.META_EMB_PROVIDER, API.provider(),
                        EmbeddingFingerprint.META_EMB_MODEL, API.model(),
                        EmbeddingFingerprint.META_EMB_DIM, API.dimensions(),
                        "owner", "owner-1",
                        "sid", "session-1",
                        "revision", "rev-7")))));
    }

    private record RecordedRequest(HttpMethod method, String url, String bodyText, JsonNode body) {
    }
}
