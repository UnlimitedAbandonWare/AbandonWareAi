package com.example.lms.search.provider;

import com.abandonware.ai.addons.budget.TimeBudget;
import com.example.lms.search.TraceStore;
import com.example.lms.service.chat.ChatRunExecutionContext;
import com.example.lms.service.chat.ChatRunRegistry;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;

import java.util.ArrayDeque;
import java.util.Queue;
import java.util.concurrent.CancellationException;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.atomic.AtomicInteger;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.doAnswer;
import static org.mockito.Mockito.mock;

class HybridSearchCancellationFocusedTest {
    private final ChatRunRegistry registry = new ChatRunRegistry();
    private final TimeBudget budget = new TimeBudget(60_000);
    private final Queue<Runnable> queue = new ArrayDeque<>();
    private final ExecutorService executor = mock(ExecutorService.class);
    private final AtomicInteger providerStarts = new AtomicInteger();

    HybridSearchCancellationFocusedTest() {
        ReflectionTestUtils.setField(registry, "replayCapacity", 16);
        ReflectionTestUtils.setField(registry, "ttlSeconds", 300);
        doAnswer(call -> {
            queue.add(call.getArgument(0));
            return null;
        }).when(executor).execute(any(Runnable.class));
    }

    @AfterEach
    void cleanUp() {
        ReflectionTestUtils.invokeMethod(registry, "shutdown");
        TraceStore.clear();
    }

    @Test
    void exactCancellationDuringQueueWaitSkipsProviderAndCancelsFuture() {
        var run = registry.beginOrJoin(17L).context();
        try (var search = searchFor(run)) {
            var attempt = search.submit(executor, providerStarts::incrementAndGet);
            assertTrue(registry.cancelExact(17L, run.clientToken()));
            queue.remove().run();

            assertEquals(0, providerStarts.get());
            assertThrows(CancellationException.class, attempt::get);
            assertFalse(budget.expired());
        }
        assertEquals(1, TraceStore.get("web.hybrid.execution.skippedBeforeStart"));
    }

    @Test
    void anAlreadyCancelledRunDoesNotConsumeAnExecutorSlot() {
        var run = registry.beginOrJoin(17L).context();
        assertTrue(registry.cancelExact(17L, run.clientToken()));
        try (var search = searchFor(run)) {
            var attempt = search.submit(executor, providerStarts::incrementAndGet);
            assertTrue(queue.isEmpty());
            assertThrows(CancellationException.class, attempt::get);
            assertEquals(0, providerStarts.get());
        }
    }

    @Test
    void unrelatedCancellationAndNoChatContextPreserveSearchWork() throws Exception {
        var stopped = registry.beginOrJoin(17L).context();
        var live = registry.beginOrJoin(18L).context();
        assertTrue(registry.cancelExact(17L, stopped.clientToken()));
        try (var search = searchFor(live)) {
            var attempt = search.submit(executor, providerStarts::incrementAndGet);
            queue.remove().run();
            assertEquals(1, attempt.get());
        }
        try (var search = new HybridSearchExecution(budget)) {
            var attempt = search.submit(executor, providerStarts::incrementAndGet);
            queue.remove().run();
            assertEquals(2, attempt.get());
        }
    }

    private HybridSearchExecution searchFor(ChatRunExecutionContext run) {
        try (var scope = ChatRunExecutionContext.bind(run)) {
            return new HybridSearchExecution(budget);
        }
    }
}
