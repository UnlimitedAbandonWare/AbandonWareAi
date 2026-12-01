package com.example.lms.llm.gateway;

import com.abandonware.ai.addons.budget.TimeBudget;
import com.abandonware.ai.addons.budget.TimeBudgetContext;
import com.example.lms.search.TraceStore;
import dev.langchain4j.data.message.AiMessage;
import dev.langchain4j.data.message.ChatMessage;
import dev.langchain4j.data.message.UserMessage;
import dev.langchain4j.model.chat.ChatModel;
import dev.langchain4j.model.chat.response.ChatResponse;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;

import java.util.List;
import java.util.concurrent.atomic.AtomicBoolean;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * primary 슬라이스 하한(E05C56A1E6F2) 회귀 고정: 요청 예산이 정상적인 API TTFT보다
 * 작아도 attempt-1이 PRIMARY_SLICE_FLOOR_MS 아래로 잘리면 안 된다.
 * data/agent-handoff/devin-chat-soft-timeout-20261019/SoftTimeoutRedGreen.java의 JUnit 포트.
 */
class FallbackAwarePrimarySliceFloorTest {

    // 예산 인식 프로바이더 스탠드인: answerMs에 응답하되 컨텍스트의 TimeBudget
    // 슬라이스가 먼저 만료되면 TIMEOUT_SOFT를 던진다(예산 인식 트랜스포트와 동일).
    static ChatModel budgetAwareProvider(long answerMs, String name) {
        return new ChatModel() {
            @Override
            public ChatResponse chat(List<ChatMessage> messages) {
                long start = System.nanoTime();
                TimeBudget b = TimeBudgetContext.get();
                while (System.nanoTime() - start < answerMs * 1_000_000L) {
                    if (b != null && b.expired()) {
                        throw new LlmGatewayException("provider transport wait exhausted",
                                LlmFailureClass.TIMEOUT_SOFT, "provider_timeout");
                    }
                    try {
                        Thread.sleep(10);
                    } catch (InterruptedException e) {
                        throw new RuntimeException(e);
                    }
                }
                return ChatResponse.builder().aiMessage(AiMessage.from(name + " answered")).build();
            }
        };
    }

    @AfterEach
    void clearContext() {
        TraceStore.clear();
        TimeBudgetContext.clear();
    }

    @Test
    void smallRequestBudgetDoesNotStarvePrimaryBelowFloor() {
        long answerMs = 6_000L;
        AtomicBoolean fallbackRan = new AtomicBoolean(false);
        ChatModel primary = budgetAwareProvider(answerMs, "primary");
        ChatModel fallback = new ChatModel() {
            @Override
            public ChatResponse chat(List<ChatMessage> messages) {
                fallbackRan.set(true);
                return ChatResponse.builder().aiMessage(AiMessage.from("fallback answered")).build();
            }
        };
        FallbackAwareChatModel chain = new FallbackAwareChatModel(
                primary, () -> fallback, new LlmGatewayFailureClassifier(), null, "api1", "api3");
        chain.withApiFirstPolicy();
        TimeBudgetContext.set(new TimeBudget(9_000L));
        long t0 = System.currentTimeMillis();
        ChatResponse response = chain.chat(List.<ChatMessage>of(UserMessage.from("probe")));
        long elapsed = System.currentTimeMillis() - t0;

        assertFalse(fallbackRan.get(), "attempt-1 must survive the slice floor");
        assertEquals("primary answered", response.aiMessage().text());
        assertTrue(elapsed >= answerMs - 300L,
                "elapsed " + elapsed + "ms must reach the 6s primary answer");
    }

    @Test
    void largeBudgetStillAllocatesSixtyPercentSlice() {
        ChatModel primary = budgetAwareProvider(50L, "primary");
        AtomicBoolean fallbackRan = new AtomicBoolean(false);
        ChatModel fallback = new ChatModel() {
            @Override
            public ChatResponse chat(List<ChatMessage> messages) {
                fallbackRan.set(true);
                return ChatResponse.builder().aiMessage(AiMessage.from("fallback answered")).build();
            }
        };
        FallbackAwareChatModel chain = new FallbackAwareChatModel(
                primary, () -> fallback, new LlmGatewayFailureClassifier(), null, "api1", "api3");
        chain.withApiFirstPolicy();
        TimeBudgetContext.set(new TimeBudget(600_000L));
        ChatResponse response = chain.chat(List.<ChatMessage>of(UserMessage.from("probe")));

        assertEquals("primary answered", response.aiMessage().text());
        assertFalse(fallbackRan.get());
        Object slice = TraceStore.get("llm.gateway.fallback.timeSliceAllocatedMs");
        long sliceMs = slice instanceof Number ? ((Number) slice).longValue() : -1L;
        assertTrue(sliceMs > 350_000L && sliceMs <= 360_000L,
                "600s budget keeps the ~60% slice (360s > 20s floor), actual=" + sliceMs);
    }
}
