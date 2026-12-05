package com.example.lms.config;

import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;

import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Future;
import java.util.concurrent.RejectedExecutionException;
import java.util.concurrent.TimeUnit;

import static org.junit.jupiter.api.Assertions.*;

class SearchExecutorConfigBoundedPoolTest {

    @Test
    void searchExecutorEnforcesBoundedQueueAndRejectsOverflowFast() throws Exception {
        SearchExecutorConfig config = new SearchExecutorConfig();
        ReflectionTestUtils.setField(config, "searchCpuWorkers", 1);
        ReflectionTestUtils.setField(config, "searchCpuQueueCapacity", 1);

        ExecutorService executor = config.searchExecutor();
        CountDownLatch started = new CountDownLatch(1);
        CountDownLatch hold = new CountDownLatch(1);
        try {
            Future<?> running = executor.submit(() -> {
                started.countDown();
                try {
                    hold.await(5, TimeUnit.SECONDS);
                } catch (InterruptedException ignored) {
                    Thread.currentThread().interrupt();
                }
            });
            assertTrue(started.await(2, TimeUnit.SECONDS));

            Future<?> queued = executor.submit(() -> {});
            assertThrows(RejectedExecutionException.class, () -> executor.submit(() -> {}));

            hold.countDown();
            running.get(2, TimeUnit.SECONDS);
            queued.get(2, TimeUnit.SECONDS);
        } finally {
            hold.countDown();
            executor.shutdownNow();
        }
    }

    @Test
    void searchExecutorClearsPoisonedThreadInterruptBeforeNextTask() throws Exception {
        SearchExecutorConfig config = new SearchExecutorConfig();
        ReflectionTestUtils.setField(config, "searchCpuWorkers", 1);
        ReflectionTestUtils.setField(config, "searchCpuQueueCapacity", 4);

        ExecutorService executor = config.searchExecutor();
        try {
            executor.submit(() -> Thread.currentThread().interrupt()).get(2, TimeUnit.SECONDS);
            Boolean secondWasInterrupted = executor.submit(() -> Thread.currentThread().isInterrupted())
                    .get(2, TimeUnit.SECONDS);
            assertFalse(secondWasInterrupted);
        } finally {
            executor.shutdownNow();
        }
    }

    @Test
    void searchIoExecutorScalesEagerlyToPreventNestedParentChildDeadlock() throws Exception {
        SearchExecutorConfig config = new SearchExecutorConfig();
        ReflectionTestUtils.setField(config, "searchIoCoreSize", 4);
        ReflectionTestUtils.setField(config, "searchIoMaxSize", 16);
        ReflectionTestUtils.setField(config, "searchIoQueueCapacity", 256);
        ReflectionTestUtils.setField(config, "searchIoKeepAliveSeconds", 30L);

        ExecutorService ioExecutor = config.searchIoExecutor();
        CountDownLatch allCoreOccupied = new CountDownLatch(4);
        try {
            java.util.List<Future<String>> outerFutures = new java.util.ArrayList<>();
            for (int i = 0; i < 4; i++) {
                final int idx = i;
                outerFutures.add(ioExecutor.submit(() -> {
                    allCoreOccupied.countDown();
                    assertTrue(allCoreOccupied.await(2, TimeUnit.SECONDS), "All 4 core workers must be occupied");
                    Future<String> inner = ioExecutor.submit(() -> "inner-ok-" + idx);
                    return inner.get(500, TimeUnit.MILLISECONDS);
                }));
            }
            for (int i = 0; i < 4; i++) {
                assertEquals("inner-ok-" + i, outerFutures.get(i).get(2, TimeUnit.SECONDS));
            }
        } finally {
            ioExecutor.shutdownNow();
        }
    }

    @Test
    void searchIoExecutorStillRejectsWhenMaxWorkersAndBoundedQueueSaturate() throws Exception {
        SearchExecutorConfig config = new SearchExecutorConfig();
        ReflectionTestUtils.setField(config, "searchIoCoreSize", 1);
        ReflectionTestUtils.setField(config, "searchIoMaxSize", 2);
        ReflectionTestUtils.setField(config, "searchIoQueueCapacity", 2);
        ReflectionTestUtils.setField(config, "searchIoKeepAliveSeconds", 30L);

        ExecutorService ioExecutor = config.searchIoExecutor();
        CountDownLatch bothWorkersBusy = new CountDownLatch(2);
        CountDownLatch hold = new CountDownLatch(1);
        try {
            for (int i = 0; i < 2; i++) {
                ioExecutor.submit(() -> {
                    bothWorkersBusy.countDown();
                    try {
                        hold.await(5, TimeUnit.SECONDS);
                    } catch (InterruptedException ignored) {
                        Thread.currentThread().interrupt();
                    }
                });
            }
            assertTrue(bothWorkersBusy.await(2, TimeUnit.SECONDS));
            Future<?> q1 = ioExecutor.submit(() -> {});
            Future<?> q2 = ioExecutor.submit(() -> {});
            assertThrows(RejectedExecutionException.class, () -> ioExecutor.submit(() -> {}));

            hold.countDown();
            q1.get(2, TimeUnit.SECONDS);
            q2.get(2, TimeUnit.SECONDS);
        } finally {
            hold.countDown();
            ioExecutor.shutdownNow();
        }
    }
}
