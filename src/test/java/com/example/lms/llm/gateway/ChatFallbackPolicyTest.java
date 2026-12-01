package com.example.lms.llm.gateway;

import org.junit.jupiter.api.Test;
import org.springframework.http.HttpHeaders;
import org.springframework.web.reactive.function.client.WebClientResponseException;

import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

class ChatFallbackPolicyTest {

    private static final List<String> ORDER = List.of("openai", "gemini", "groq", "ollama_3090");

    @Test
    void killSwitchDefaultsOnAndHonorsFalseTokens() {
        assertTrue(ChatFallbackPolicy.enabled(null));
        assertTrue(ChatFallbackPolicy.enabled(""));
        assertTrue(ChatFallbackPolicy.enabled("true"));
        assertTrue(ChatFallbackPolicy.enabled("1"));
        assertFalse(ChatFallbackPolicy.enabled("0"));
        assertFalse(ChatFallbackPolicy.enabled("false"));
        assertFalse(ChatFallbackPolicy.enabled("OFF"));
        assertFalse(ChatFallbackPolicy.enabled(" no "));
    }

    @Test
    void authAndModelGoneNeverRetrySameRoute() {
        assertEquals(0, ChatFallbackPolicy.sameRouteRetries(LlmFailureClass.AUTH_MISSING));
        assertEquals(0, ChatFallbackPolicy.sameRouteRetries(LlmFailureClass.MODEL_MISSING));
        assertEquals(0, ChatFallbackPolicy.sameRouteRetries(LlmFailureClass.HEALTH_DOWN));
        assertEquals(0, ChatFallbackPolicy.sameRouteRetries(LlmFailureClass.TIMEOUT_SOFT));
        assertEquals(1, ChatFallbackPolicy.sameRouteRetries(LlmFailureClass.RATE_LIMIT_COOLDOWN));
    }

    @Test
    void dimensionMismatchAndConfigErrorsBlockTheRoute() {
        assertTrue(ChatFallbackPolicy.routeBlockingForFallback(LlmFailureClass.EMBEDDING_DIM_MISMATCH));
        assertTrue(ChatFallbackPolicy.routeBlockingForFallback(LlmFailureClass.DISABLED));
        assertTrue(ChatFallbackPolicy.routeBlockingForFallback(LlmFailureClass.CONTEXT_TOO_SMALL));
        assertTrue(ChatFallbackPolicy.routeBlockingForFallback(LlmFailureClass.BAD_REQUEST));
        assertFalse(ChatFallbackPolicy.routeBlockingForFallback(LlmFailureClass.AUTH_MISSING));
        assertFalse(ChatFallbackPolicy.routeBlockingForFallback(LlmFailureClass.MODEL_MISSING));
        assertFalse(ChatFallbackPolicy.routeBlockingForFallback(LlmFailureClass.RATE_LIMIT_COOLDOWN));
    }

    @Test
    void providerOrderAllowsOnlyForwardTransitions() {
        assertTrue(ChatFallbackPolicy.transitionAllowed("openai", "gemini", ORDER));
        assertTrue(ChatFallbackPolicy.transitionAllowed("openai", "ollama", ORDER));
        assertTrue(ChatFallbackPolicy.transitionAllowed("gemini", "groq", ORDER));
        assertTrue(ChatFallbackPolicy.transitionAllowed("groq", "local", ORDER));
        assertFalse(ChatFallbackPolicy.transitionAllowed("gemini", "openai", ORDER));
        assertFalse(ChatFallbackPolicy.transitionAllowed("openai", "openai", ORDER));
        assertFalse(ChatFallbackPolicy.transitionAllowed("ollama_3090", "groq", ORDER));
        assertTrue(ChatFallbackPolicy.transitionAllowed("openai", "anthropic", List.of()));
    }

    @Test
    void httpStatusWalksTheCauseChain() {
        assertEquals(404, ChatFallbackPolicy.httpStatusOf(new dev.langchain4j.exception.HttpException(404, "gone")));
        WebClientResponseException web = WebClientResponseException.create(
                401, "Unauthorized", HttpHeaders.EMPTY, new byte[0], StandardCharsets.UTF_8);
        assertEquals(401, ChatFallbackPolicy.httpStatusOf(new RuntimeException("wrap", web)));
        assertEquals(-1, ChatFallbackPolicy.httpStatusOf(new RuntimeException("no http")));
    }

    @Test
    void retryAfterHonoredAndCapped() {
        HttpHeaders headers = new HttpHeaders();
        headers.add("Retry-After", "2");
        WebClientResponseException web = WebClientResponseException.create(
                429, "Too Many Requests", headers, new byte[0], StandardCharsets.UTF_8);
        assertEquals(2_000L, ChatFallbackPolicy.retryAfterDelayMs(web, 5_000L));
        assertEquals(100L, ChatFallbackPolicy.retryAfterDelayMs(web, 100L));
        assertEquals(ChatFallbackPolicy.RATE_LIMIT_BACKOFF_DEFAULT_MS,
                ChatFallbackPolicy.retryAfterDelayMs(new dev.langchain4j.exception.HttpException(429, ""), 5_000L));
        assertEquals(ChatFallbackPolicy.RATE_LIMIT_BACKOFF_DEFAULT_MS,
                ChatFallbackPolicy.retryAfterDelayMs(new RuntimeException("x"), 5_000L));
    }

    @Test
    void orderParsesFromChatFallbackMap() {
        assertEquals(ORDER, ChatFallbackPolicy.orderFrom(
                Map.of("order", List.of("openai", "gemini", "groq", "ollama_3090"))));
        assertTrue(ChatFallbackPolicy.orderFrom(null).isEmpty());
        assertTrue(ChatFallbackPolicy.orderFrom(Map.of("enabled", true)).isEmpty());
    }
}
