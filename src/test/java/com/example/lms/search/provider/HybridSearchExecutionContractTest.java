package com.example.lms.search.provider;

import com.abandonware.ai.addons.budget.TimeBudget;
import com.abandonware.ai.addons.budget.TimeBudgetContext;
import com.example.lms.search.TraceStore;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;

import java.util.Map;
import java.util.Set;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.Future;
import java.util.concurrent.LinkedBlockingQueue;
import java.util.concurrent.RejectedExecutionException;
import java.util.concurrent.ThreadFactory;
import java.util.concurrent.ThreadPoolExecutor;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicLong;
import java.util.function.LongSupplier;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.junit.jupiter.api.Assertions.fail;

class HybridSearchExecutionContractTest {
    @BeforeEach
    void clearThreadStateBefore() {
        TraceStore.clear();
        TimeBudgetContext.clear();
    }

    @AfterEach
    void clearThreadStateAfter() {
        TraceStore.clear();
        TimeBudgetContext.clear();
    }

    @Test
    void closedQueuedAttemptIsCancelledWithoutWorkerStartOrSkipInflation() throws Exception {
        AtomicLong clock = new AtomicLong();
        Map<String, Object> callerTrace = TraceStore.context();
        ThreadPoolExecutor executor = singleWorkerExecutor("closed-queued");
        CountDownLatch blockerStarted = new CountDownLatch(1);
        CountDownLatch releaseBlocker = new CountDownLatch(1);
        AtomicBoolean workCalled = new AtomicBoolean();
        try {
            executor.execute(() -> holdWorker(blockerStarted, releaseBlocker));
            await(blockerStarted, "blocking worker did not start");

            try (HybridSearchExecution execution = new HybridSearchExecution(budget(10_000, clock))) {
                Future<String> queued = execution.submit(executor, () -> {
                    workCalled.set(true);
                    return "unexpected";
                });

                execution.close();

                assertTrue(queued.isCancelled());
                assertEquals(1, callerTrace.get("web.hybrid.execution.cancellationRequests"));
                assertEquals(0, callerTrace.get("web.hybrid.execution.skippedBeforeStart"));
                assertEquals(1, callerTrace.get("web.hybrid.execution.submitted"));
            }
        } finally {
            releaseBlocker.countDown();
            shutdownAndAwait(executor);
        }
        assertFalse(workCalled.get());
    }

    @Test
    void budgetExpiredBeforeWorkerPickupCountsSkippedBeforeStart() throws Exception {
        AtomicLong clock = new AtomicLong();
        Map<String, Object> callerTrace = TraceStore.context();
        ThreadPoolExecutor executor = singleWorkerExecutor("expired-queued");
        CountDownLatch blockerStarted = new CountDownLatch(1);
        CountDownLatch releaseBlocker = new CountDownLatch(1);
        AtomicBoolean workCalled = new AtomicBoolean();
        try {
            executor.execute(() -> holdWorker(blockerStarted, releaseBlocker));
            await(blockerStarted, "blocking worker did not start");

            try (HybridSearchExecution execution = new HybridSearchExecution(budget(100, clock))) {
                Future<String> queued = execution.submit(executor, () -> {
                    workCalled.set(true);
                    return "unexpected";
                });

                clock.set(TimeUnit.MILLISECONDS.toNanos(100));
                releaseBlocker.countDown();

                assertNull(queued.get(5, TimeUnit.SECONDS));
                assertFalse(queued.isCancelled());
                assertFalse(workCalled.get());
            }
        } finally {
            releaseBlocker.countDown();
            shutdownAndAwait(executor);
        }
        assertEquals(1, callerTrace.get("web.hybrid.execution.skippedBeforeStart"));
        assertEquals(0, callerTrace.get("web.hybrid.execution.cancellationRequests"));
    }

    @Test
    void lateWorkerTraceWritesAreExcludedAfterClose() throws Exception {
        Map<String, Object> callerTrace = TraceStore.context();
        ThreadPoolExecutor executor = singleWorkerExecutor("late-trace");
        CountDownLatch workerStarted = new CountDownLatch(1);
        CountDownLatch releaseWorker = new CountDownLatch(1);
        CountDownLatch workerFinished = new CountDownLatch(1);
        AtomicBoolean workCompleted = new AtomicBoolean();
        try {
            try (HybridSearchExecution execution = new HybridSearchExecution(new TimeBudget(10_000))) {
                Future<String> running = execution.submit(executor, () -> {
                    try {
                        TraceStore.put("worker.beforeClose", true);
                        TraceStore.putInternal("worker.internalBeforeClose", true);
                        workerStarted.countDown();
                        if (!releaseWorker.await(5, TimeUnit.SECONDS)) {
                            return "unreleased";
                        }
                        TraceStore.put("worker.late", true);
                        TraceStore.putInternal("worker.lateInternal", true);
                        TraceStore.put("web.hybrid.execution.skippedBeforeStart", 99);
                        workCompleted.set(true);
                        return "done";
                    } finally {
                        workerFinished.countDown();
                    }
                });

                await(workerStarted, "worker did not start");
                execution.close();
                assertTrue(running.isCancelled());
                releaseWorker.countDown();
                await(workerFinished, "worker did not finish");
                assertTrue(workCompleted.get());
            }
        } finally {
            releaseWorker.countDown();
            shutdownAndAwait(executor);
        }

        assertEquals(true, callerTrace.get("worker.beforeClose"));
        assertNull(callerTrace.get("worker.late"));
        assertNull(callerTrace.get("worker.lateInternal"));
        assertEquals(0, callerTrace.get("web.hybrid.execution.skippedBeforeStart"));
        assertEquals(true, callerTrace.get("web.hybrid.execution.lateTraceExcluded"));
        assertEquals(1, callerTrace.get("web.hybrid.execution.workersRunningAtReturn"));
        assertEquals(0, callerTrace.get("web.hybrid.execution.workersFinishedAtReturn"));
        Object internalKeys = callerTrace.get("__trace.internal.keys");
        assertTrue(internalKeys instanceof Set<?>);
        assertTrue(((Set<?>) internalKeys).contains("worker.internalBeforeClose"));
        assertFalse(((Set<?>) internalKeys).contains("worker.lateInternal"));
    }

    @Test
    void saturatedCallerRunsExecutionIsRejectedBeforeInlineWork() throws Exception {
        ThreadPoolExecutor executor = new ThreadPoolExecutor(
                1,
                1,
                0L,
                TimeUnit.MILLISECONDS,
                new ArrayBlockingQueue<>(1),
                daemonThreads("caller-runs"),
                new ThreadPoolExecutor.CallerRunsPolicy());
        CountDownLatch blockerStarted = new CountDownLatch(1);
        CountDownLatch releaseBlocker = new CountDownLatch(1);
        AtomicBoolean workCalled = new AtomicBoolean();
        Map<String, Object> callerTrace = TraceStore.context();
        try {
            executor.execute(() -> holdWorker(blockerStarted, releaseBlocker));
            await(blockerStarted, "blocking worker did not start");
            executor.execute(() -> { });

            try (HybridSearchExecution execution = new HybridSearchExecution(new TimeBudget(10_000))) {
                RejectedExecutionException rejected = assertThrows(RejectedExecutionException.class,
                        () -> execution.submit(executor, () -> {
                            workCalled.set(true);
                            return "unexpected";
                        }));
                assertEquals("hybrid_search_inline_execution_rejected", rejected.getMessage());
            }

            assertFalse(workCalled.get());
            assertEquals(1, callerTrace.get("web.hybrid.execution.skippedBeforeStart"));
            assertEquals(1, callerTrace.get("web.hybrid.execution.cancellationRequests"));
        } finally {
            releaseBlocker.countDown();
            shutdownAndAwait(executor);
        }
    }

    @Test
    void cancelTrueOnWaiterDoesNotInterruptIndependentWorker() throws Exception {
        Map<String, Object> callerTrace = TraceStore.context();
        ThreadPoolExecutor executor = singleWorkerExecutor("waiter-cancel");
        CountDownLatch workerStarted = new CountDownLatch(1);
        CountDownLatch releaseWorker = new CountDownLatch(1);
        CountDownLatch workerFinished = new CountDownLatch(1);
        AtomicBoolean releaseObserved = new AtomicBoolean();
        AtomicBoolean interruptionObserved = new AtomicBoolean();
        AtomicBoolean workCompleted = new AtomicBoolean();
        try {
            try (HybridSearchExecution execution = new HybridSearchExecution(new TimeBudget(10_000))) {
                Future<String> running = execution.submit(executor, () -> {
                    try {
                        workerStarted.countDown();
                        boolean released = releaseWorker.await(5, TimeUnit.SECONDS);
                        releaseObserved.set(released);
                        interruptionObserved.set(Thread.currentThread().isInterrupted());
                        workCompleted.set(released);
                        return released ? "done" : "unreleased";
                    } finally {
                        workerFinished.countDown();
                    }
                });

                await(workerStarted, "worker did not start");
                assertTrue(running.cancel(true));
                assertTrue(running.isCancelled());
                releaseWorker.countDown();
                await(workerFinished, "worker did not finish");
            }

            assertTrue(releaseObserved.get());
            assertTrue(workCompleted.get());
            assertFalse(interruptionObserved.get());
            assertEquals(1, callerTrace.get("web.hybrid.execution.cancellationRequests"));
            assertEquals(1, callerTrace.get("web.hybrid.execution.workersFinishedAtReturn"));
            assertEquals(0, callerTrace.get("web.hybrid.execution.workersRunningAtReturn"));
        } finally {
            releaseWorker.countDown();
            shutdownAndAwait(executor);
        }
    }

    private static TimeBudget budget(long millis, AtomicLong clock) throws Exception {
        var constructor = TimeBudget.class.getDeclaredConstructor(long.class, LongSupplier.class);
        constructor.setAccessible(true);
        return constructor.newInstance(millis, (LongSupplier) clock::get);
    }

    private static ThreadPoolExecutor singleWorkerExecutor(String threadName) {
        return new ThreadPoolExecutor(
                1,
                1,
                0L,
                TimeUnit.MILLISECONDS,
                new LinkedBlockingQueue<>(),
                daemonThreads(threadName));
    }

    private static ThreadFactory daemonThreads(String prefix) {
        AtomicInteger counter = new AtomicInteger();
        return runnable -> {
            Thread thread = new Thread(runnable, prefix + "-" + counter.incrementAndGet());
            thread.setDaemon(true);
            return thread;
        };
    }

    private static void holdWorker(CountDownLatch started, CountDownLatch release) {
        started.countDown();
        try {
            release.await(5, TimeUnit.SECONDS);
        } catch (InterruptedException interrupted) {
            Thread.currentThread().interrupt();
        }
    }

    private static void await(CountDownLatch latch, String description) throws InterruptedException {
        assertTrue(latch.await(5, TimeUnit.SECONDS), description);
    }

    private static void shutdownAndAwait(ThreadPoolExecutor executor) throws InterruptedException {
        executor.shutdown();
        if (!executor.awaitTermination(5, TimeUnit.SECONDS)) {
            executor.shutdownNow();
            fail("executor did not terminate");
        }
    }
}
