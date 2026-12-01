package com.example.lms.config;

import com.example.lms.service.embedding.OllamaEmbeddingModel;
import dev.langchain4j.data.embedding.Embedding;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.exception.HttpException;
import dev.langchain4j.model.embedding.EmbeddingModel;
import dev.langchain4j.model.output.Response;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;

import java.lang.reflect.Constructor;
import java.util.List;
import java.util.concurrent.atomic.AtomicBoolean;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertInstanceOf;
import static org.junit.jupiter.api.Assertions.assertSame;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyList;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

/**
 * Opt-in query-embed API lane (embedding.api-lane.*, default off):
 * flag off = unchanged; flag on + dim match = API lane wraps the local
 * delegate; dim mismatch / missing key = refuse + local; 401/403/429 =
 * one API attempt then local, lane tripped (no retry); other errors =
 * one attempt per call then local.
 */
class LangChainConfigEmbedApiLaneTest {

    private static final String LANE_CLASS = "com.example.lms.service.embedding.ApiLaneEmbeddingModel";

    private static LangChainConfig config(boolean enabled, int apiDims, int indexDims, String key) {
        LangChainConfig c = new LangChainConfig(null, null);
        ReflectionTestUtils.setField(c, "embeddingProvider", "ollama");
        ReflectionTestUtils.setField(c, "legacyEmbeddingProvider", "");
        ReflectionTestUtils.setField(c, "embeddingDimensions", indexDims);
        ReflectionTestUtils.setField(c, "openAiTimeoutSec", 30L);
        ReflectionTestUtils.setField(c, "embeddingApiLaneEnabled", enabled);
        ReflectionTestUtils.setField(c, "embeddingApiLaneBaseUrl", "https://api.openai.com/v1");
        ReflectionTestUtils.setField(c, "embeddingApiLaneApiKey", key);
        ReflectionTestUtils.setField(c, "embeddingApiLaneModel", "text-embedding-3-small");
        ReflectionTestUtils.setField(c, "embeddingApiLaneDimensions", apiDims);
        ReflectionTestUtils.setField(c, "embeddingApiLaneTimeoutSec", 30L);
        return c;
    }

    private static EmbeddingModel delegateOf(EmbeddingModel decorated) {
        return (EmbeddingModel) ReflectionTestUtils.getField(decorated, "delegate");
    }

    private static EmbeddingModel newLane(EmbeddingModel api, EmbeddingModel local) throws Exception {
        Class<?> clz = Class.forName(LANE_CLASS);
        Constructor<?> ctor = clz.getConstructor(String.class, EmbeddingModel.class, EmbeddingModel.class);
        return (EmbeddingModel) ctor.newInstance("query-embed-api", api, local);
    }

    @Test
    void flagOffLeavesLocalDelegateUnwrapped() {
        var ollama = mock(OllamaEmbeddingModel.class);
        EmbeddingModel decorated = config(false, 1536, 1536, "unit-non-secret-credential")
                .embeddingModel(ollama, null);
        assertSame(ollama, delegateOf(decorated));
    }

    @Test
    void flagOnDimMatchWrapsWithApiLane() {
        var ollama = mock(OllamaEmbeddingModel.class);
        EmbeddingModel decorated = config(true, 1536, 1536, "unit-non-secret-credential")
                .embeddingModel(ollama, null);
        EmbeddingModel delegate = delegateOf(decorated);
        assertEquals("ApiLaneEmbeddingModel", delegate.getClass().getSimpleName());
        assertSame(ollama, ReflectionTestUtils.getField(delegate, "local"));
        assertInstanceOf(dev.langchain4j.model.openai.OpenAiEmbeddingModel.class,
                ReflectionTestUtils.getField(delegate, "api"));
    }

    @Test
    void flagOnDimMismatchRefusesAndKeepsLocal() {
        var ollama = mock(OllamaEmbeddingModel.class);
        EmbeddingModel decorated = config(true, 768, 1536, "unit-non-secret-credential")
                .embeddingModel(ollama, null);
        assertSame(ollama, delegateOf(decorated));
    }

    @Test
    void flagOnMissingKeyRefusesAndKeepsLocal() {
        var ollama = mock(OllamaEmbeddingModel.class);
        EmbeddingModel decorated = config(true, 1536, 1536, " ")
                .embeddingModel(ollama, null);
        assertSame(ollama, delegateOf(decorated));
    }

    @Test
    void http401TripsLaneOneAttemptThenLocal() throws Exception {
        EmbeddingModel api = mock(EmbeddingModel.class);
        EmbeddingModel local = mock(EmbeddingModel.class);
        when(api.embed(any(TextSegment.class))).thenThrow(new HttpException(401, "unauthorized"));
        when(local.embed(any(TextSegment.class)))
                .thenReturn(Response.from(Embedding.from(new float[3])));
        EmbeddingModel lane = newLane(api, local);
        lane.embed(TextSegment.from("a"));
        lane.embed(TextSegment.from("b"));
        verify(api, times(1)).embed(any(TextSegment.class));
        verify(local, times(2)).embed(any(TextSegment.class));
        assertTrue(((AtomicBoolean) ReflectionTestUtils.getField(lane, "laneDown")).get());
    }

    @Test
    void http429BatchTripsLaneNoRetry() throws Exception {
        EmbeddingModel api = mock(EmbeddingModel.class);
        EmbeddingModel local = mock(EmbeddingModel.class);
        when(api.embedAll(anyList())).thenThrow(new HttpException(429, "rate limited"));
        when(local.embedAll(anyList()))
                .thenReturn(Response.from(List.of(Embedding.from(new float[3]))));
        EmbeddingModel lane = newLane(api, local);
        lane.embedAll(List.of(TextSegment.from("x")));
        lane.embedAll(List.of(TextSegment.from("y")));
        verify(api, times(1)).embedAll(anyList());
        verify(local, times(2)).embedAll(anyList());
        assertTrue(((AtomicBoolean) ReflectionTestUtils.getField(lane, "laneDown")).get());
    }

    @Test
    void transientErrorFallsBackPerCallWithoutTrip() throws Exception {
        EmbeddingModel api = mock(EmbeddingModel.class);
        EmbeddingModel local = mock(EmbeddingModel.class);
        when(api.embed(any(TextSegment.class))).thenThrow(new RuntimeException("socket timeout"));
        when(local.embed(any(TextSegment.class)))
                .thenReturn(Response.from(Embedding.from(new float[3])));
        EmbeddingModel lane = newLane(api, local);
        lane.embed(TextSegment.from("a"));
        lane.embed(TextSegment.from("b"));
        verify(api, times(2)).embed(any(TextSegment.class));
        verify(local, times(2)).embed(any(TextSegment.class));
        assertFalse(((AtomicBoolean) ReflectionTestUtils.getField(lane, "laneDown")).get());
    }
}
