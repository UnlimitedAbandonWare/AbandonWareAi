package com.example.lms.service.embedding;

import com.example.lms.vector.EmbeddingFingerprint;
import com.example.lms.vector.FingerprintAwareEmbeddingStore;
import com.fasterxml.jackson.databind.ObjectMapper;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.store.embedding.EmbeddingSearchRequest;
import dev.langchain4j.store.embedding.inmemory.InMemoryEmbeddingStore;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.web.reactive.function.client.WebClient;

import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertArrayEquals;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;

class OllamaEmbeddingNormalizationTest {

    @Test
    void slicesThePrefixBeforeNormalizingToUnitLength() {
        var model = model("SLICE_AND_L2");

        assertArrayEquals(new float[]{0.6f, 0.8f},
                normalize(model, new float[]{3, 4, 12}), 1.0e-6f);
        assertArrayEquals(new float[]{0.6f, 0.8f},
                normalize(model, new float[]{3, 4}), 1.0e-6f);
    }

    @Test
    void rejectsNonFiniteVectorsAndZeroNormPrefixes() {
        var model = model("SLICE_AND_L2");

        assertThrows(IllegalStateException.class, () -> normalize(model, new float[]{0, 0, 3}));
        assertThrows(IllegalStateException.class, () -> normalize(model, new float[]{3, Float.NaN, 1}));
        assertThrows(IllegalStateException.class, () -> normalize(model, new float[]{3, 4, Float.POSITIVE_INFINITY}));
    }

    @Test
    void refusesUnderflowEvenWhenLegacyPaddingIsEnabled() {
        var model = model("SLICE_AND_L2");
        ReflectionTestUtils.setField(model, "allowZeroPad", true);

        assertThrows(IllegalStateException.class, () -> normalize(model, new float[]{3}));
    }

    @Test
    void requiresNativeWidthAndDoesNotAskOllamaToSlice() {
        var model = model("SLICE_AND_L2");
        ReflectionTestUtils.setField(model, "providerRawDimensions", 3);
        ReflectionTestUtils.setField(model, "dimensionsOptionEnabled", true);
        Map<?, ?> body = ReflectionTestUtils.invokeMethod(model, "buildEmbedBody", "query", 2, "5m");

        assertFalse(body.containsKey("dimensions"));
        assertThrows(IllegalStateException.class, () -> normalize(model, new float[]{3, 4}));
    }

    @Test
    void validatesStrictModeAgainstTheNativeWidthBeforeSlicing() {
        var model = model("SLICE_AND_L2");
        ReflectionTestUtils.setField(model, "providerRawDimensions", 3);
        ReflectionTestUtils.setField(model, "dimensionGuardMode", "STRICT");

        assertArrayEquals(new float[]{0.6f, 0.8f},
                normalize(model, new float[]{3, 4, 12}), 1.0e-6f);
        assertThrows(IllegalStateException.class, () -> normalize(model, new float[]{3, 4}));
    }

    @Test
    void localL2DoesNotChangeTheOpenAiLaneIdentity() {
        var local = new EmbeddingFingerprint();
        ReflectionTestUtils.setField(local, "provider", "ollama");
        ReflectionTestUtils.setField(local, "model", "qwen3-embedding:4b");
        ReflectionTestUtils.setField(local, "dimensions", 1536);
        String legacyLocal = local.fingerprint();
        String legacyApi = EmbeddingFingerprint.laneView("openai", "text-embedding-3-small", 1536, local).fingerprint();

        ReflectionTestUtils.setField(local, "normalization", "SLICE_AND_L2");

        assertNotEquals(legacyLocal, local.fingerprint());
        assertEquals(legacyApi, EmbeddingFingerprint.laneView("openai", "text-embedding-3-small", 1536, local).fingerprint());
    }

    @Test
    @EnabledIfEnvironmentVariable(named = "AWX_TEST_OLLAMA_EMBED_8B", matches = "true")
    void ranksARealOllamaQueryInAnIsolated512DimensionalIndex() {
        String tag = "awx-bench-qwen3-8b:q5_k_m";
        var model = model("SLICE_AND_L2");
        ReflectionTestUtils.setField(model, "provider", "ollama");
        ReflectionTestUtils.setField(model, "apiUrl", "http://127.0.0.1:21436/api/embed");
        ReflectionTestUtils.setField(model, "model", tag);
        ReflectionTestUtils.setField(model, "timeoutSec", 30);
        ReflectionTestUtils.setField(model, "dimensions", 512);
        ReflectionTestUtils.setField(model, "providerRawDimensions", 4096);
        ReflectionTestUtils.setField(model, "dimensionGuardMode", "STRICT");
        ReflectionTestUtils.setField(model, "ollamaKeepAlive", "5m");

        var fingerprint = new EmbeddingFingerprint();
        ReflectionTestUtils.setField(fingerprint, "provider", "ollama");
        ReflectionTestUtils.setField(fingerprint, "model", tag);
        ReflectionTestUtils.setField(fingerprint, "dimensions", 512);
        ReflectionTestUtils.setField(fingerprint, "normalization", "SLICE_AND_L2");
        var store = new FingerprintAwareEmbeddingStore(new InMemoryEmbeddingStore<>(), fingerprint);
        var segments = List.of(TextSegment.from("The Green Registry stores signed Cedar certificates."),
                TextSegment.from("Saturn is a gas giant with rings made of ice and rock."));
        var vectors = model.embedAll(segments).content();
        var query = model.embed("Instruct: Given a web search query, retrieve relevant passages that answer the query"
                + "\nQuery: Where are signed Cedar certificates stored?").content();

        assertEquals(4096, model.diagnosticsSnapshot().get("rawProviderDim"));
        for (var vector : List.of(query, vectors.get(0), vectors.get(1))) {
            assertEquals(512, vector.dimension());
            double squaredNorm = 0;
            for (float value : vector.vector()) {
                squaredNorm += (double) value * value;
            }
            assertEquals(1.0, squaredNorm, 1.0e-6);
        }
        var ids = store.addAll(vectors, segments);
        var result = store.search(EmbeddingSearchRequest.builder()
                .queryEmbedding(query).maxResults(1).minScore(0.0).build());
        assertEquals(ids.get(0), result.matches().get(0).embeddingId());
    }

    @Test
    void rejectsNonNumericResponseCoordinates() throws Exception {
        var model = model("SLICE_AND_L2");
        var vector = new ObjectMapper().readTree("[3,\"not-a-number\"]");

        assertThrows(IllegalStateException.class, () -> ReflectionTestUtils.invokeMethod(model, "parseFloatArray", vector));
    }

    @Test
    void legacySliceKeepsExistingCoordinates() {
        assertArrayEquals(new float[]{3, 4},
                normalize(model("SLICE_TO_CONFIGURED_DIM"), new float[]{3, 4, 12}), 0.0f);
    }

    private static OllamaEmbeddingModel model(String mode) {
        var model = new OllamaEmbeddingModel(WebClient.create());
        ReflectionTestUtils.setField(model, "dimensions", 2);
        ReflectionTestUtils.setField(model, "normalizationMode", mode);
        return model;
    }

    private static float[] normalize(OllamaEmbeddingModel model, float[] vector) {
        return ReflectionTestUtils.invokeMethod(model, "normalizeEmbedding", vector, "single");
    }
}
