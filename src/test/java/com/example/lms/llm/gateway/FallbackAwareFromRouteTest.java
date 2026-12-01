package com.example.lms.llm.gateway;

import com.abandonware.ai.addons.budget.TimeBudgetContext;
import dev.langchain4j.data.message.AiMessage;
import dev.langchain4j.data.message.ChatMessage;
import dev.langchain4j.data.message.UserMessage;
import dev.langchain4j.model.chat.ChatModel;
import dev.langchain4j.model.chat.response.ChatResponse;
import com.example.lms.search.TraceStore;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;

import java.util.List;

import static org.junit.jupiter.api.Assertions.assertEquals;

/** #4: a provider switch must record the from-route so the stream can name it to the user. */
class FallbackAwareFromRouteTest {

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
        TimeBudgetContext.clear();
    }

    @Test
    void fallbackSwitchRecordsFromAndToRoutesInTrace() {
        ChatModel primary = new ChatModel() {
            @Override
            public ChatResponse chat(List<ChatMessage> messages) {
                throw new LlmGatewayException("Local admission blocked",
                        LlmFailureClass.GPU_DEVICE_LOST, "local_endpoint_open");
            }
        };
        ChatModel fallback = new ChatModel() {
            @Override
            public ChatResponse chat(List<ChatMessage> messages) {
                return ChatResponse.builder().aiMessage(AiMessage.from("fallback ok")).build();
            }
        };
        FallbackAwareChatModel model = new FallbackAwareChatModel(
                primary,
                () -> fallback,
                new LlmGatewayFailureClassifier(),
                null,
                "local",
                "api3");

        ChatResponse response = model.chat(List.<ChatMessage>of(UserMessage.from("probe")));

        assertEquals("fallback ok", response.aiMessage().text());
        assertEquals("local", TraceStore.get("llm.gateway.fallback.fromRoute"));
        assertEquals("api3", TraceStore.get("llm.gateway.fallback.selectedRoute"));
        assertEquals(true, TraceStore.get("llm.gateway.fallback.succeeded"));
    }
}
