package com.example.lms.service.chat;

import org.junit.jupiter.api.Test;

import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.TimeUnit;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

class ChatRunWorkerOwnershipTest {
    private final List<Runnable> evictions = new ArrayList<>();
    private final ScheduledExecutorService timer = mock(ScheduledExecutorService.class);
    private final ChatRunRegistry registry = new ChatRunRegistry(timer);

    ChatRunWorkerOwnershipTest() {
        registry.ttlSeconds = 0;
        when(timer.schedule(any(Runnable.class), eq(0L), eq(TimeUnit.SECONDS)))
                .thenAnswer(call -> {
                    evictions.add(call.getArgument(0));
                    return null;
                });
    }

    @Test
    void doneDoesNotHandOffTheSessionDuringWorkerCleanup() throws Exception {
        var original = registry.beginOrJoin(51L).context();
        var worker = registry.workerLifecycle(original);
        assertTrue(worker.enter());
        var requests = Executors.newSingleThreadExecutor();
        try {
            assertTrue(registry.markDone(original));
            var next = requests.submit(() -> registry.beginOrJoin(51L)).get(5, TimeUnit.SECONDS);
            assertFalse(next.owner(), "a worker is still finishing the previous request");
            assertTrue(next.retryableConflict());
            assertTrue(requests.submit(() -> registry.beginOrJoin(52L)).get(5, TimeUnit.SECONDS).owner());
        } finally {
            requests.shutdownNow();
            assertTrue(worker.exited());
        }
        assertTrue(registry.beginOrJoin(51L).owner());
    }

    @Test
    void immediateEvictionWaitsForExitAndCannotEraseTheReplacement() {
        var original = registry.beginOrJoin(61L).context();
        var worker = registry.workerLifecycle(original);
        assertTrue(worker.enter());
        assertTrue(registry.markDone(original));
        assertTrue(evictions.isEmpty(), "the eviction clock started before worker exit");
        assertTrue(registry.describeExact(61L, original.clientToken()).orElseThrow().terminal());
        assertTrue(worker.exited());
        assertEquals(1, evictions.size());
        var replacement = registry.beginOrJoin(61L);
        assertTrue(replacement.owner());
        evictions.get(0).run();
        assertTrue(registry.describeExact(61L, original.clientToken()).isEmpty());
        assertTrue(registry.describeExact(61L, replacement.context().clientToken()).orElseThrow().current());
    }

    @Test
    void cancellationStillWaitsForWorkerExit() {
        var original = registry.beginOrJoin(71L).context();
        var worker = registry.workerLifecycle(original);
        assertTrue(worker.enter());
        assertTrue(registry.cancelExact(71L, original.clientToken()));
        assertFalse(registry.beginOrJoin(71L).owner());
        assertTrue(evictions.isEmpty());
        assertTrue(worker.exited());
        assertTrue(registry.beginOrJoin(71L).owner());
        assertEquals(1, evictions.size());
    }

    @Test
    void completedRunWithoutWorkerEntryDoesNotBlockTheNextRequest() {
        var original = registry.beginOrJoin(81L).context();
        var worker = registry.workerLifecycle(original);
        assertTrue(registry.markDone(original));
        assertTrue(registry.beginOrJoin(81L).owner());
        assertFalse(worker.enter());
    }
}
