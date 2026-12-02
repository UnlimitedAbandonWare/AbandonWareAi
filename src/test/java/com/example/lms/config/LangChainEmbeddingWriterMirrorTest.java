package com.example.lms.config;

import com.example.lms.service.vector.UpstashVectorStoreAdapter;
import com.example.lms.vector.EmbeddingFingerprint;
import com.example.lms.vector.FingerprintedEmbedding;
import dev.langchain4j.data.embedding.Embedding;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.store.embedding.EmbeddingStore;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.ObjectProvider;

import java.util.List;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.mockito.ArgumentMatchers.argThat;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.ArgumentMatchers.same;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

class LangChainEmbeddingWriterMirrorTest {
    private final EmbeddingFingerprint local = EmbeddingFingerprint.laneView("ollama", "local-fixture", 2, null);
    private final EmbeddingFingerprint api = EmbeddingFingerprint.laneView("openai", "api-fixture", 2, local);
    private final Embedding apiVector = new FingerprintedEmbedding(new float[]{1, 0}, api);
    private final Embedding localVector = new FingerprintedEmbedding(new float[]{0, 1}, local);
    private final TextSegment segment = TextSegment.from("test passage");
    private final UpstashVectorStoreAdapter mirror = mock(UpstashVectorStoreAdapter.class);
    private EmbeddingStore<TextSegment> writer;
    private EmbeddingStore<TextSegment> store;

    @BeforeEach
    @SuppressWarnings("unchecked")
    void routeToWriterWithMirror() {
        writer = mock(EmbeddingStore.class);
        ObjectProvider<EmbeddingStore<TextSegment>> provider = mock(ObjectProvider.class);
        when(provider.getIfAvailable()).thenReturn(writer);
        when(mirror.isWriteEnabled()).thenReturn(true);
        // The current lane is already local when the previously generated API vector is written.
        store = new LangChainConfig(null, null).embeddingStore(mirror, provider, local, null, "pinecone");
        segment.metadata().put("documentId", "fixture");
    }

    @Test
    void singleWriteAndMirrorKeepProducerAfterLaneChanges() {
        when(writer.add(eq(apiVector), argThat(value -> matches(value, api)))).thenReturn("api-id");

        assertEquals("api-id", store.add(apiVector, segment));
        verify(writer).add(same(apiVector), argThat(value -> matches(value, api)));
        verify(mirror).add(eq("api-id"), same(apiVector), argThat(value -> matches(value, api)));
    }

    @Test
    void generatedAndExplicitIdBatchesKeepEachVectorsProducer() {
        var vectors = List.of(apiVector, localVector);
        var ids = List.of("first", "second");
        when(writer.addAll(eq(vectors), argThat(this::matchesBatch))).thenReturn(ids);

        assertEquals(ids, store.addAll(vectors, List.of(segment, segment)));
        store.addAll(ids, vectors, List.of(segment, segment));

        verify(writer).addAll(eq(vectors), argThat(this::matchesBatch));
        verify(writer).addAll(eq(ids), eq(vectors), argThat(this::matchesBatch));
        verify(mirror, org.mockito.Mockito.times(2)).add(eq("first"), same(apiVector),
                argThat(value -> matches(value, api)));
        verify(mirror, org.mockito.Mockito.times(2)).add(eq("second"), same(localVector),
                argThat(value -> matches(value, local)));
    }

    @Test
    void untaggedVectorUsesTheConfiguredFallback() {
        var untagged = new Embedding(new float[]{0, 1});
        when(writer.add(eq(untagged), argThat(value -> matches(value, local)))).thenReturn("legacy-id");

        assertEquals("legacy-id", store.add(untagged, segment));
        verify(mirror).add(eq("legacy-id"), same(untagged), argThat(value -> matches(value, local)));
    }

    private boolean matchesBatch(List<TextSegment> values) {
        return values != null && values.size() == 2 && matches(values.get(0), api) && matches(values.get(1), local);
    }

    private static boolean matches(TextSegment value, EmbeddingFingerprint fp) {
        if (value == null || !"test passage".equals(value.text())) {
            return false;
        }
        var fields = value.metadata().toMap();
        return fp.fingerprint().equals(fields.get(EmbeddingFingerprint.META_EMB_FP))
                && fp.embId().equals(fields.get(EmbeddingFingerprint.META_EMB_ID))
                && fp.provider().equals(fields.get(EmbeddingFingerprint.META_EMB_PROVIDER))
                && fp.model().equals(fields.get(EmbeddingFingerprint.META_EMB_MODEL))
                && Integer.valueOf(fp.dimensions()).equals(fields.get(EmbeddingFingerprint.META_EMB_DIM))
                && "fixture".equals(fields.get("documentId"));
    }
}
