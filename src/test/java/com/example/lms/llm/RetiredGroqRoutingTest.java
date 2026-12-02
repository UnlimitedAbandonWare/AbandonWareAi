package com.example.lms.llm;

import com.example.lms.llm.gateway.ChatFallbackPolicy;
import com.example.lms.llm.gateway.LlmFailureClass;
import com.example.lms.llm.gateway.LlmGatewayException;
import dev.langchain4j.http.client.HttpMethod;
import dev.langchain4j.http.client.HttpRequest;
import org.junit.jupiter.api.Test;

import java.util.List;

import static org.junit.jupiter.api.Assertions.*;

class RetiredGroqRoutingTest {

    @Test
    void staleAliasesCannotBeChosenAsFallbacks() {
        assertTrue(OpenAiCompatBaseUrl.isRetiredGroq("llmrouter.api3", "openai", null));
        assertTrue(OpenAiCompatBaseUrl.isRetiredGroq("groq:legacy-model", null, null));
        assertTrue(OpenAiCompatBaseUrl.isRetiredGroq("custom", "Groq", null));
        assertFalse(ChatFallbackPolicy.transitionAllowed("openai", "groq", List.of("openai", "groq")));
        assertTrue(ChatFallbackPolicy.transitionAllowed("openai", "gemini", List.of("openai", "gemini")));
    }

    @Test
    void openAiCompatibleHostCheckPreservesXai() {
        assertEquals("https://api.x.ai/v1", OpenAiCompatBaseUrl.sanitize("https://api.x.ai/v1/chat/completions"));
        assertFalse(OpenAiCompatBaseUrl.isRetiredGroq(null, "xai", "https://api.x.ai/v1"));
        assertEquals("provider_retired", assertThrows(IllegalArgumentException.class,
                () -> OpenAiCompatBaseUrl.sanitize("https://api.groq.com./openai/v1")).getMessage());
    }

    @Test
    void staleHostFailsAtBothHttpEntryPointsBeforeDelegation() {
        var client = new ModelRuntimeHealthTracker().observedHttpClientBuilder("test").build();
        var request = HttpRequest.builder().method(HttpMethod.POST)
                // Out-of-range TCP port keeps this fixture unable to send a wire request.
                .url("https://api.groq.com:65536/openai/v1/chat/completions").body("{}").build();

        for (Runnable call : List.<Runnable>of(() -> client.execute(request), () -> client.execute(request, null, null))) {
            var denied = assertThrows(LlmGatewayException.class, call::run);
            assertEquals(LlmFailureClass.DISABLED, denied.failureClass());
            assertEquals("provider_retired", denied.reasonCode());
        }
    }
}
