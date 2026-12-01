package com.example.lms.llm.gateway;

import dev.langchain4j.data.message.ChatMessage;
import dev.langchain4j.data.message.UserMessage;
import dev.langchain4j.model.chat.ChatModel;
import dev.langchain4j.model.chat.response.ChatResponse;
import com.example.lms.llm.ModelSelectionException;
import com.example.lms.search.TraceStore;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;

import java.util.List;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * Exhausted failover must surface the classified public failure code to the
 * streamFailureCode/SSE error path instead of a generic stream_failed.
 */
class FallbackAwareTerminalReasonTest {

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    private static ChatModel failing(LlmGatewayException failure) {
        return new ChatModel() {
            @Override
            public ChatResponse chat(List<ChatMessage> messages) {
                throw failure;
            }
        };
    }

    private static FallbackAwareChatModel apiFirstExhausted(ChatModel primary) {
        return new FallbackAwareChatModel(
                primary,
                (FallbackAwareChatModel.NextFallbackResolver) (failureClass, usedRoutes) -> null,
                new LlmGatewayFailureClassifier(),
                null,
                "p1",
                null,
                null,
                null,
                3).withApiFirstPolicy();
    }

    @Test
    void exhaustedFailoverSurfacesClassifiedAuthCode() {
        FallbackAwareChatModel model = apiFirstExhausted(failing(
                new LlmGatewayException("bad key", LlmFailureClass.AUTH_MISSING, "provider_auth_invalid")));

        RuntimeException failure = assertThrows(RuntimeException.class,
                () -> model.chat(List.of(UserMessage.from("probe"))));

        assertEquals("provider_unauthorized", ModelSelectionException.streamFailureCode(failure));
        assertTrue(LlmGatewayFailureClassifier.hasNonReplayableReason(failure));
    }

    @Test
    void exhaustedFailoverSurfacesClassifiedModelMissingCode() {
        FallbackAwareChatModel model = apiFirstExhausted(failing(
                new LlmGatewayException("model gone", LlmFailureClass.MODEL_MISSING, "model_missing")));

        RuntimeException failure = assertThrows(RuntimeException.class,
                () -> model.chat(List.of(UserMessage.from("probe"))));

        assertEquals("model_unavailable", ModelSelectionException.streamFailureCode(failure));
    }

    @Test
    void exhaustedFailoverKeepsRootCauseAndExhaustedReason() {
        LlmGatewayException root =
                new LlmGatewayException("quota out", LlmFailureClass.RATE_LIMIT_COOLDOWN, "rate_limited");
        FallbackAwareChatModel model = apiFirstExhausted(failing(root));

        RuntimeException failure = assertThrows(RuntimeException.class,
                () -> model.chat(List.of(UserMessage.from("probe"))));

        assertTrue(failure instanceof LlmGatewayException);
        assertEquals("failover_exhausted", ((LlmGatewayException) failure).reasonCode());
        assertTrue(hasReason(failure));
    }

    private static boolean hasReason(Throwable failure) {
        Throwable current = failure;
        while (current != null) {
            if (current instanceof LlmGatewayException gateway
                    && "failover_exhausted".equals(gateway.reasonCode())) {
                return true;
            }
            if (current.getCause() == current) {
                break;
            }
            current = current.getCause();
        }
        return false;
    }
}
