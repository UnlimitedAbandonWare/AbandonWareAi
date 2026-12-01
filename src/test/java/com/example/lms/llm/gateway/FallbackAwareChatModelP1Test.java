package com.example.lms.llm.gateway;

import dev.langchain4j.data.message.AiMessage;
import dev.langchain4j.data.message.ChatMessage;
import dev.langchain4j.data.message.UserMessage;
import dev.langchain4j.model.chat.ChatModel;
import dev.langchain4j.model.chat.response.ChatResponse;
import com.example.lms.search.TraceStore;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;

import java.util.List;
import java.util.Map;
import java.util.concurrent.atomic.AtomicInteger;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

/** P1 directive failure-class behavior on the bounded failover chain. */
class FallbackAwareChatModelP1Test {

    private static final List<String> ORDER = List.of("openai", "gemini", "groq", "ollama_3090");

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
        com.abandonware.ai.addons.budget.TimeBudgetContext.clear();
    }

    private static ChatModel answering(String text) {
        return new ChatModel() {
            @Override
            public ChatResponse chat(List<ChatMessage> messages) {
                return ChatResponse.builder().aiMessage(AiMessage.from(text)).build();
            }
        };
    }

    private static ChatModel failing(RuntimeException failure, AtomicInteger calls) {
        return new ChatModel() {
            @Override
            public ChatResponse chat(List<ChatMessage> messages) {
                calls.incrementAndGet();
                throw failure;
            }
        };
    }

    private static FallbackAwareChatModel resolverModel(ChatModel primary, String primaryKey,
            FallbackAwareChatModel.NextFallbackResolver resolver) {
        return new FallbackAwareChatModel(primary, resolver, new LlmGatewayFailureClassifier(),
                null, primaryKey, null, null, null, 3);
    }

    @Test
    void killSwitchOffMeansZeroTransitions() {
        AtomicInteger primaryCalls = new AtomicInteger();
        AtomicInteger resolverCalls = new AtomicInteger();
        FallbackAwareChatModel model = resolverModel(
                failing(new dev.langchain4j.exception.HttpException(401, "unauthorized"), primaryCalls),
                "openai-balanced",
                (failure, used) -> { resolverCalls.incrementAndGet(); return new FallbackAwareChatModel.ResolvedFallback(answering("x"), "gemini-pro", null); })
                .withFallbackGate(() -> false)
                .withFallbackProviderOrder(ORDER);

        assertThrows(RuntimeException.class,
                () -> model.chat(List.<ChatMessage>of(UserMessage.from("probe"))));
        assertEquals(1, primaryCalls.get());
        assertEquals(0, resolverCalls.get());
    }

    @Test
    void auth401RetriesZeroAndMovesToNextProvider() {
        AtomicInteger primaryCalls = new AtomicInteger();
        AtomicInteger resolverCalls = new AtomicInteger();
        FallbackAwareChatModel model = resolverModel(
                failing(new dev.langchain4j.exception.HttpException(401, "unauthorized"), primaryCalls),
                "openai-balanced",
                (failure, used) -> { resolverCalls.incrementAndGet(); return new FallbackAwareChatModel.ResolvedFallback(answering("gemini ok"), "gemini-pro", null); })
                .withApiFirstPolicy()
                .withFallbackProviderOrder(ORDER)
                .withRouteProviderLookup(key -> key.startsWith("openai") ? "openai" : "gemini");

        ChatResponse response = model.chat(List.<ChatMessage>of(UserMessage.from("probe")));

        assertEquals("gemini ok", response.aiMessage().text());
        assertEquals(1, primaryCalls.get());
        assertEquals(1, resolverCalls.get());
        assertEquals("AUTH_MISSING", TraceStore.get("llm.gateway.fallbackAware.primaryFailure"));
        assertEquals(1, TraceStore.get("llm.gateway.fallback.count"));
    }

    @Test
    void rateLimit429RetriesSameRouteOnceBeforeTransition() {
        AtomicInteger primaryCalls = new AtomicInteger();
        AtomicInteger resolverCalls = new AtomicInteger();
        ChatModel primary = new ChatModel() {
            @Override
            public ChatResponse chat(List<ChatMessage> messages) {
                if (primaryCalls.incrementAndGet() == 1) {
                    throw new dev.langchain4j.exception.HttpException(429, "rate limited");
                }
                return ChatResponse.builder().aiMessage(AiMessage.from("recovered")).build();
            }
        };
        FallbackAwareChatModel model = resolverModel(primary, "openai-balanced",
                (failure, used) -> { resolverCalls.incrementAndGet(); return new FallbackAwareChatModel.ResolvedFallback(answering("gemini ok"), "gemini-pro", null); })
                .withApiFirstPolicy()
                .withFallbackProviderOrder(ORDER);

        ChatResponse response = model.chat(List.<ChatMessage>of(UserMessage.from("probe")));

        assertEquals("recovered", response.aiMessage().text());
        assertEquals(2, primaryCalls.get());
        assertEquals(0, resolverCalls.get());
        assertEquals(250L, TraceStore.get("llm.gateway.fallback.rateLimitBackoffMs"));
    }

    @Test
    void modelMissing404TransitionsWithModelGoneClass() {
        AtomicInteger primaryCalls = new AtomicInteger();
        FallbackAwareChatModel model = resolverModel(
                failing(new dev.langchain4j.exception.HttpException(404,
                        "{\"error\":{\"code\":\"model_not_found\"}}"), primaryCalls),
                "openai-premium",
                (failure, used) -> new FallbackAwareChatModel.ResolvedFallback(answering("gemini ok"), "gemini-pro", null))
                .withApiFirstPolicy()
                .withFallbackProviderOrder(ORDER)
                .withRouteProviderLookup(key -> key.startsWith("openai") ? "openai" : "gemini");

        ChatResponse response = model.chat(List.<ChatMessage>of(UserMessage.from("probe")));

        assertEquals("gemini ok", response.aiMessage().text());
        assertEquals(1, primaryCalls.get());
        assertEquals("MODEL_MISSING", TraceStore.get("llm.gateway.fallbackAware.primaryFailure"));
        assertEquals(1, TraceStore.get("llm.gateway.fallback.count"));
    }

    @Test
    void embeddingDimMismatchBlocksRouteWithoutTransition() {
        AtomicInteger resolverCalls = new AtomicInteger();
        FallbackAwareChatModel model = resolverModel(
                failing(new LlmGatewayException("dim 256 vs 1536", LlmFailureClass.EMBEDDING_DIM_MISMATCH, "dim_mismatch"), new AtomicInteger()),
                "openai-embed",
                (failure, used) -> { resolverCalls.incrementAndGet(); return new FallbackAwareChatModel.ResolvedFallback(answering("never"), "ollama-embed", null); })
                .withApiFirstPolicy()
                .withFallbackProviderOrder(ORDER);

        assertThrows(RuntimeException.class,
                () -> model.chat(List.<ChatMessage>of(UserMessage.from("probe"))));
        assertEquals(0, resolverCalls.get());
        assertEquals("EMBEDDING_DIM_MISMATCH", TraceStore.get("llm.gateway.fallbackAware.primaryFailure"));
    }

    @Test
    void providerOrderGateSkipsBackwardCandidate() {
        AtomicInteger primaryCalls = new AtomicInteger();
        AtomicInteger resolverCalls = new AtomicInteger();
        Map<String, String> providers = Map.of(
                "openai-balanced", "openai",
                "openai-premium", "openai",
                "gemini-pro", "gemini");
        FallbackAwareChatModel model = resolverModel(
                failing(new dev.langchain4j.exception.HttpException(401, "unauthorized"), primaryCalls),
                "openai-balanced",
                (failure, used) -> {
                    resolverCalls.incrementAndGet();
                    if (!used.contains("openai-premium")) {
                        return new FallbackAwareChatModel.ResolvedFallback(answering("same provider"), "openai-premium", null);
                    }
                    return new FallbackAwareChatModel.ResolvedFallback(answering("gemini ok"), "gemini-pro", null);
                })
                .withApiFirstPolicy()
                .withFallbackProviderOrder(ORDER)
                .withRouteProviderLookup(providers::get);

        ChatResponse response = model.chat(List.<ChatMessage>of(UserMessage.from("probe")));

        assertEquals("gemini ok", response.aiMessage().text());
        assertEquals(1, primaryCalls.get());
        assertEquals(2, resolverCalls.get());
        assertEquals("gemini-pro", TraceStore.get("llm.gateway.fallback.selectedRoute"));
    }
}
