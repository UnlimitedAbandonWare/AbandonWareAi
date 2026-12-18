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

import java.util.concurrent.CompletableFuture;

class HandlePublicationTest {
    @Test
    void completedReplyHasNoCancellableWorkerWhileCleanupIsPending() throws Exception {
        var cleanup = new CountDownLatch(1);
        var unblock = new CountDownLatch(1);
        var flights = new ConcurrentHashMap<String, CompletableFuture<String>>() {
            @Override public boolean remove(Object key, Object value) {
                cleanup.countDown();
                try { unblock.await(5, TimeUnit.SECONDS); }
                catch (InterruptedException e) { Thread.currentThread().interrupt(); }
                return super.remove(key, value);
            }
        };
        ChatModel blank = new ChatModel() {
            @Override public ChatResponse doChat(ChatRequest request) {
                long until = System.nanoTime() + TimeUnit.SECONDS.toNanos(1);
                while (System.nanoTime() < until) {
                    var future = flights.get("probe");
                    if (future != null && future.getNumberOfDependents() >= 2) break;
                    Thread.yield();
                }
                return ChatResponse.builder().aiMessage(AiMessage.from("")).build();
            }
        };
        var q = new QueryTransformer(blank, Map.of(), null);
        var pool = java.util.concurrent.Executors.newSingleThreadExecutor();
        try {
            ReflectionTestUtils.setField(q, "llmFastExecutor", pool);
            ReflectionTestUtils.setField(q, "inflight", flights);
            ReflectionTestUtils.setField(q, "novaOrchEnabled", true);
            ReflectionTestUtils.setField(q, "novaOrchQueryTransformerEnabled", true);
            ReflectionTestUtils.setField(q, "llmTimeoutMsHint", 1200L);
            ReflectionTestUtils.setField(q, "inflightTimeoutMs", 5000L);
            assertEquals("", (String) ReflectionTestUtils.invokeMethod(q, "cachedLlm", "probe"));
            assertTrue(cleanup.await(2, TimeUnit.SECONDS));
            Map<?,?> handles = (Map<?,?>) ReflectionTestUtils.getField(q, "inflightTasks");
            assertFalse(handles.containsKey("probe"), "completed worker must not remain cancellable");
        } finally {
            unblock.countDown();
            pool.shutdownNow();
            TraceStore.clear();
        }
    }
}
