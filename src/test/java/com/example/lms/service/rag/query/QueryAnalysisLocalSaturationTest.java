package com.example.lms.service.rag.query;

import com.example.lms.search.TraceStore;
import dev.langchain4j.data.message.AiMessage;
import dev.langchain4j.model.chat.ChatModel;
import dev.langchain4j.model.chat.request.ChatRequest;
import dev.langchain4j.model.chat.response.ChatResponse;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;

import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ThreadPoolExecutor;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;

import static org.junit.jupiter.api.Assertions.*;

/**
 * Ensures local {@code llmFastExecutor} queue saturation in {@link QueryAnalysisService}
 * records {@code local-saturation} instead of generic {@code analysis-error} and fails soft
 * without invoking any remote model lane.
 */
class QueryAnalysisLocalSaturationTest {

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @Test
    void saturatedExecutorAttributesLocalSaturationAndReturnsFallback() {
        AtomicInteger llmCalls = new AtomicInteger();
        ChatModel neverCalledModel = new ChatModel() {
            @Override
            public ChatResponse doChat(ChatRequest request) {
                llmCalls.incrementAndGet();
                return ChatResponse.builder().aiMessage(AiMessage.from("{}")).build();
            }
        };

        QueryAnalysisService service = new QueryAnalysisService();
        ReflectionTestUtils.setField(service, "enabled", true);
        ReflectionTestUtils.setField(service, "timeoutMs", 1000L);
        ReflectionTestUtils.setField(service, "fallbackToExploration", true);
        ReflectionTestUtils.setField(service, "apiFirstEnabled", false);
        ReflectionTestUtils.setField(service, "chatModel", neverCalledModel);

        ThreadPoolExecutor saturated = new ThreadPoolExecutor(
                1, 1, 0L, TimeUnit.MILLISECONDS,
                new ArrayBlockingQueue<>(1),
                new ThreadPoolExecutor.AbortPolicy());
        CountDownLatch hold = new CountDownLatch(1);
        try {
            saturated.execute(() -> {
                try {
                    hold.await(5, TimeUnit.SECONDS);
                } catch (InterruptedException e) {
                    Thread.currentThread().interrupt();
                }
            });
            saturated.execute(() -> { });
            ReflectionTestUtils.setField(service, "llmFastExecutor", saturated);

            TraceStore.clear();
            QueryAnalysisResult res = service.analyze("최신 Spring Boot 3.3 패치 내역 알려줘");
            assertNotNull(res);
            assertEquals(0, llmCalls.get(), "Saturated local pool must never invoke remote LLM");
            assertEquals(Boolean.TRUE, TraceStore.get("queryAnalysis.localSaturation"));
            assertEquals("local-saturation", TraceStore.get("queryAnalysis.reason"));
            assertEquals("true", TraceStore.get("queryAnalysis.bypassed"));
        } finally {
            hold.countDown();
            saturated.shutdownNow();
        }
    }
}
