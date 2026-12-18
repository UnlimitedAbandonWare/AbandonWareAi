package com.example.lms.transform;

import ai.abandonware.nova.orch.failpattern.FailurePatternOrchestrator;
import ai.abandonware.nova.orch.aop.LlmRouterAspect;
import com.example.lms.search.TraceStore;
import com.example.lms.service.chat.ChatRunExecutionContext;
import com.example.lms.service.chat.ChatRunRegistry;
import dev.langchain4j.data.message.AiMessage;
import dev.langchain4j.model.chat.ChatModel;
import dev.langchain4j.model.chat.response.ChatResponse;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;

import java.net.SocketTimeoutException;
import java.util.Map;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;
import java.util.function.BooleanSupplier;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.anyList;
import static org.mockito.ArgumentMatchers.anyInt;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

class QueryTransformerCooldownScopeTest {

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    private static ChatResponse response(String text) {
        return ChatResponse.builder().aiMessage(AiMessage.from(text)).build();
    }

    private static QueryTransformer newTransformer(ChatModel model, ExecutorService executor) {
        QueryTransformer transformer = new QueryTransformer(model, Map.of(), null);
        ReflectionTestUtils.setField(transformer, "novaOrchEnabled", true);
        ReflectionTestUtils.setField(transformer, "novaOrchQueryTransformerEnabled", true);
        ReflectionTestUtils.setField(transformer, "novaOrchQueryTransformerCheapEnabled", true);
        ReflectionTestUtils.setField(transformer, "apiFirstEnabled", false);
        ReflectionTestUtils.setField(transformer, "llmFastExecutor", executor);
        ReflectionTestUtils.setField(transformer, "llmTimeoutMsHint", 30L);
        ReflectionTestUtils.setField(transformer, "llmHintTimeoutFloorMs", 0L);
        ReflectionTestUtils.setField(transformer, "llmMinLiveBudgetMs", 0L);
        ReflectionTestUtils.setField(transformer, "inflightTimeoutMs", 3_000L);
        ReflectionTestUtils.setField(transformer, "llmTimeoutOpenHintMs", 1_000L);
        ReflectionTestUtils.setField(transformer, "qtxSoftCooldownBaseMs", 1_000L);
        ReflectionTestUtils.setField(transformer, "qtxSoftCooldownMaxMs", 4_000L);
        ReflectionTestUtils.setField(transformer, "qtxSoftCooldownDecayWindowMs", 8_000L);
        ReflectionTestUtils.setField(transformer, "qtxSoftCooldownCoalesceWindowMs", 0L);
        return transformer;
    }

    private static String invokeCachedLlm(QueryTransformer transformer, String prompt) {
        return ReflectionTestUtils.invokeMethod(transformer, "cachedLlm", prompt);
    }

    private static void awaitTrue(BooleanSupplier condition, String description) throws InterruptedException {
        long deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(3);
        while (System.nanoTime() < deadline) {
            if (condition.getAsBoolean()) {
                return;
            }
            Thread.sleep(20L);
        }
        throw new AssertionError("timed out waiting for " + description);
    }

    @Test
    void completedOAuthRewriteIsReusedOnlyWithinItsRun() throws Exception {
        ExecutorService executor = Executors.newSingleThreadExecutor();
        ChatRunRegistry registry = new ChatRunRegistry();
        try {
            AtomicInteger calls = new AtomicInteger();
            ChatModel api = mock(ChatModel.class);
            when(api.chat(anyList())).thenAnswer(call -> response("rewrite " + calls.incrementAndGet()));
            LlmRouterAspect router = mock(LlmRouterAspect.class);
            when(router.apiAttempt(anyString(), anyInt(), anyInt())).thenReturn(api);
            QueryTransformer transformer = newTransformer(mock(ChatModel.class), executor);
            ReflectionTestUtils.setField(transformer, "llmRouterAspect", router);
            ReflectionTestUtils.setField(transformer, "apiFirstEnabled", true);
            ReflectionTestUtils.setField(transformer, "apiFirstRoute", "chatgpt-oauth:auto");
            ReflectionTestUtils.setField(transformer, "llmTimeoutMsHint", 3000L);

            for (int i = 1; i <= 3; i++) {
                var run = registry.beginOrJoin((long) i).context();
                run.requireChatOAuth((i == 3 ? "b" : "a").repeat(64), "chatgpt-oauth:synthetic");
                try (var ignored = ChatRunExecutionContext.bind(run)) {
                    assertEquals("rewrite " + i, invokeCachedLlm(transformer, "shared fixture"));
                    // Let the single worker finish publishing the cache entry before the second lookup.
                    executor.submit(() -> {}).get(3, TimeUnit.SECONDS);
                    assertEquals("rewrite " + i, invokeCachedLlm(transformer, "shared fixture"));
                    assertEquals(i, calls.get());
                }
            }
        } finally {
            executor.shutdownNow();
            ReflectionTestUtils.invokeMethod(registry, "shutdown");
        }
    }

    @Test
    void hintTimeoutStaysRequestLocalAndAllowsIndependentCallerExpiryAndCacheCompletion() throws Exception {
        ExecutorService executor = Executors.newCachedThreadPool();
        CountDownLatch workerStarted = new CountDownLatch(1);
        CountDownLatch release = new CountDownLatch(1);
        AtomicInteger calls = new AtomicInteger();
        ChatModel model = mock(ChatModel.class);
        when(model.chat(anyList())).thenAnswer(invocation -> {
            int call = calls.incrementAndGet();
            if (call == 1) {
                workerStarted.countDown();
                release.await(3, TimeUnit.SECONDS);
                return response("slow-ok");
            }
            return response("fast-ok");
        });
        QueryTransformer transformer = newTransformer(model, executor);
        try {
            assertEquals("", invokeCachedLlm(transformer, "prompt-A"));
            assertTrue(workerStarted.await(1, TimeUnit.SECONDS));
            assertEquals(0L, transformer.getSoftCooldownRemainingMs());
            assertEquals(true, TraceStore.get("qtx.localHint.active"));
            assertEquals("request", TraceStore.get("qtx.localHint.scope"));
            assertEquals("hint_timeout", TraceStore.get("qtx.localHint.reason"));

            Map<String, Object> requestA = TraceStore.context();
            assertEquals("", invokeCachedLlm(transformer, "prompt-local-second"));
            assertEquals("requestLocalHint", TraceStore.get("qtx.bypass.trigger"));
            assertEquals("request", TraceStore.get("qtx.bypass.scope"));
            int callsAfterLocalBypass = calls.get();

            TraceStore.clear();
            assertEquals("fast-ok", invokeCachedLlm(transformer, "prompt-independent-B"));
            assertTrue(calls.get() > callsAfterLocalBypass);

            TraceStore.installContext(requestA);
            TraceStore.put("qtx.localHint.untilMs", System.currentTimeMillis() - 1L);
            assertEquals("fast-ok", invokeCachedLlm(transformer, "prompt-after-expiry"));
            assertEquals(true, TraceStore.get("qtx.localHint.expired"));

            release.countDown();
            int callsBeforeCacheRead = calls.get();
            awaitTrue(() -> {
                TraceStore.clear();
                return "slow-ok".equals(invokeCachedLlm(transformer, "prompt-A"));
            }, "background in-flight completion warming the cache");
            assertEquals(callsBeforeCacheRead, calls.get());
        } finally {
            release.countDown();
            executor.shutdownNow();
        }
    }

    @Test
    void blankAndFriendShieldAreInFlightLocalRatherThanRouteCooldown() throws Exception {
        assertSemanticDegradationIsLocal(" ", "blank");
        assertSemanticDegradationIsLocal("죄송합니다", "friendshield");
    }

    private static void assertSemanticDegradationIsLocal(String modelText, String expectedReason) throws Exception {
        ExecutorService executor = Executors.newCachedThreadPool();
        AtomicInteger calls = new AtomicInteger();
        ChatModel model = mock(ChatModel.class);
        when(model.chat(anyList())).thenAnswer(invocation -> {
            int call = calls.incrementAndGet();
            return response(call == 1 ? modelText : "ok");
        });
        QueryTransformer transformer = newTransformer(model, executor);
        try {
            assertEquals("", invokeCachedLlm(transformer, "shape-" + expectedReason));
            awaitTrue(() -> Boolean.TRUE.equals(TraceStore.get("qtx.localHint.active")), expectedReason + " local hint");
            assertEquals(0L, transformer.getSoftCooldownRemainingMs());
            assertEquals("inflight", TraceStore.get("qtx.localHint.scope"));
            assertEquals(expectedReason, TraceStore.get("qtx.localHint.reason"));

            TraceStore.clear();
            assertEquals("ok", invokeCachedLlm(transformer, "independent-after-" + expectedReason));
        } finally {
            executor.shutdownNow();
        }
    }

    @Test
    void transportTimeoutAndQuotaRateLimitRetainRouteScopedBackoff() throws Exception {
        assertRouteFailureCooldown(new IllegalStateException(new SocketTimeoutException("timed out")), "transport-timeout");
        assertRouteFailureCooldown(new IllegalStateException("429 too many requests"), "quota-rate-limit");
    }

    private static void assertRouteFailureCooldown(RuntimeException failure, String label) throws Exception {
        ExecutorService executor = Executors.newCachedThreadPool();
        AtomicInteger calls = new AtomicInteger();
        ChatModel model = mock(ChatModel.class);
        when(model.chat(anyList())).thenAnswer(invocation -> {
            calls.incrementAndGet();
            throw failure;
        });
        QueryTransformer transformer = newTransformer(model, executor);
        try {
            assertEquals("", invokeCachedLlm(transformer, "failure-" + label));
            awaitTrue(() -> transformer.getSoftCooldownRemainingMs() > 0L, label + " qtx soft cooldown");
            TraceStore.clear();
            assertEquals("", invokeCachedLlm(transformer, "blocked-" + label));
            assertEquals("qtxSoftCooldown", TraceStore.get("qtx.bypass.trigger"));
            assertEquals("failure-cooldown", TraceStore.get("qtx.bypass.reason"));
            assertEquals("aux-route:qtx", TraceStore.get("qtx.bypass.scope"));
            assertEquals(1, calls.get());
        } finally {
            executor.shutdownNow();
        }
    }

    @Test
    void canonicalFailurePatternCooldownKeepsDistinctTrigger() {
        ExecutorService executor = Executors.newCachedThreadPool();
        ChatModel model = mock(ChatModel.class);
        when(model.chat(anyList())).thenAnswer(invocation -> response("ok"));
        FailurePatternOrchestrator failurePatterns = mock(FailurePatternOrchestrator.class);
        when(failurePatterns.isCoolingDown("qtx")).thenReturn(true);
        QueryTransformer transformer = newTransformer(model, executor);
        try {
            ReflectionTestUtils.setField(transformer, "failurePatterns", failurePatterns);
            assertEquals("", invokeCachedLlm(transformer, "canonical-cooldown"));
            assertEquals("failureCooldown", TraceStore.get("qtx.bypass.trigger"));
            assertEquals("failure-cooldown", TraceStore.get("qtx.bypass.reason"));
            assertEquals("failure-registry:qtx", TraceStore.get("qtx.bypass.scope"));
            verify(model, never()).chat(anyList());
        } finally {
            executor.shutdownNow();
        }
    }

    @Test
    void existingInflightCompletionCanBeJoinedDuringRouteCooldown() throws Exception {
        ExecutorService executor = Executors.newCachedThreadPool();
        CountDownLatch slowStarted = new CountDownLatch(1);
        CountDownLatch release = new CountDownLatch(1);
        AtomicInteger calls = new AtomicInteger();
        ChatModel model = mock(ChatModel.class);
        when(model.chat(anyList())).thenAnswer(invocation -> {
            int call = calls.incrementAndGet();
            if (call == 1) {
                slowStarted.countDown();
                release.await(3, TimeUnit.SECONDS);
                return response("shared-ok");
            }
            if (call == 2) {
                throw new IllegalStateException(new SocketTimeoutException("timed out"));
            }
            return response("unexpected-new-call");
        });
        QueryTransformer transformer = newTransformer(model, executor);
        try {
            Future<String> firstCaller = executor.submit(() -> invokeCachedLlm(transformer, "shared-prompt"));
            assertTrue(slowStarted.await(1, TimeUnit.SECONDS));
            assertEquals("", firstCaller.get(2, TimeUnit.SECONDS));

            assertEquals("", invokeCachedLlm(transformer, "transport-failure"));
            awaitTrue(() -> transformer.getSoftCooldownRemainingMs() > 0L, "route cooldown before join");

            Future<String> joiner = executor.submit(
                    () -> transformer.withLlmTimeoutMsHint(1_500L, () -> invokeCachedLlm(transformer, "shared-prompt")));
            Thread.sleep(100L);
            release.countDown();
            assertEquals("shared-ok", joiner.get(2, TimeUnit.SECONDS));
            assertEquals(2, calls.get());
        } finally {
            release.countDown();
            executor.shutdownNow();
        }
    }

    @Test
    void callerCancellationStaysTerminalAndDoesNotArmCooldown() throws Exception {
        ExecutorService executor = Executors.newCachedThreadPool();
        CountDownLatch workerStarted = new CountDownLatch(1);
        CountDownLatch release = new CountDownLatch(1);
        AtomicInteger calls = new AtomicInteger();
        AtomicReference<String> result = new AtomicReference<>();
        AtomicReference<Throwable> failure = new AtomicReference<>();
        ChatModel model = mock(ChatModel.class);
        when(model.chat(anyList())).thenAnswer(invocation -> {
            calls.incrementAndGet();
            workerStarted.countDown();
            try {
                release.await(3, TimeUnit.SECONDS);
            } catch (InterruptedException interrupted) {
                throw new IllegalStateException(interrupted);
            }
            return response("late-ok");
        });
        QueryTransformer transformer = newTransformer(model, executor);
        try {
            Thread caller = new Thread(() -> {
                try {
                    result.set(invokeCachedLlm(transformer, "cancelled-prompt"));
                } catch (Throwable t) {
                    failure.set(t);
                }
            }, "qtx-cancellation-test");
            caller.start();
            assertTrue(workerStarted.await(1, TimeUnit.SECONDS));
            caller.interrupt();
            caller.join(2_000L);
            assertFalse(caller.isAlive());
            assertNull(failure.get());
            assertEquals("", result.get());
            release.countDown();
            Thread.sleep(100L);
            assertEquals(0L, transformer.getSoftCooldownRemainingMs());
            assertEquals(1, calls.get());
        } finally {
            release.countDown();
            executor.shutdownNow();
        }
    }
}
