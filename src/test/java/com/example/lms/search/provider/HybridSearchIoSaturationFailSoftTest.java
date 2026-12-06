package com.example.lms.search.provider;

import com.example.lms.infra.resilience.NightmareBreaker;
import com.example.lms.search.TraceStore;
import com.example.lms.service.NaverSearchService;
import com.example.lms.service.web.BraveSearchService;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.test.util.ReflectionTestUtils;

import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.BlockingQueue;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.SynchronousQueue;
import java.util.concurrent.ThreadPoolExecutor;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;

import static org.junit.jupiter.api.Assertions.assertDoesNotThrow;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;

class HybridSearchIoSaturationFailSoftTest {

    @ParameterizedTest(name = "search I/O queue capacity {0}")
    @ValueSource(ints = {0, 1})
    void publicLightReturnsEmptyAndReportsLocalSaturation(int queueCapacity) throws InterruptedException {
        var naver = mock(NaverSearchService.class);
        var brave = mock(BraveSearchService.class);
        var breaker = mock(NightmareBreaker.class);
        when(naver.isEnabled()).thenReturn(true);
        when(brave.isEnabled()).thenReturn(true);
        var provider = new HybridWebSearchProvider(naver, brave);
        ReflectionTestUtils.setField(provider, "nightmareBreaker", breaker);

        var workerStarted = new CountDownLatch(1);
        var releaseWorker = new CountDownLatch(1);
        var rejections = new AtomicInteger();
        var abortPolicy = new ThreadPoolExecutor.AbortPolicy();
        BlockingQueue<Runnable> queue = queueCapacity == 0
                ? new SynchronousQueue<>() : new ArrayBlockingQueue<>(queueCapacity);
        var executor = new ThreadPoolExecutor(1, 1, 0L, TimeUnit.MILLISECONDS, queue, (task, pool) -> {
            rejections.incrementAndGet();
            abortPolicy.rejectedExecution(task, pool);
        });

        TraceStore.clear();
        try {
            executor.submit(() -> {
                workerStarted.countDown();
                releaseWorker.await();
                return null;
            });
            assertTrue(workerStarted.await(5, TimeUnit.SECONDS), "search I/O worker did not start");
            if (queueCapacity == 1) {
                executor.submit(() -> { });
            }
            assertEquals(0, queue.remainingCapacity());

            ReflectionTestUtils.setField(provider, "searchIoExecutor", executor);
            TraceStore.putInternal("web.publicLight", true);

            var result = assertDoesNotThrow(() -> provider.searchWithTrace("Atlas Telescope", 3));

            assertTrue(rejections.get() > 0, "the search must encounter the executor's AbortPolicy");
            assertTrue(result.snippets().isEmpty());
            assertEquals("executor_saturated", TraceStore.get("chat.search.light.reason"));
            assertEquals("EXECUTOR_SATURATED", result.trace().outcomeClass);
            verifyNoInteractions(naver, brave, breaker);
        } finally {
            releaseWorker.countDown();
            executor.shutdownNow();
            TraceStore.clear();
        }
    }
}
