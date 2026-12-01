package com.example.lms.vector;

import com.example.lms.service.embedding.ApiLaneEmbeddingModel;
import dev.langchain4j.data.embedding.Embedding;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.exception.HttpException;
import dev.langchain4j.model.embedding.EmbeddingModel;
import dev.langchain4j.model.output.Response;
import dev.langchain4j.store.embedding.EmbeddingSearchRequest;
import dev.langchain4j.store.embedding.EmbeddingSearchResult;
import dev.langchain4j.store.embedding.EmbeddingStore;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;

import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.List;
import java.util.Queue;

import static org.junit.jupiter.api.Assertions.assertEquals;

/**
 * Embed-to-add race pin (judge11 VERDICTS Group D): the query-embed API lane
 * can trip between the embed call that produced a vector and the store.add
 * that stamps the segment. The stamp must be the fingerprint of the model
 * that actually produced the vector, not the lane state at add time.
 */
class EmbedAddRaceFingerprintTest {

    private static EmbeddingFingerprint localFp() {
        EmbeddingFingerprint f = new EmbeddingFingerprint();
        ReflectionTestUtils.setField(f, "provider", "ollama");
        ReflectionTestUtils.setField(f, "legacyProvider", "");
        ReflectionTestUtils.setField(f, "model", "qwen3-embedding:4b");
        ReflectionTestUtils.setField(f, "dimensions", 1536);
        ReflectionTestUtils.setField(f, "normalization", "SLICE_TO_CONFIGURED_DIM");
        ReflectionTestUtils.setField(f, "enabled", true);
        ReflectionTestUtils.setField(f, "allowLegacy", false);
        ReflectionTestUtils.setField(f, "bypassIfMetadataMissing", true);
        return f;
    }

    /** Records the stamped segments the store hands to its delegate. */
    static final class RecordingStore implements EmbeddingStore<TextSegment> {
        TextSegment last;
        List<TextSegment> lastBatch;

        @Override
        public String add(Embedding embedding) {
            return "id";
        }

        @Override
        public void add(String id, Embedding embedding) {
        }

        @Override
        public String add(Embedding embedding, TextSegment embedded) {
            last = embedded;
            return "id";
        }

        @Override
        public List<String> addAll(List<Embedding> embeddings) {
            return List.of("id");
        }

        @Override
        public void addAll(List<String> ids, List<Embedding> embeddings, List<TextSegment> embedded) {
            lastBatch = embedded;
        }

        @Override
        public EmbeddingSearchResult<TextSegment> search(EmbeddingSearchRequest request) {
            return new EmbeddingSearchResult<>(List.of());
        }
    }

    /** Replays a scripted queue from embedAll: a Response to return, or a RuntimeException to throw. */
    static final class ScriptedModel implements EmbeddingModel {
        private final Queue<Object> script = new ArrayDeque<>();

        ScriptedModel script(Object step) {
            script.add(step);
            return this;
        }

        @Override
        @SuppressWarnings("unchecked")
        public Response<List<Embedding>> embedAll(List<TextSegment> segments) {
            Object step = script.poll();
            if (step instanceof RuntimeException re) {
                throw re;
            }
            return (Response<List<Embedding>>) step;
        }
    }

    private static Response<List<Embedding>> ok(float[] v, int n) {
        List<Embedding> list = new ArrayList<>();
        for (int i = 0; i < n; i++) {
            list.add(Embedding.from(v));
        }
        return Response.from(list);
    }

    private static String stampedFp(TextSegment seg) {
        return String.valueOf(seg.metadata().toMap().get(EmbeddingFingerprint.META_EMB_FP));
    }

    /**
     * Builds the lane the way production wiring does. The
     * (name, api, local, apiFp, localFp) constructor exists once the fix is
     * applied; pre-fix sources fall back to the legacy 3-arg ctor so the same
     * file demonstrates RED (unstamped producer) and GREEN.
     */
    private static ApiLaneEmbeddingModel lane(EmbeddingModel api, EmbeddingModel local,
            EmbeddingFingerprint apiFp, EmbeddingFingerprint localFp) {
        try {
            return ApiLaneEmbeddingModel.class
                    .getConstructor(String.class, EmbeddingModel.class, EmbeddingModel.class,
                            EmbeddingFingerprint.class, EmbeddingFingerprint.class)
                    .newInstance("query-embed-api", api, local, apiFp, localFp);
        } catch (NoSuchMethodException e) {
            return new ApiLaneEmbeddingModel("query-embed-api", api, local);
        } catch (ReflectiveOperationException e) {
            throw new IllegalStateException(e);
        }
    }

    @Test
    void laneTripBetweenEmbedAndAdd_stampsProducerFp() {
        EmbeddingFingerprint local = localFp();
        EmbeddingFingerprint api = EmbeddingFingerprint.laneView("openai", "text-embedding-3-small", 1536, local);

        float[] vec = new float[1536];
        ScriptedModel apiModel = new ScriptedModel()
                .script(ok(vec, 1))
                .script(new HttpException(401, "unauthorized"));
        ScriptedModel localModel = new ScriptedModel().script(ok(vec, 1));
        ApiLaneEmbeddingModel lane = lane(apiModel, localModel, api, local);

        EffectiveEmbeddingFingerprint eff = new EffectiveEmbeddingFingerprint(local,
                () -> lane.isLaneDown() ? local : api);
        RecordingStore rec = new RecordingStore();
        FingerprintAwareEmbeddingStore store = new FingerprintAwareEmbeddingStore(rec, eff);

        // Lane serving: API produces the vector that will be stored.
        Embedding produced = lane.embed("doc").content();
        // A later call trips the lane (401) before the first vector is stored.
        lane.embed("other");

        store.add(produced, TextSegment.from("s"));

        assertEquals(api.fingerprint(), stampedFp(rec.last),
                "stamp must be the fp of the model that produced the vector, not the post-trip effective fp");
    }

    @Test
    void laneDownBeforeEmbed_stampsLocalFp() {
        EmbeddingFingerprint local = localFp();
        EmbeddingFingerprint api = EmbeddingFingerprint.laneView("openai", "text-embedding-3-small", 1536, local);

        float[] vec = new float[1536];
        ScriptedModel apiModel = new ScriptedModel().script(new HttpException(401, "unauthorized"));
        ScriptedModel localModel = new ScriptedModel().script(ok(vec, 1)).script(ok(vec, 1));
        ApiLaneEmbeddingModel lane = lane(apiModel, localModel, api, local);

        EffectiveEmbeddingFingerprint eff = new EffectiveEmbeddingFingerprint(local,
                () -> lane.isLaneDown() ? local : api);
        RecordingStore rec = new RecordingStore();
        FingerprintAwareEmbeddingStore store = new FingerprintAwareEmbeddingStore(rec, eff);

        // First call trips the lane; the local fallback produces this vector.
        Embedding produced = lane.embed("doc").content();
        store.add(produced, TextSegment.from("s"));

        assertEquals(local.fingerprint(), stampedFp(rec.last),
                "local-produced vector keeps the local fp");
    }

    @Test
    void decoratedBatch_keepsProducerFpThroughCacheDecorator() {
        EmbeddingFingerprint local = localFp();
        EmbeddingFingerprint api = EmbeddingFingerprint.laneView("openai", "text-embedding-3-small", 1536, local);

        float[] vec = new float[1536];
        List<TextSegment> segs = List.of(TextSegment.from("a"), TextSegment.from("b"));
        ScriptedModel apiModel = new ScriptedModel()
                .script(ok(vec, 2))
                .script(new HttpException(401, "unauthorized"));
        ScriptedModel localModel = new ScriptedModel().script(ok(vec, 1));
        ApiLaneEmbeddingModel lane = lane(apiModel, localModel, api, local);

        EffectiveEmbeddingFingerprint eff = new EffectiveEmbeddingFingerprint(local,
                () -> lane.isLaneDown() ? local : api);
        // Production write path fronts the lane with the shared cache decorator.
        com.example.lms.service.embedding.DecoratingEmbeddingModel model =
                new com.example.lms.service.embedding.DecoratingEmbeddingModel(
                        lane, null, java.time.Duration.ofMinutes(15), eff);
        RecordingStore rec = new RecordingStore();
        FingerprintAwareEmbeddingStore store = new FingerprintAwareEmbeddingStore(rec, eff);

        List<Embedding> produced = model.embedAll(segs).content();
        lane.embed("other");

        store.addAll(produced, segs);

        assertEquals(2, rec.lastBatch.size());
        for (TextSegment s : rec.lastBatch) {
            assertEquals(api.fingerprint(), stampedFp(s),
                    "decorator must carry the producer fp through to the store stamp");
        }
    }

    @Test
    void batchTripBetweenEmbedAllAndAddAll_stampsProducerFpPerItem() {
        EmbeddingFingerprint local = localFp();
        EmbeddingFingerprint api = EmbeddingFingerprint.laneView("openai", "text-embedding-3-small", 1536, local);

        float[] vec = new float[1536];
        List<TextSegment> segs = List.of(TextSegment.from("a"), TextSegment.from("b"));
        ScriptedModel apiModel = new ScriptedModel()
                .script(ok(vec, 2))
                .script(new HttpException(401, "unauthorized"));
        ScriptedModel localModel = new ScriptedModel().script(ok(vec, 1));
        ApiLaneEmbeddingModel lane = lane(apiModel, localModel, api, local);

        EffectiveEmbeddingFingerprint eff = new EffectiveEmbeddingFingerprint(local,
                () -> lane.isLaneDown() ? local : api);
        RecordingStore rec = new RecordingStore();
        FingerprintAwareEmbeddingStore store = new FingerprintAwareEmbeddingStore(rec, eff);

        List<Embedding> produced = lane.embedAll(segs).content();
        lane.embed("other");

        store.addAll(produced, segs);

        assertEquals(2, rec.lastBatch.size());
        for (TextSegment s : rec.lastBatch) {
            assertEquals(api.fingerprint(), stampedFp(s),
                    "batch item must carry the producing model's fp, not the post-trip effective fp");
        }
    }
}
