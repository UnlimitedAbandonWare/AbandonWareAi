package com.example.lms.config;

import com.example.lms.service.embedding.OllamaEmbeddingModel;
import dev.langchain4j.data.embedding.Embedding;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.exception.HttpException;
import dev.langchain4j.model.embedding.EmbeddingModel;
import dev.langchain4j.model.output.Response;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.test.util.ReflectionTestUtils;

import java.lang.reflect.Constructor;
import java.nio.file.Files;
import java.nio.file.Path;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertInstanceOf;
import static org.junit.jupiter.api.Assertions.assertSame;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

/**
 * Default-ON gate for the query-embed API lane (embedding.api-lane.*):
 * shipped defaults (LangChainConfig @Value + application-llm.yaml
 * EMBED_API_LANE_ENABLED) must resolve to enabled so an ollama-provider
 * boot fronts query embeds with the API lane first; any API failure
 * falls back to the local delegate; 401/403/429 trip the lane for the
 * run (no retry). Rollback: EMBED_API_LANE_ENABLED=false.
 */
class LangChainConfigEmbedApiLaneDefaultOnTest {

    private static final String LANE_CLASS = "com.example.lms.service.embedding.ApiLaneEmbeddingModel";

    private static String annotationDefault() throws Exception {
        String expr = LangChainConfig.class.getDeclaredField("embeddingApiLaneEnabled")
                .getAnnotation(Value.class).value(); // ${embedding.api-lane.enabled:<def>}
        int i = expr.lastIndexOf(':');
        return expr.substring(i + 1, expr.length() - 1);
    }

    private static LangChainConfig config(boolean enabled) {
        LangChainConfig c = new LangChainConfig(null, null);
        ReflectionTestUtils.setField(c, "embeddingProvider", "ollama");
        ReflectionTestUtils.setField(c, "legacyEmbeddingProvider", "");
        ReflectionTestUtils.setField(c, "embeddingDimensions", 1536);
        ReflectionTestUtils.setField(c, "openAiTimeoutSec", 30L);
        ReflectionTestUtils.setField(c, "embeddingApiLaneEnabled", enabled);
        ReflectionTestUtils.setField(c, "embeddingApiLaneBaseUrl", "https://api.openai.com/v1");
        ReflectionTestUtils.setField(c, "embeddingApiLaneApiKey", "unit-non-secret-credential");
        ReflectionTestUtils.setField(c, "embeddingApiLaneModel", "text-embedding-3-small");
        ReflectionTestUtils.setField(c, "embeddingApiLaneDimensions", 1536);
        ReflectionTestUtils.setField(c, "embeddingApiLaneTimeoutSec", 30L);
        return c;
    }

    @Test
    void valueAnnotationDefaultIsEnabled() throws Exception {
        assertEquals("${embedding.api-lane.enabled:true}",
                LangChainConfig.class.getDeclaredField("embeddingApiLaneEnabled")
                        .getAnnotation(Value.class).value());
    }

    @Test
    void yamlDefaultIsEnabled() throws Exception {
        String yaml = Files.readString(Path.of("main/resources/application-llm.yaml"));
        assertTrue(yaml.contains("EMBED_API_LANE_ENABLED:true"),
                "application-llm.yaml api-lane.enabled default must be ON");
    }

    @Test
    void defaultConfigWrapsApiLaneFirst() throws Exception {
        boolean def = Boolean.parseBoolean(annotationDefault());
        var ollama = mock(OllamaEmbeddingModel.class);
        EmbeddingModel decorated = config(def).embeddingModel(ollama, null);
        EmbeddingModel delegate = (EmbeddingModel) ReflectionTestUtils.getField(decorated, "delegate");
        assertEquals("ApiLaneEmbeddingModel", delegate.getClass().getSimpleName());
        assertSame(ollama, ReflectionTestUtils.getField(delegate, "local"));
        assertInstanceOf(dev.langchain4j.model.openai.OpenAiEmbeddingModel.class,
                ReflectionTestUtils.getField(delegate, "api"));
    }

    @Test
    void api401FallsBackToLocalAndNeverRetries() throws Exception {
        EmbeddingModel api = mock(EmbeddingModel.class);
        EmbeddingModel local = mock(EmbeddingModel.class);
        when(api.embed(any(TextSegment.class))).thenThrow(new HttpException(401, "unauthorized"));
        when(local.embed(any(TextSegment.class)))
                .thenReturn(Response.from(Embedding.from(new float[3])));
        Class<?> clz = Class.forName(LANE_CLASS);
        Constructor<?> ctor = clz.getConstructor(String.class, EmbeddingModel.class, EmbeddingModel.class);
        EmbeddingModel lane = (EmbeddingModel) ctor.newInstance("query-embed-api", api, local);
        lane.embed(TextSegment.from("a"));
        lane.embed(TextSegment.from("b"));
        verify(api, times(1)).embed(any(TextSegment.class));
        verify(local, times(2)).embed(any(TextSegment.class));
    }
}
