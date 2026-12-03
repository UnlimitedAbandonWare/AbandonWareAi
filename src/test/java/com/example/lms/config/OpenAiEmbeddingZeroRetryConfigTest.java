package com.example.lms.config;

import com.example.lms.service.embedding.OllamaEmbeddingModel;
import com.example.lms.vector.EmbeddingFingerprint;
import dev.langchain4j.model.openai.OpenAiEmbeddingModel;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;
import org.springframework.boot.test.context.runner.ApplicationContextRunner;
import org.springframework.core.env.StandardEnvironment;
import org.springframework.test.util.ReflectionTestUtils;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertInstanceOf;
import static org.mockito.Mockito.mock;

class OpenAiEmbeddingZeroRetryConfigTest {
    private final ApplicationContextRunner contextRunner = new ApplicationContextRunner()
            .withInitializer(context -> {
                var sources = context.getEnvironment().getPropertySources();
                sources.remove(StandardEnvironment.SYSTEM_ENVIRONMENT_PROPERTY_SOURCE_NAME);
                sources.remove(StandardEnvironment.SYSTEM_PROPERTIES_PROPERTY_SOURCE_NAME);
            })
            .withUserConfiguration(EmbeddingFallbackConfig.class)
            .withPropertyValues(
                    "openai.api.key=fixture-key",
                    "pinecone.api.key=fixture-key",
                    "pinecone.environment=fixture",
                    "pinecone.project.id=fixture",
                    "pinecone.index.name=fixture",
                    "embedding.dimensions=2",
                    "embedding.gateway.api-key=fixture-key",
                    "embedding.api-lane.api-key=fixture-key",
                    "embedding.fallback.enabled=true");

    @ParameterizedTest(name = "{0}, expected maxRetries={2}")
    @CsvSource({
            "openai,   false, 0",
            "gateway,  false, 0",
            "ollama,   false, 0",
            "fallback, false, 0",
            "openai,   true,  1",
            "gateway,  true,  1",
            "ollama,   true,  3",
            "fallback, true,  1"
    })
    void configuresRetryBudgetOnEveryOpenAiEmbeddingModel(String provider, boolean override, int expected) {
        var runner = contextRunner.withPropertyValues(
                "embedding.provider=" + provider,
                "embedding.model=" + ("gateway".equals(provider) ? "vendor/fixture" : "fixture"));
        if (override) {
            runner = runner.withPropertyValues("embedding.openai.max-retries=1",
                    "embedding.api-lane.max-retries=3");
        }

        runner.run(context -> {
            Object candidate = context.getBean("backupEmbeddingModel");
            if (!"fallback".equals(provider)) {
                var config = new LangChainConfig(null, null);
                context.getAutowireCapableBeanFactory().autowireBean(config);
                var fingerprint = EmbeddingFingerprint.laneView(provider, "fixture", 2, null);
                var model = config.embeddingModel(mock(OllamaEmbeddingModel.class), fingerprint);
                candidate = ReflectionTestUtils.getField(model, "delegate");
                if ("ollama".equals(provider)) {
                    candidate = ReflectionTestUtils.getField(candidate, "api");
                }
            }
            var model = assertInstanceOf(OpenAiEmbeddingModel.class, candidate);
            assertEquals(expected, ReflectionTestUtils.getField(model, "maxRetries"));
        });
    }
}
