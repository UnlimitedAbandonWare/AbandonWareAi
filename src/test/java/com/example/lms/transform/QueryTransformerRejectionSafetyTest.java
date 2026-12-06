package com.example.lms.transform;

import com.example.lms.search.TraceStore;
import dev.langchain4j.data.message.AiMessage;
import dev.langchain4j.model.chat.ChatModel;
import dev.langchain4j.model.chat.request.ChatRequest;
import dev.langchain4j.model.chat.response.ChatResponse;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;

import java.util.List;
import java.util.Map;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.ThreadPoolExecutor;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;

import static org.junit.jupiter.api.Assertions.*;

/**
 * Verifies that local bounded executor rejection or synchronous completion inside
 * {@link QueryTransformer} never triggers {@code ConcurrentHashMap} Recursive update,
 * never leaks {@code inflight}/{@code inflightTasks} handles, and recovers cleanly
 * once pool capacity is restored.
 */
class QueryTransformerRejectionSafetyTest {

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @Test
    void saturatedLlmFastExecutorFailsSoftWithoutRecursiveUpdateOrMapLeak() throws Exception {
        AtomicInteger modelCalls = new AtomicInteger();
        ChatModel fakeModel = new ChatModel() {
            @Override
            public ChatResponse doChat(ChatRequest chatRequest) {
                modelCalls.incrementAndGet();
                return ChatResponse.builder().aiMessage(AiMessage.from("TECHNICAL_HOW_TO")).build();
            }
        };

        QueryTransformer qtx = new QueryTransformer(fakeModel, Map.of(), null);
        ReflectionTestUtils.setField(qtx, "novaOrchEnabled", true);
        ReflectionTestUtils.setField(qtx, "novaOrchQueryTransformerEnabled", true);
        ReflectionTestUtils.setField(qtx, "novaOrchQueryTransformerCheapEnabled", true);
        ReflectionTestUtils.setField(qtx, "llmTimeoutMsHint", 600L);
        ReflectionTestUtils.setField(qtx, "llmHintTimeoutFloorMs", 100L);
        ReflectionTestUtils.setField(qtx, "inflightTimeoutMs", 2000L);

        ThreadPoolExecutor saturated = new ThreadPoolExecutor(
                1, 1, 0L, TimeUnit.MILLISECONDS,
                new ArrayBlockingQueue<>(1),
                new ThreadPoolExecutor.AbortPolicy());
        CountDownLatch blocker = new CountDownLatch(1);
        try {
            saturated.execute(() -> {
                try {
                    blocker.await(5, TimeUnit.SECONDS);
                } catch (InterruptedException e) {
                    Thread.currentThread().interrupt();
                }
            });
            saturated.execute(() -> { });
            ReflectionTestUtils.setField(qtx, "llmFastExecutor", saturated);

            TraceStore.clear();
            List<String> out = assertDoesNotThrow(() -> qtx.transform("", "스프링 부트 스레드풀 설정 방법"));
            assertNotNull(out);
            assertFalse(out.isEmpty());
            assertEquals(0, modelCalls.get(), "Rejected submission must never invoke remote ChatModel");
            assertEquals(Boolean.TRUE, TraceStore.get("aux.queryTransformer.localSaturation"));

            ConcurrentHashMap<?, ?> inflight =
                    (ConcurrentHashMap<?, ?>) ReflectionTestUtils.getField(qtx, "inflight");
            ConcurrentHashMap<?, ?> inflightTasks =
                    (ConcurrentHashMap<?, ?>) ReflectionTestUtils.getField(qtx, "inflightTasks");
            assertNotNull(inflight);
            assertNotNull(inflightTasks);
            assertTrue(inflight.isEmpty(), "inflight map must not retain stale completed future");
            assertTrue(inflightTasks.isEmpty(), "inflightTasks map must not leak rejected FutureTask");

            // Drain blocker and prove subsequent request recovers cleanly on the same flightKey.
            blocker.countDown();
            Thread.sleep(50L);
            List<String> recovered = assertDoesNotThrow(() -> qtx.transform("", "스프링 부트 스레드풀 설정 방법"));
            assertNotNull(recovered);
            assertTrue(modelCalls.get() >= 1, "Drained executor must allow subsequent LLM query transform");
            assertTrue(inflight.isEmpty());
            assertTrue(inflightTasks.isEmpty());
        } finally {
            blocker.countDown();
            saturated.shutdownNow();
        }
    }

    @Test
    void synchronousInlineExecutorCompletionCleansInflightWithoutRecursiveUpdate() {
        ChatModel fakeModel = new ChatModel() {
            @Override
            public ChatResponse doChat(ChatRequest chatRequest) {
                return ChatResponse.builder().aiMessage(AiMessage.from("스프링 부트 스레드풀 가이드")).build();
            }
        };
        QueryTransformer qtx = new QueryTransformer(fakeModel, Map.of(), null);
        ReflectionTestUtils.setField(qtx, "novaOrchEnabled", true);
        ReflectionTestUtils.setField(qtx, "novaOrchQueryTransformerEnabled", true);
        ReflectionTestUtils.setField(qtx, "llmTimeoutMsHint", 600L);
        ReflectionTestUtils.setField(qtx, "inflightTimeoutMs", 2000L);

        ExecutorService directExecutor = new java.util.concurrent.AbstractExecutorService() {
            private volatile boolean shutdown;
            @Override public void shutdown() { shutdown = true; }
            @Override public List<Runnable> shutdownNow() { shutdown = true; return List.of(); }
            @Override public boolean isShutdown() { return shutdown; }
            @Override public boolean isTerminated() { return shutdown; }
            @Override public boolean awaitTermination(long timeout, TimeUnit unit) { return true; }
            @Override public void execute(Runnable command) { command.run(); }
        };
        ReflectionTestUtils.setField(qtx, "llmFastExecutor", directExecutor);

        List<String> out = assertDoesNotThrow(() -> qtx.transform("", "스프링 부트 스레드풀 설정"));
        assertNotNull(out);
        ConcurrentHashMap<?, ?> inflight =
                (ConcurrentHashMap<?, ?>) ReflectionTestUtils.getField(qtx, "inflight");
        ConcurrentHashMap<?, ?> inflightTasks =
                (ConcurrentHashMap<?, ?>) ReflectionTestUtils.getField(qtx, "inflightTasks");
        assertTrue(inflight.isEmpty());
        assertTrue(inflightTasks.isEmpty());
    }

    @Test
    @SuppressWarnings("unchecked")
    void delayedPriorCleanupDoesNotEvictSuccessorTaskHandleOnSameKey() throws Exception {
        CountDownLatch bEntered = new CountDownLatch(1);
        CountDownLatch releaseB = new CountDownLatch(1);
        AtomicInteger callSeq = new AtomicInteger();

        ChatModel stagedModel = new ChatModel() {
            @Override
            public ChatResponse doChat(ChatRequest chatRequest) {
                int n = callSeq.incrementAndGet();
                if (n == 1) {
                    // Blank result so llmCache is not populated, forcing Request B to enter inflight
                    return ChatResponse.builder().aiMessage(AiMessage.from("")).build();
                }
                bEntered.countDown();
                try {
                    releaseB.await(5, TimeUnit.SECONDS);
                } catch (InterruptedException e) {
                    Thread.currentThread().interrupt();
                }
                return ChatResponse.builder().aiMessage(AiMessage.from("TECHNICAL_HOW_TO")).build();
            }
        };

        QueryTransformer qtx = new QueryTransformer(stagedModel, Map.of(), null);
        ReflectionTestUtils.setField(qtx, "novaOrchEnabled", true);
        ReflectionTestUtils.setField(qtx, "novaOrchQueryTransformerEnabled", true);
        ReflectionTestUtils.setField(qtx, "llmTimeoutMsHint", 1200L);
        ReflectionTestUtils.setField(qtx, "inflightTimeoutMs", 5000L);

        ExecutorService pool = java.util.concurrent.Executors.newFixedThreadPool(2);
        ReflectionTestUtils.setField(qtx, "llmFastExecutor", pool);

        try {
            ConcurrentHashMap<String, Object> inflightTasks =
                    (ConcurrentHashMap<String, Object>) ReflectionTestUtils.getField(qtx, "inflightTasks");
            assertNotNull(inflightTasks);

            // Request A finishes with blank output (not cached) and cleans its own handle.
            ReflectionTestUtils.invokeMethod(qtx, "cachedLlm", "same-flight-key-prompt");
            assertTrue(inflightTasks.isEmpty());

            // Simulate a stale/delayed removal attempt from Request A using a dummy prior handle while Request B is active:
            java.util.concurrent.Future<String> reqB = pool.submit(() ->
                    (String) ReflectionTestUtils.invokeMethod(qtx, "cachedLlm", "same-flight-key-prompt"));
            assertTrue(bEntered.await(2, TimeUnit.SECONDS), "Request B worker must be in flight");
            assertEquals(1, inflightTasks.size(), "Request B must own an active inflightTasks handle");
            Object handleB = inflightTasks.get("same-flight-key-prompt");
            assertNotNull(handleB);

            // Conditional 2-arg remove with a stale prior handle must NOT evict Request B's handle:
            Object staleHandleA = new java.util.concurrent.FutureTask<>(() -> null);
            assertFalse(inflightTasks.remove("same-flight-key-prompt", staleHandleA));
            assertSame(handleB, inflightTasks.get("same-flight-key-prompt"),
                    "Successor Request B cancellation handle must remain intact");

            releaseB.countDown();
            assertEquals("TECHNICAL_HOW_TO", reqB.get(2, TimeUnit.SECONDS));
            long cleanupDeadline = System.nanoTime() + TimeUnit.MILLISECONDS.toNanos(500);
            while (!inflightTasks.isEmpty() && System.nanoTime() < cleanupDeadline) {
                Thread.onSpinWait();
            }
            assertTrue(inflightTasks.isEmpty());
        } finally {
            releaseB.countDown();
            pool.shutdownNow();
        }
    }
}
