package com.example.lms.service.embedding;

import com.example.lms.vector.EmbeddingFingerprint;
import com.example.lms.vector.FingerprintedEmbedding;
import dev.langchain4j.data.embedding.Embedding;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.exception.HttpException;
import dev.langchain4j.model.embedding.EmbeddingModel;
import dev.langchain4j.model.output.Response;
import org.junit.jupiter.api.Test;

import java.time.Duration;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.atomic.AtomicInteger;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

class DecoratingEmbeddingCacheIdentityTest {

    private static final EmbeddingFingerprint LOCAL =
            EmbeddingFingerprint.laneView("ollama", "local-cache-test", 2, null);
    private static final EmbeddingFingerprint API =
            EmbeddingFingerprint.laneView("openai", "api-cache-test", 2, LOCAL);

    @Test
    void api500FallbackDoesNotPoisonNextSingleCacheHit() {
        ScriptedEmbeddingModel api = new ScriptedEmbeddingModel(new float[]{1.0f, 0.0f});
        ScriptedEmbeddingModel local = new ScriptedEmbeddingModel(new float[]{0.0f, 1.0f});
        api.failWithHttp500 = true;
        DecoratingEmbeddingModel model = decoratingModel(api, local);

        Embedding first = model.embed("same query").content();
        Embedding second = model.embed("same query").content();

        assertProducer(first, LOCAL);
        assertProducer(second, LOCAL);
        assertEquals(2, api.embedAllCalls.get(), "HTTP 500 fallback must not be reused as an API cache hit");
        assertEquals(2, local.embedAllCalls.get(), "the mismatched local vector must be recomputed, not cached under the API key");
    }

    @Test
    void apiProducerIsPreservedOnSingleCacheHit() {
        ScriptedEmbeddingModel api = new ScriptedEmbeddingModel(new float[]{1.0f, 0.0f});
        ScriptedEmbeddingModel local = new ScriptedEmbeddingModel(new float[]{0.0f, 1.0f});
        DecoratingEmbeddingModel model = decoratingModel(api, local);

        Embedding first = model.embed("cacheable query").content();
        Embedding second = model.embed("cacheable query").content();

        assertProducer(first, API);
        assertProducer(second, API);
        assertEquals(1, api.embedAllCalls.get());
        assertEquals(0, local.embedAllCalls.get());
    }

    @Test
    void mixedBatchHitAndFallbackMissKeepDistinctProducers() {
        ScriptedEmbeddingModel api = new ScriptedEmbeddingModel(new float[]{1.0f, 0.0f});
        ScriptedEmbeddingModel local = new ScriptedEmbeddingModel(new float[]{0.0f, 1.0f});
        DecoratingEmbeddingModel model = decoratingModel(api, local);
        TextSegment cached = TextSegment.from("cached segment");
        TextSegment fallbackOnly = TextSegment.from("fallback-only segment");

        List<Embedding> primed = model.embedAll(List.of(cached)).content();
        assertProducer(primed.get(0), API);
        assertEquals(1, api.embedAllCalls.get());

        api.failWithHttp500 = true;
        List<TextSegment> mixed = List.of(cached, fallbackOnly);
        List<Embedding> firstRound = model.embedAll(mixed).content();
        List<Embedding> secondRound = model.embedAll(mixed).content();

        assertProducer(firstRound.get(0), API);
        assertProducer(firstRound.get(1), LOCAL);
        assertProducer(secondRound.get(0), API);
        assertProducer(secondRound.get(1), LOCAL);
        assertEquals(3, api.embedAllCalls.get(),
                "the cached hit stays cached, but the local fallback miss must be recomputed on the repeat batch");
        assertEquals(2, local.embedAllCalls.get(),
                "the repeat batch may recompute only the fallback miss; the API hit must not be recomputed");
    }

    private static DecoratingEmbeddingModel decoratingModel(ScriptedEmbeddingModel api, ScriptedEmbeddingModel local) {
        ApiLaneEmbeddingModel lane = new ApiLaneEmbeddingModel("cache-identity-test", api, local, API, LOCAL);
        return new DecoratingEmbeddingModel(lane, new EmbeddingCache.InMemory(), Duration.ofMinutes(5), API);
    }

    private static void assertProducer(Embedding embedding, EmbeddingFingerprint expected) {
        assertTrue(embedding instanceof FingerprintedEmbedding,
                "expected a producer-tagged embedding but got " + (embedding == null ? "null" : embedding.getClass().getName()));
        EmbeddingFingerprint actual = ((FingerprintedEmbedding) embedding).producer();
        assertEquals(expected.fingerprint(), actual == null ? null : actual.fingerprint());
    }

    private static final class ScriptedEmbeddingModel implements EmbeddingModel {
        private final float[] vector;
        private final AtomicInteger embedAllCalls = new AtomicInteger();
        private volatile boolean failWithHttp500;

        private ScriptedEmbeddingModel(float[] vector) {
            this.vector = vector.clone();
        }

        @Override
        public Response<List<Embedding>> embedAll(List<TextSegment> textSegments) {
            embedAllCalls.incrementAndGet();
            if (failWithHttp500) {
                throw new HttpException(500, "scripted embedding API failure");
            }
            List<Embedding> out = new ArrayList<>(textSegments.size());
            for (int i = 0; i < textSegments.size(); i++) {
                out.add(Embedding.from(vector.clone()));
            }
            return Response.from(out);
        }
    }
}
