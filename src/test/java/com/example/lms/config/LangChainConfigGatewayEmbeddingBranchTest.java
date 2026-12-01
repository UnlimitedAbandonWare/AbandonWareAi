package com.example.lms.config;

import com.example.lms.service.embedding.OllamaEmbeddingModel;
import dev.langchain4j.model.embedding.EmbeddingModel;
import dev.langchain4j.model.openai.OpenAiEmbeddingModel;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;

import static org.junit.jupiter.api.Assertions.assertInstanceOf;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verifyNoInteractions;

class LangChainConfigGatewayEmbeddingBranchTest {

    private static LangChainConfig gatewayConfig(String key, String modelName) {
        LangChainConfig config = new LangChainConfig(null, null);
        ReflectionTestUtils.setField(config, "embeddingProvider", "gateway");
        ReflectionTestUtils.setField(config, "embeddingGatewayApiKey", key);
        ReflectionTestUtils.setField(config, "embeddingGatewayBaseUrl", "https://ai-gateway.vercel.sh/v1");
        ReflectionTestUtils.setField(config, "embeddingModelName", modelName);
        ReflectionTestUtils.setField(config, "embeddingDimensions", 1536);
        ReflectionTestUtils.setField(config, "openAiTimeoutSec", 30L);
        return config;
    }

    @Test
    void gatewayProviderWithoutApiKeyFailsClosed() {
        var ollama = mock(OllamaEmbeddingModel.class);
        var failure = assertThrows(IllegalStateException.class,
                () -> gatewayConfig(" ", "cohere/embed-v5.0-pro").embeddingModel(ollama, null));
        assertTrue(failure.getMessage().contains("missing_ai_gateway_api_key"));
        verifyNoInteractions(ollama);
    }

    @Test
    void gatewayProviderRejectsModelWithoutVendorPrefix() {
        var ollama = mock(OllamaEmbeddingModel.class);
        var failure = assertThrows(IllegalStateException.class,
                () -> gatewayConfig("unit-non-secret-credential", "embed-v5.0-pro").embeddingModel(ollama, null));
        assertTrue(failure.getMessage().contains("gateway_model_requires_vendor_prefix"));
        verifyNoInteractions(ollama);
    }

    @Test
    void gatewayProviderBuildsOpenAiCompatibleDelegate() {
        var ollama = mock(OllamaEmbeddingModel.class);
        EmbeddingModel decorated = gatewayConfig("unit-non-secret-credential", "cohere/embed-v5.0-pro")
                .embeddingModel(ollama, null);
        assertInstanceOf(OpenAiEmbeddingModel.class, ReflectionTestUtils.getField(decorated, "delegate"));
        verifyNoInteractions(ollama);
    }
}