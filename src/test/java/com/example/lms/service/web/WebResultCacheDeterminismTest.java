package com.example.lms.service.web;

import com.example.lms.infra.upstash.UpstashBackedWebCache;
import com.example.lms.infra.upstash.UpstashRedisClient;
import com.example.lms.search.TraceStore;
import com.github.benmanes.caffeine.cache.Cache;
import com.github.benmanes.caffeine.cache.Caffeine;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;
import reactor.core.publisher.Mono;

import java.time.Duration;
import java.time.Instant;
import java.util.Optional;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

class WebResultCacheDeterminismTest {

    @AfterEach
    void tearDown() {
        TraceStore.clear();
    }

    @Test
    void expiredScopedEntryIsEvictedFromLocalCacheAndFallsThroughToFreshRemote() {
        Cache<String, String> local = Caffeine.newBuilder().maximumSize(100).build();
        UpstashRedisClient redis = mock(UpstashRedisClient.class);
        UpstashBackedWebCache cache = new UpstashBackedWebCache(local, redis);
        ReflectionTestUtils.setField(cache, "remoteEnabled", true);
        ReflectionTestUtils.setField(cache, "timeoutMs", 250L);

        String owner = "a".repeat(64);
        WebResultCache.Scope scope = WebResultCache.Scope.publicWeb(owner, 42L);
        String identity = WebResultCache.canonicalRequestIdentity("  Spring   Boot\tgraceful shutdown  ", "AUTO", "ko");
        String key = scope.key(identity);

        long pastMillis = Instant.now().minusSeconds(30).toEpochMilli();
        String staleEnvelope = pastMillis + "\n{\"stale\":true}";
        local.put(key, staleEnvelope);

        long futureMillis = Instant.now().plusSeconds(120).toEpochMilli();
        String freshEnvelope = futureMillis + "\n{\"fresh\":true}";
        when(redis.get(key)).thenReturn(Mono.just(freshEnvelope));

        Optional<String> result = cache.getScoped(scope, identity, false).block(Duration.ofSeconds(2));
        assertThat(result).contains("{\"fresh\":true}");
        assertThat(local.getIfPresent(key)).isEqualTo(freshEnvelope);
        assertThat(TraceStore.get("web.cache.expiredEvictedCount")).isEqualTo(1L);
        assertThat(TraceStore.get("web.cache.tier")).isEqualTo("redis");
        assertThat(TraceStore.get("web.cache.result")).isEqualTo("hit");
        verify(redis).get(key);
    }

    @Test
    void expiredLocalEntryDoesNotReportFalseLocalHitWhenRemoteDisabled() {
        Cache<String, String> local = Caffeine.newBuilder().maximumSize(100).build();
        UpstashRedisClient redis = mock(UpstashRedisClient.class);
        UpstashBackedWebCache cache = new UpstashBackedWebCache(local, redis);
        ReflectionTestUtils.setField(cache, "remoteEnabled", false);

        String owner = "b".repeat(64);
        WebResultCache.Scope scope = new WebResultCache.Scope(owner, 7L, "graph-1", "rev-2");
        String identity = WebResultCache.canonicalRequestIdentity("LangChain4j 1.0.1", "WEB_SEARCH_RAG");
        String key = scope.key(identity);
        local.put(key, (Instant.now().minusSeconds(5).toEpochMilli()) + "\n{\"old\":1}");

        Optional<String> result = cache.getScoped(scope, identity, false).block(Duration.ofSeconds(2));
        assertThat(result).isEmpty();
        assertThat(local.getIfPresent(key)).isNull();
        assertThat(TraceStore.get("web.cache.expiredEvictedCount")).isEqualTo(1L);
        assertThat(TraceStore.get("web.cache.result")).isEqualTo("miss");
    }

    @Test
    void canonicalRequestIdentityNormalizesWhitespaceAndUnicodeWhileIsolatingQualifiers() {
        String idA = WebResultCache.canonicalRequestIdentity("  한글\u0020\u0020질의   e\u0301  ", "AUTO", "web");
        String idB = WebResultCache.canonicalRequestIdentity("한글 질의 \u00e9", "AUTO", "web");
        String idDiffMode = WebResultCache.canonicalRequestIdentity("한글 질의 \u00e9", "STRICT", "web");

        assertThat(idA).isEqualTo(idB);
        assertThat(idA).isNotEqualTo(idDiffMode);

        WebResultCache.Scope scopeA = WebResultCache.Scope.publicWeb("c".repeat(64), 10L);
        WebResultCache.Scope scopeB = WebResultCache.Scope.publicWeb("d".repeat(64), 10L);
        assertThat(scopeA.key(idA)).isEqualTo(scopeA.key(idB));
        assertThat(scopeA.key(idA)).isNotEqualTo(scopeB.key(idA));
    }

    @Test
    void scopedKeyPreservesValidV2BytesAndDistinguishesMalformedQualifiers() {
        String owner = "a".repeat(64);
        WebResultCache.Scope scope = WebResultCache.Scope.publicWeb(owner, 7L);
        String identity = WebResultCache.canonicalRequestIdentity("한글 😀", "mode");
        String material = owner + "\n7\n10:public-web\n11:unversioned\n" + identity.length() + ":" + identity;
        assertThat(scope.key(identity)).isEqualTo("web-result:v2:" + org.apache.commons.codec.digest.DigestUtils
                .sha256Hex(material.getBytes(java.nio.charset.StandardCharsets.UTF_16BE)));
        assertThat(scope.key(WebResultCache.canonicalRequestIdentity("q", "m\uDC00")))
                .isNotEqualTo(scope.key(WebResultCache.canonicalRequestIdentity("q", "m\uD800")))
                .isNotEqualTo(scope.key(WebResultCache.canonicalRequestIdentity("q", "m\uFFFD")));
    }

    @Test
    void canonicalRequestIdentityAndScopeKeyRejectDelimiterAndPartitionCollisions() {
        String embeddedSep = WebResultCache.canonicalRequestIdentity("alpha\u001fbeta", "gamma");
        String splitQualifiers = WebResultCache.canonicalRequestIdentity("alpha", "beta", "gamma");
        assertThat(embeddedSep).isNotEqualTo(splitQualifiers);

        String ownerA = "a".repeat(64);
        String ownerB = "b".repeat(64);
        WebResultCache.Scope base = new WebResultCache.Scope(ownerA, 7L, "graph-1", "rev-2");
        assertThat(base.key(embeddedSep)).isNotEqualTo(base.key(splitQualifiers));
        assertThat(base.key(splitQualifiers))
                .isNotEqualTo(new WebResultCache.Scope(ownerB, 7L, "graph-1", "rev-2").key(splitQualifiers))
                .isNotEqualTo(new WebResultCache.Scope(ownerA, 8L, "graph-1", "rev-2").key(splitQualifiers))
                .isNotEqualTo(new WebResultCache.Scope(ownerA, 7L, "graph-2", "rev-2").key(splitQualifiers))
                .isNotEqualTo(new WebResultCache.Scope(ownerA, 7L, "graph-1", "rev-3").key(splitQualifiers));
        assertThat(base.key(WebResultCache.canonicalRequestIdentity("key\uD800")))
                .isNotEqualTo(base.key(WebResultCache.canonicalRequestIdentity("key?")))
                .isNotEqualTo(base.key(WebResultCache.canonicalRequestIdentity("key\uFFFD")));
    }
}
