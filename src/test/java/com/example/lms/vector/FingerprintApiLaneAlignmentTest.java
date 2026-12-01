package com.example.lms.vector;

import com.example.lms.config.LangChainConfig;
import com.example.lms.service.embedding.ApiLaneEmbeddingModel;
import dev.langchain4j.data.document.Metadata;
import dev.langchain4j.data.embedding.Embedding;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.exception.HttpException;
import dev.langchain4j.model.embedding.EmbeddingModel;
import dev.langchain4j.model.output.Response;
import dev.langchain4j.store.embedding.EmbeddingMatch;
import dev.langchain4j.store.embedding.EmbeddingSearchRequest;
import dev.langchain4j.store.embedding.inmemory.InMemoryEmbeddingStore;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;

import java.util.List;
import java.util.concurrent.atomic.AtomicReference;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertSame;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

/**
 * fp stamp/filter must follow the model that actually produced the vector:
 * query-embed API lane serving -> openai|text-embedding-3-small|1536 space;
 * lane refused or tripped (401/403/429) -> configured local fp. Covers the
 * ollama-boot + lane-serving regression where the static ollama fp dropped
 * valid openai-space hits (Pinecone ns rag-openai-3-small-v1).
 */
class FingerprintApiLaneAlignmentTest {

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

    private static EmbeddingSearchRequest req(Embedding v) {
        return EmbeddingSearchRequest.builder().queryEmbedding(v).maxResults(5).minScore(0.0d).build();
    }

    @Test
    void laneServingKeepsApiSpaceHit() {
        EmbeddingFingerprint local = localFp();
        EmbeddingFingerprint api = EmbeddingFingerprint.laneView("openai", "text-embedding-3-small", 1536, local);
        EmbeddingModel apiModel = mock(EmbeddingModel.class);
        EmbeddingModel localModel = mock(EmbeddingModel.class);
        Embedding v = Embedding.from(new float[1536]);
        when(apiModel.embed(any(TextSegment.class))).thenReturn(Response.from(v));
        var lane = new ApiLaneEmbeddingModel("query-embed-api", apiModel, localModel);
        lane.embed(TextSegment.from("q"));

        var base = new InMemoryEmbeddingStore<TextSegment>();
        base.add(v, TextSegment.from("api-space hit",
                Metadata.from(EmbeddingFingerprint.META_EMB_FP, api.fingerprint())));
        var store = new FingerprintAwareEmbeddingStore(base,
                new EffectiveEmbeddingFingerprint(local, () -> lane.isLaneDown() ? local : api));

        List<EmbeddingMatch<TextSegment>> matches = store.search(req(v)).matches();
        assertEquals(1, matches.size(), "lane-served openai-space query must keep openai-stamped hits");
        assertEquals("api-space hit", matches.get(0).embedded().text());
    }

    @Test
    void laneTrippedRevertsToLocalFingerprint() {
        EmbeddingFingerprint local = localFp();
        EmbeddingFingerprint api = EmbeddingFingerprint.laneView("openai", "text-embedding-3-small", 1536, local);
        EmbeddingModel apiModel = mock(EmbeddingModel.class);
        EmbeddingModel localModel = mock(EmbeddingModel.class);
        Embedding v = Embedding.from(new float[1536]);
        when(apiModel.embed(any(TextSegment.class))).thenThrow(new HttpException(401, "unauthorized"));
        when(localModel.embed(any(TextSegment.class))).thenReturn(Response.from(v));
        var lane = new ApiLaneEmbeddingModel("query-embed-api", apiModel, localModel);
        lane.embed(TextSegment.from("q"));

        var base = new InMemoryEmbeddingStore<TextSegment>();
        base.add(v, TextSegment.from("api-space hit",
                Metadata.from(EmbeddingFingerprint.META_EMB_FP, api.fingerprint())));
        base.add(v, TextSegment.from("local-space hit",
                Metadata.from(EmbeddingFingerprint.META_EMB_FP, local.fingerprint())));
        var store = new FingerprintAwareEmbeddingStore(base,
                new EffectiveEmbeddingFingerprint(local, () -> lane.isLaneDown() ? local : api));

        List<EmbeddingMatch<TextSegment>> matches = store.search(req(v)).matches();
        assertEquals(1, matches.size(), "tripped lane must query the local space only");
        assertEquals("local-space hit", matches.get(0).embedded().text());
    }

    @Test
    void stampFollowsServingLane() {
        EmbeddingFingerprint local = localFp();
        EmbeddingFingerprint api = EmbeddingFingerprint.laneView("openai", "text-embedding-3-small", 1536, local);
        Embedding v = Embedding.from(new float[1536]);

        var laneUp = new ApiLaneEmbeddingModel("query-embed-api", mock(EmbeddingModel.class), mock(EmbeddingModel.class));
        var base1 = new InMemoryEmbeddingStore<TextSegment>();
        var store1 = new FingerprintAwareEmbeddingStore(base1,
                new EffectiveEmbeddingFingerprint(local, () -> laneUp.isLaneDown() ? local : api));
        store1.add(v, TextSegment.from("served write"));
        var stampedApi = base1.search(req(v)).matches().get(0).embedded().metadata().toMap();
        assertEquals(api.fingerprint(), stampedApi.get(EmbeddingFingerprint.META_EMB_FP));
        assertEquals("openai", stampedApi.get(EmbeddingFingerprint.META_EMB_PROVIDER));
        assertEquals("text-embedding-3-small", stampedApi.get(EmbeddingFingerprint.META_EMB_MODEL));

        EmbeddingModel failingApi = mock(EmbeddingModel.class);
        EmbeddingModel localModel = mock(EmbeddingModel.class);
        when(failingApi.embed(any(TextSegment.class))).thenThrow(new HttpException(403, "forbidden"));
        when(localModel.embed(any(TextSegment.class))).thenReturn(Response.from(v));
        var laneDown = new ApiLaneEmbeddingModel("query-embed-api", failingApi, localModel);
        laneDown.embed(TextSegment.from("q"));

        var base2 = new InMemoryEmbeddingStore<TextSegment>();
        var store2 = new FingerprintAwareEmbeddingStore(base2,
                new EffectiveEmbeddingFingerprint(local, () -> laneDown.isLaneDown() ? local : api));
        store2.add(v, TextSegment.from("fallback write"));
        var stampedLocal = base2.search(req(v)).matches().get(0).embedded().metadata().toMap();
        assertEquals(local.fingerprint(), stampedLocal.get(EmbeddingFingerprint.META_EMB_FP));
        assertEquals("ollama", stampedLocal.get(EmbeddingFingerprint.META_EMB_PROVIDER));
    }

    @Test
    void configEffectiveFingerprintTracksLaneState() {
        LangChainConfig c = new LangChainConfig(null, null);
        ReflectionTestUtils.setField(c, "embeddingApiLaneProvider", "openai");
        ReflectionTestUtils.setField(c, "embeddingApiLaneModel", "text-embedding-3-small");
        ReflectionTestUtils.setField(c, "embeddingApiLaneDimensions", 1536);
        EmbeddingFingerprint local = localFp();

        EmbeddingFingerprint eff = ReflectionTestUtils.invokeMethod(c, "effectiveEmbeddingFingerprint", local);
        assertSame(local, eff, "no lane wired -> local fp");

        EmbeddingModel apiModel = mock(EmbeddingModel.class);
        EmbeddingModel localModel = mock(EmbeddingModel.class);
        Embedding v = Embedding.from(new float[1536]);
        when(apiModel.embed(any(TextSegment.class))).thenReturn(Response.from(v));
        var lane = new ApiLaneEmbeddingModel("query-embed-api", apiModel, localModel);
        @SuppressWarnings("unchecked")
        AtomicReference<ApiLaneEmbeddingModel> ref =
                (AtomicReference<ApiLaneEmbeddingModel>) ReflectionTestUtils.getField(c, "queryEmbedApiLaneRef");
        ref.set(lane);

        eff = ReflectionTestUtils.invokeMethod(c, "effectiveEmbeddingFingerprint", local);
        assertEquals("openai|text-embedding-3-small|1536", eff.fingerprint(),
                "lane serving -> api lane fp (Pinecone ns rag-openai-3-small-v1)");

        when(apiModel.embed(any(TextSegment.class))).thenThrow(new HttpException(429, "rate limited"));
        when(localModel.embed(any(TextSegment.class))).thenReturn(Response.from(v));
        lane.embed(TextSegment.from("q"));

        eff = ReflectionTestUtils.invokeMethod(c, "effectiveEmbeddingFingerprint", local);
        assertSame(local, eff, "tripped lane -> local fp");
    }
}
