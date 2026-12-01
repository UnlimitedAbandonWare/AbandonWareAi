package com.example.lms.service.routing;

import com.abandonware.ai.addons.budget.TimeBudget;
import com.abandonware.ai.addons.budget.TimeBudgetContext;
import com.example.lms.llm.DynamicChatModelFactory;
import com.example.lms.llm.gateway.FallbackAwareChatModel;
import com.example.lms.llm.gateway.LlmFailureClass;
import com.example.lms.llm.gateway.LlmGatewayException;
import com.example.lms.llm.gateway.LlmGatewayFailureClassifier;
import com.example.lms.search.TraceStore;
import dev.langchain4j.data.message.AiMessage;
import dev.langchain4j.data.message.ChatMessage;
import dev.langchain4j.data.message.UserMessage;
import dev.langchain4j.model.chat.ChatModel;
import dev.langchain4j.model.chat.response.ChatResponse;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.mockito.Mockito;
import org.springframework.test.util.ReflectionTestUtils;

import java.util.List;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicInteger;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyInt;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.isNull;
import static org.mockito.Mockito.when;

/**
 * API 메인 채팅 attempt-1 상한 회귀 고정: llm.timeout-seconds=12 가
 * llm.main-attempt-timeout-seconds(default 20) 바닥을 넘지 못하면
 * 13s TTFT 응답이 12s에서 버려지고 fallback으로 넘어간다.
 * devin-llm-timeout-12s-20261019 (Grok Bot QUEUED #3).
 */
class ApiFirstMainAttemptTimeoutFloorTest {

    // SDK 클라이언트 .timeout(transportMs) 스탠드인: 예산과 무관하게
    // transportMs에서 TIMEOUT_SOFT를 던지고, 그 전에 answerMs가 오면 응답한다.
    static ChatModel transportCappedProvider(long answerMs, long transportMs, String name) {
        return new ChatModel() {
            @Override
            public ChatResponse chat(List<ChatMessage> messages) {
                long start = System.nanoTime();
                while (System.nanoTime() - start < answerMs * 1_000_000L) {
                    if (System.nanoTime() - start >= transportMs * 1_000_000L) {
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

    private static PolicyBasedModelRouter router(DynamicChatModelFactory factory, ChatModel defaultModel) {
        RouterPolicy policy = Mockito.mock(RouterPolicy.class);
        return new PolicyBasedModelRouter(defaultModel, null, null, policy, factory);
    }

    @AfterEach
    void clearContext() {
        TraceStore.clear();
        TimeBudgetContext.clear();
    }

    @Test
    void apiFirstMainAttemptSurvivesThirteenSecondTtft() {
        ChatModel defaultModel = new ChatModel() {
            @Override
            public ChatResponse chat(List<ChatMessage> messages) {
                return ChatResponse.builder().aiMessage(AiMessage.from("default answered")).build();
            }
        };
        AtomicBoolean fallbackRan = new AtomicBoolean(false);
        ChatModel fallback = new ChatModel() {
            @Override
            public ChatResponse chat(List<ChatMessage> messages) {
                fallbackRan.set(true);
                return ChatResponse.builder().aiMessage(AiMessage.from("fallback answered")).build();
            }
        };
        AtomicInteger capturedTimeoutSec = new AtomicInteger(-1);
        DynamicChatModelFactory factory = Mockito.mock(DynamicChatModelFactory.class);
        when(factory.lcWithTimeout(anyString(), any(Double.class), isNull(), isNull(), isNull(),
                any(Integer.class), anyInt(), any(Integer.class)))
                .thenAnswer(invocation -> {
                    int capSec = ((Number) invocation.getArgument(6)).intValue();
                    capturedTimeoutSec.set(capSec);
                    ChatModel primary = transportCappedProvider(13_000L, capSec * 1_000L, "primary");
                    return new FallbackAwareChatModel(primary, () -> fallback,
                            new LlmGatewayFailureClassifier(), null, "api1", "api3")
                            .withApiFirstPolicy();
                });
        PolicyBasedModelRouter router = router(factory, defaultModel);
        ReflectionTestUtils.setField(router, "timeoutSeconds", 12);
        ReflectionTestUtils.setField(router, "apiFirstEnabled", true);
        try {
            ReflectionTestUtils.setField(router, "mainAttemptTimeoutSeconds", 20);
        } catch (RuntimeException absent) {
            // Pre-patch class has no field: default 12s ceiling applies (RED expectation).
        }

        ChatModel chain = router.routeMain("chat", null, null, null, null, "hello", false);
        TimeBudgetContext.set(new TimeBudget(60_000L));
        long t0 = System.currentTimeMillis();
        ChatResponse response = chain.chat(List.<ChatMessage>of(UserMessage.from("probe")));
        long elapsed = System.currentTimeMillis() - t0;

        assertEquals("primary answered", response.aiMessage().text(),
                "attempt-1 transport ceiling " + capturedTimeoutSec + "s must not cut a 13s API answer");
        assertFalse(fallbackRan.get(), "13s TTFT must not degrade to a fallback provider");
        assertTrue(elapsed >= 12_700L, "elapsed " + elapsed + "ms must reach the 13s primary answer");
        assertTrue(capturedTimeoutSec.get() >= 20,
                "MAIN_DEFAULT api-first attempt-1 ceiling must be >=20s, actual=" + capturedTimeoutSec.get());
    }

    @Test
    void higherConfiguredTimeoutIsNotClampedDown() {
        ChatModel defaultModel = new ChatModel() {
            @Override
            public ChatResponse chat(List<ChatMessage> messages) {
                return ChatResponse.builder().aiMessage(AiMessage.from("default answered")).build();
            }
        };
        AtomicInteger capturedTimeoutSec = new AtomicInteger(-1);
        DynamicChatModelFactory factory = Mockito.mock(DynamicChatModelFactory.class);
        when(factory.lcWithTimeout(anyString(), any(Double.class), isNull(), isNull(), isNull(),
                any(Integer.class), anyInt(), any(Integer.class)))
                .thenAnswer(invocation -> {
                    int capSec = ((Number) invocation.getArgument(6)).intValue();
                    capturedTimeoutSec.set(capSec);
                    return new ChatModel() {
                        @Override
                        public ChatResponse chat(List<ChatMessage> messages) {
                            return ChatResponse.builder().aiMessage(AiMessage.from("primary answered")).build();
                        }
                    };
                });
        PolicyBasedModelRouter router = router(factory, defaultModel);
        ReflectionTestUtils.setField(router, "timeoutSeconds", 45);
        ReflectionTestUtils.setField(router, "apiFirstEnabled", true);
        try {
            ReflectionTestUtils.setField(router, "mainAttemptTimeoutSeconds", 20);
        } catch (RuntimeException absent) {
            // Pre-patch class has no field: configured value passes through unchanged.
        }

        router.routeMain("chat", null, null, null, null, "hello", false);
        assertEquals(45, capturedTimeoutSec.get(),
                "a configured ceiling above the floor must pass through unchanged");
    }
}
