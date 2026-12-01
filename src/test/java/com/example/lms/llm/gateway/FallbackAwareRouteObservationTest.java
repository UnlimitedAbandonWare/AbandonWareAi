package com.example.lms.llm.gateway;

import dev.langchain4j.data.message.AiMessage;
import dev.langchain4j.data.message.ChatMessage;
import dev.langchain4j.data.message.UserMessage;
import dev.langchain4j.model.chat.ChatModel;
import dev.langchain4j.model.chat.response.ChatResponse;
import dev.langchain4j.model.chat.response.ChatResponseMetadata;
import com.example.lms.dto.GenerationObservation;
import com.example.lms.search.TraceStore;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;

import java.util.List;

import static org.junit.jupiter.api.Assertions.assertAll;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNull;

/**
 * The completion record must describe the route that actually served the
 * answer. Only an observation captured during this exact call may supply
 * provider/routeId; a stale observation must never leak forward, and equal
 * model names cannot prove call identity (judge33 SVC counterexample).
 */
class FallbackAwareRouteObservationTest {

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    private static ChatModel failingPrimary() {
        return new ChatModel() {
            @Override
            public ChatResponse chat(List<ChatMessage> messages) {
                throw new LlmGatewayException(
                        "Local admission blocked",
                        LlmFailureClass.GPU_DEVICE_LOST,
                        "local_endpoint_open");
            }
        };
    }

    private static ChatResponse response(String text, String modelName) {
        return ChatResponse.builder()
                .aiMessage(AiMessage.from(text))
                .metadata(ChatResponseMetadata.builder().modelName(modelName).build())
                .build();
    }

    private static ChatModel servingFallback(String text, String modelName) {
        return new ChatModel() {
            @Override
            public ChatResponse chat(List<ChatMessage> messages) {
                return response(text, modelName);
            }
        };
    }

    @Test
    void unwrappedFallbackRecordsItsOwnRouteNotNull() {
        FallbackAwareChatModel model = new FallbackAwareChatModel(
                failingPrimary(),
                () -> servingFallback("fallback ok", "fallback-model-1"),
                new LlmGatewayFailureClassifier(),
                null,
                "local",
                "api3");

        ChatResponse response = model.chat(List.<ChatMessage>of(UserMessage.from("probe")));

        assertEquals("fallback ok", response.aiMessage().text());
        GenerationObservation observed = GenerationObservation.current();
        assertEquals("fallback-model-1", observed.observedModel());
        assertEquals("api3", observed.routeId(),
                "a fallback-served turn must not publish a null routeId");
        assertNull(observed.observedProvider(),
                "no inner capture means provider stays absent, never fabricated");
    }

    @Test
    void staleEarlierObservationCannotClaimTheServingRoute() {
        GenerationObservation.capture(
                response("earlier ok", "earlier-model"),
                "openai",
                "earlier-route-hash",
                0,
                null).store();

        FallbackAwareChatModel model = new FallbackAwareChatModel(
                failingPrimary(),
                () -> servingFallback("fallback ok", "fallback-model-1"),
                new LlmGatewayFailureClassifier(),
                null,
                "local",
                "api3");

        ChatResponse response = model.chat(List.<ChatMessage>of(UserMessage.from("probe")));

        assertEquals("fallback ok", response.aiMessage().text());
        GenerationObservation observed = GenerationObservation.current();
        assertEquals("fallback-model-1", observed.observedModel());
        assertEquals("api3", observed.routeId(),
                "a stale earlier observation must not override the serving route");
        assertNull(observed.observedProvider(),
                "provider from a different earlier call must not leak forward");
    }

    @Test
    void sameModelStaleObservationCannotSupplyServingRouteOrProvider() {
        // judge33 SVC counterexample: equal model name does not establish
        // call, provider, or route identity.
        GenerationObservation.capture(
                response("earlier ok", "shared-model"),
                "earlier-provider",
                "earlier-route",
                0,
                null).store();

        FallbackAwareChatModel model = new FallbackAwareChatModel(
                failingPrimary(),
                () -> servingFallback("served", "shared-model"),
                new LlmGatewayFailureClassifier(),
                null,
                "local",
                "api3");

        ChatResponse response = model.chat(List.<ChatMessage>of(UserMessage.from("probe")));

        assertEquals("served", response.aiMessage().text());
        GenerationObservation observed = GenerationObservation.current();
        assertAll(
                () -> assertEquals("api3", observed.routeId(),
                        "route must identify the serving route"),
                () -> assertNull(observed.observedProvider(),
                        "an unwrapped fallback has no provider proof"));
    }

    @Test
    void freshInnerCaptureStillSuppliesProviderAndRoute() {
        // A tracker-wrapped delegate stores its observation inside the call;
        // that fresh capture remains the honest provider/route source even
        // when an unrelated stale observation exists from an earlier call.
        GenerationObservation.capture(
                response("earlier ok", "earlier-model"),
                "earlier-provider",
                "earlier-route",
                0,
                null).store();
        ChatModel capturingFallback = new ChatModel() {
            @Override
            public ChatResponse chat(List<ChatMessage> messages) {
                ChatResponse served = response("served", "served-model");
                GenerationObservation.capture(served, "gemini", "route-hash-9f", 0, null).store();
                return served;
            }
        };

        FallbackAwareChatModel model = new FallbackAwareChatModel(
                failingPrimary(),
                () -> capturingFallback,
                new LlmGatewayFailureClassifier(),
                null,
                "local",
                "api3");

        ChatResponse response = model.chat(List.<ChatMessage>of(UserMessage.from("probe")));

        assertEquals("served", response.aiMessage().text());
        GenerationObservation observed = GenerationObservation.current();
        assertAll(
                () -> assertEquals("route-hash-9f", observed.routeId(),
                        "a capture written during this call still wins"),
                () -> assertEquals("gemini", observed.observedProvider(),
                        "fresh inner capture keeps its provider proof"));
    }
}
