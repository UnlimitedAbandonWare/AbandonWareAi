package com.example.lms.service;

import com.example.lms.search.TraceStore;
import com.example.lms.service.redis.RedisCooldownService;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.web.reactive.function.client.WebClient;
import redis.clients.jedis.exceptions.JedisConnectionException;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.anyLong;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

class NaverSearchRedisFailSoftFocusedTest {

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @Test
    void tripsFailSoftBackoffAfterFirstJedisFailureWithoutPerCallFaultSpam() {
        RedisCooldownService cooldown = mock(RedisCooldownService.class);
        when(cooldown.setNxEx(anyString(), anyString(), anyLong()))
                .thenThrow(new JedisConnectionException("connection refused"));

        NaverSearchService svc = new NaverSearchService(
                null, null, null, null, null, null, null,
                "", "", "", 100L, 60L, null, null,
                WebClient.builder().baseUrl("http://127.0.0.1:9").build(),
                null, cooldown);

        assertTrue(svc.acquireRedisCooldownLock("spring boot test"));
        assertTrue(svc.acquireRedisCooldownLock("spring boot test"));
        assertTrue(svc.acquireRedisCooldownLock("spring boot test 2"));

        // Jedis is probed once when failing, then skipped during the active backoff window.
        verify(cooldown, times(1)).setNxEx(anyString(), anyString(), anyLong());
        assertEquals(Boolean.TRUE, TraceStore.get("naver.redis.cooldown.backoffActive"));
        assertEquals(Boolean.TRUE, TraceStore.get("web.naver.suppressed.cooldown.lock"));
        assertEquals("JedisConnectionException", TraceStore.get("web.naver.suppressed.cooldown.lock.errorType"));
    }

    @Test
    void preservesDistributedLockBehaviorWhenRedisIsHealthy() {
        RedisCooldownService cooldown = mock(RedisCooldownService.class);
        when(cooldown.setNxEx(anyString(), anyString(), anyLong())).thenReturn(true, false);

        NaverSearchService svc = new NaverSearchService(
                null, null, null, null, null, null, null,
                "", "", "", 100L, 60L, null, null,
                WebClient.builder().baseUrl("http://127.0.0.1:9").build(),
                null, cooldown);

        assertTrue(svc.acquireRedisCooldownLock("healthy query"));
        assertFalse(svc.acquireRedisCooldownLock("healthy query"));
        verify(cooldown, times(2)).setNxEx(anyString(), anyString(), anyLong());
        assertEquals(Boolean.FALSE, TraceStore.get("naver.redis.cooldown.backoffActive"));
    }

    @Test
    @SuppressWarnings("unchecked")
    void sameRequestReceivesCacheProofWithoutAnHttpReceipt() {
        var service = new NaverSearchService(null, null, null, null, null, null, null,
                "", "", "", 100L, 60L, null, null,
                WebClient.builder().baseUrl("http://127.0.0.1:9").build(), null, mock(RedisCooldownService.class));
        var policy = NaverSearchService.SearchPolicy.defaultStrict();
        String query = "test public search";
        var cache = (com.github.benmanes.caffeine.cache.AsyncLoadingCache<String, java.util.List<String>>)
                org.springframework.test.util.ReflectionTestUtils.getField(service, "cache");
        String key = org.springframework.test.util.ReflectionTestUtils.invokeMethod(service, "cacheKeyFor", query, policy, 3);
        cache.put(key, java.util.concurrent.CompletableFuture.completedFuture(java.util.List.of("cached fixture")));
        TraceStore.put("retrievalExecutionId", "hash:000000000001");
        TraceStore.put("searchExecutionId", "hash:000000000002");

        reactor.core.publisher.Mono<?> attempt = org.springframework.test.util.ReflectionTestUtils.invokeMethod(
                service, "loadNaverAttempt", query, policy, 3, 2_000L, TraceStore.context());
        org.junit.jupiter.api.Assertions.assertNotNull(attempt.block(java.time.Duration.ofSeconds(3)));
        var value = TraceStore.get("web.naver.filter.runs");
        var rows = org.junit.jupiter.api.Assertions.assertInstanceOf(java.util.List.class, value);
        var row = org.junit.jupiter.api.Assertions.assertInstanceOf(java.util.Map.class, rows.get(0));
        assertEquals("CACHE_HIT", row.get("outcome"));
        assertEquals(true, row.get("cacheHit"));
        assertEquals(false, row.get("clientAttemptObserved"));
        assertEquals(false, row.get("providerReceiptObserved"));
        assertEquals("hash:000000000001", row.get("retrievalExecutionId"));
        assertEquals("hash:000000000002", row.get("searchExecutionId"));
    }
}
