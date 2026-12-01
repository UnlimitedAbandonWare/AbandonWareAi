package com.example.lms.vector;

import dev.langchain4j.data.document.Metadata;
import dev.langchain4j.data.embedding.Embedding;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.store.embedding.EmbeddingMatch;
import dev.langchain4j.store.embedding.EmbeddingSearchRequest;
import dev.langchain4j.store.embedding.inmemory.InMemoryEmbeddingStore;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;

import java.util.List;

import static org.junit.jupiter.api.Assertions.assertEquals;

/**
 * Legacy mis-stamp compat: vectors produced by the query-embed API lane during
 * the judge10->judge11 window were stamped with the static local fp
 * (ollama|qwen3-embedding:4b|1536) although they live in the
 * openai|text-embedding-3-small|1536 space (Pinecone ns rag-openai-3-small-v1).
 * While the lane serves, those segments must still hit; once the lane is down
 * the openai-stamped ones must drop (true cross-space). Regression pin for
 * FingerprintAwareEmbeddingStore + EffectiveEmbeddingFingerprint compat.
 */
class LegacyOllamaStampCompatTest {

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
    void laneServingKeepsLegacyLocalStampedHit() {
        EmbeddingFingerprint local = localFp();
        EmbeddingFingerprint api = EmbeddingFingerprint.laneView("openai", "text-embedding-3-small", 1536, local);
        Embedding v = Embedding.from(new float[1536]);

        var base = new InMemoryEmbeddingStore<TextSegment>();
        // Segment written during the mis-stamp window: api-space vector,
        // ollama-space stamp.
        base.add(v, TextSegment.from("legacy lane-vector hit",
                Metadata.from(EmbeddingFingerprint.META_EMB_FP, local.fingerprint())));
        var store = new FingerprintAwareEmbeddingStore(base,
                new EffectiveEmbeddingFingerprint(local, () -> api));

        List<EmbeddingMatch<TextSegment>> matches = store.search(req(v)).matches();
        assertEquals(1, matches.size(),
                "lane-served openai-space query must keep ollama-stamped lane-era vectors");
        assertEquals("legacy lane-vector hit", matches.get(0).embedded().text());
    }

    @Test
    void laneServingAlsoKeepsApiStampedHit() {
        EmbeddingFingerprint local = localFp();
        EmbeddingFingerprint api = EmbeddingFingerprint.laneView("openai", "text-embedding-3-small", 1536, local);
        Embedding v = Embedding.from(new float[1536]);

        var base = new InMemoryEmbeddingStore<TextSegment>();
        base.add(v, TextSegment.from("api-space hit",
                Metadata.from(EmbeddingFingerprint.META_EMB_FP, api.fingerprint())));
        var store = new FingerprintAwareEmbeddingStore(base,
                new EffectiveEmbeddingFingerprint(local, () -> api));

        List<EmbeddingMatch<TextSegment>> matches = store.search(req(v)).matches();
        assertEquals(1, matches.size(), "exact fp match must still hit (control)");
    }

    @Test
    void laneDownStillDropsApiStampedHit() {
        EmbeddingFingerprint local = localFp();
        EmbeddingFingerprint api = EmbeddingFingerprint.laneView("openai", "text-embedding-3-small", 1536, local);
        Embedding v = Embedding.from(new float[1536]);

        var base = new InMemoryEmbeddingStore<TextSegment>();
        base.add(v, TextSegment.from("api-space hit",
                Metadata.from(EmbeddingFingerprint.META_EMB_FP, api.fingerprint())));
        base.add(v, TextSegment.from("local-space hit",
                Metadata.from(EmbeddingFingerprint.META_EMB_FP, local.fingerprint())));
        // Lane tripped -> effective fp is the configured local one; true
        // cross-space (openai-stamped) hits must keep being dropped.
        var store = new FingerprintAwareEmbeddingStore(base,
                new EffectiveEmbeddingFingerprint(local, () -> local));

        List<EmbeddingMatch<TextSegment>> matches = store.search(req(v)).matches();
        assertEquals(1, matches.size(), "lane down -> local space only");
        assertEquals("local-space hit", matches.get(0).embedded().text());
    }
}
