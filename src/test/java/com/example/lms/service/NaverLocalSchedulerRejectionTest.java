package com.example.lms.service;

import org.junit.jupiter.api.Test;
import org.springframework.http.HttpHeaders;
import org.springframework.web.reactive.function.client.WebClientResponseException;
import reactor.core.publisher.Mono;
import reactor.core.scheduler.Scheduler;
import reactor.core.scheduler.Schedulers;

import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ThreadPoolExecutor;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicReference;

import static org.junit.jupiter.api.Assertions.*;

/**
 * Local scheduler saturation on the Naver wire subscription must not be reported as a
 * provider fault (and must not feed the Naver provider breaker as REJECTED).
 */
class NaverLocalSchedulerRejectionTest {

    /** Reproduces the production shape: Reactor subscribeOn over a saturated bounded AbortPolicy pool. */
    private static Throwable observeSaturatedSubscribeOnError() throws Exception {
        ThreadPoolExecutor saturated = new ThreadPoolExecutor(1, 1, 0L, TimeUnit.MILLISECONDS,
                new ArrayBlockingQueue<>(1), new ThreadPoolExecutor.AbortPolicy());
        CountDownLatch hold = new CountDownLatch(1);
        try {
            saturated.execute(() -> {
                try { hold.await(5, TimeUnit.SECONDS); } catch (InterruptedException e) { Thread.currentThread().interrupt(); }
            });
            saturated.execute(() -> { });
            Scheduler scheduler = Schedulers.fromExecutor(saturated::execute);
            AtomicReference<Throwable> seen = new AtomicReference<>();
            try {
                Mono.fromCallable(() -> "wire").subscribeOn(scheduler).block(java.time.Duration.ofSeconds(2));
            } catch (Throwable error) {
                seen.set(error);
            }
            return seen.get();
        } finally {
            hold.countDown();
            saturated.shutdownNow();
        }
    }

    @Test
    void reactorSubscribeOnSaturationIsClassifiedAsLocalAdmission() throws Exception {
        Throwable error = observeSaturatedSubscribeOnError();
        assertNotNull(error, "saturated scheduler must surface an error to the subscriber");
        assertTrue(NaverSearchService.isLocalSchedulingRejection(error));
        assertEquals("local-saturation", NaverSearchService.naverFailureReasonForTest(error));
        assertEquals("LOCAL_ADMISSION", NaverSearchService.classifyNaverFailureClassForTest(error));
    }

    @Test
    void realProviderOverloadKeepsProviderClassification() {
        WebClientResponseException overloaded = WebClientResponseException.create(
                503, "Service Unavailable", HttpHeaders.EMPTY, new byte[0], null);
        assertFalse(NaverSearchService.isLocalSchedulingRejection(overloaded));
        assertNotEquals("LOCAL_ADMISSION", NaverSearchService.classifyNaverFailureClassForTest(overloaded));

        WebClientResponseException limited = WebClientResponseException.create(
                429, "Too Many Requests", HttpHeaders.EMPTY, new byte[0], null);
        assertEquals("RATE_LIMIT", NaverSearchService.classifyNaverFailureClassForTest(limited));
    }

    @Test
    void genericFailureStillProviderErrorAndNullSafe() {
        assertFalse(NaverSearchService.isLocalSchedulingRejection(null));
        assertEquals("PROVIDER_ERROR",
                NaverSearchService.classifyNaverFailureClassForTest(new IllegalStateException("boom")));
    }

    @Test
    void wrappedNaverClassifiedLocalAdmissionRetainsLocalSaturationReason() throws Exception {
        Class<?> failureType = null;
        for (Class<?> inner : NaverSearchService.class.getDeclaredClasses()) {
            if ("NaverClassifiedFailure".equals(inner.getSimpleName())) {
                failureType = inner;
                break;
            }
        }
        assertNotNull(failureType, "NaverClassifiedFailure inner class must exist");
        var ctor = failureType.getDeclaredConstructor(String.class);
        ctor.setAccessible(true);
        Throwable classified = (Throwable) ctor.newInstance("LOCAL_ADMISSION");
        RuntimeException wrapped = new RuntimeException("rrf-wrapper", classified);

        assertEquals("local-saturation", NaverSearchService.naverFailureReasonForTest(wrapped));
        assertEquals("LOCAL_ADMISSION", NaverSearchService.classifyNaverFailureClassForTest(wrapped));
    }
}
