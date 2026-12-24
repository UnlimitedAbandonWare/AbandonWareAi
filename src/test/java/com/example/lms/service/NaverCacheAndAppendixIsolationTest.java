package com.example.lms.service;

import com.example.lms.dto.RagEvidenceMetadata;
import com.example.lms.search.TraceStore;
import com.example.lms.service.NaverSearchService.SearchPolicy;
import com.example.lms.service.rag.RagEvidenceAttributionService;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;
import com.example.lms.service.chat.ChatRunExecutionContext;
import com.example.lms.service.chat.ChatRunRegistry;

import java.util.List;
import java.util.Set;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.Mockito.CALLS_REAL_METHODS;
import static org.mockito.Mockito.mock;

class NaverCacheAndAppendixIsolationTest {

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @Test
    void actualLookupLoadsOncePerOwnerAndSessionAcrossSchedulerBoundary() {
        var loads = new java.util.concurrent.atomic.AtomicInteger();
        com.github.benmanes.caffeine.cache.AsyncLoadingCache<String, List<String>> cache =
                com.github.benmanes.caffeine.cache.Caffeine.newBuilder().recordStats()
                        .buildAsync((String key, java.util.concurrent.Executor executor) ->
                                java.util.concurrent.CompletableFuture.completedFuture(
                                        List.of("load-" + loads.incrementAndGet())));
        NaverSearchService service = mock(NaverSearchService.class, CALLS_REAL_METHODS);
        ReflectionTestUtils.setField(service, "cache", cache);
        ReflectionTestUtils.setField(service, "naverIoScheduler", reactor.core.scheduler.Schedulers.boundedElastic());
        var a = "a".repeat(64);
        assertEquals(List.of("load-1"), lookup(service, 41L, a));
        assertEquals(List.of("load-1"), lookup(service, 41L, a));
        assertEquals(List.of("load-2"), lookup(service, 42L, a));
        assertEquals(List.of("load-3"), lookup(service, 41L, "b".repeat(64)));
        assertEquals(List.of("load-1"), lookup(service, 41L, a));
        assertEquals(3, loads.get());
        assertEquals(3, cache.synchronous().stats().missCount());
        assertEquals(2, cache.synchronous().stats().hitCount());
    }

    private List<String> lookup(NaverSearchService service, long id, String owner) {
        var registry = new ChatRunRegistry();
        var run = registry.beginOrJoin(id).context();
        run.requireChatOAuth(owner, "chatgpt-oauth:gpt-6.2-sol");
        try (var ignored = ChatRunExecutionContext.bind(run)) {
            reactor.core.publisher.Mono<?> attempt = ReflectionTestUtils.invokeMethod(service,
                    "loadNaverAttempt", "same query", NaverSearchService.SearchPolicy.defaultStrict(),
                    5, 2000L, TraceStore.context());
            return ReflectionTestUtils.invokeMethod(attempt.block(java.time.Duration.ofSeconds(3)), "snippets");
        } finally {
            ReflectionTestUtils.invokeMethod(registry, "shutdown");
        }
    }

    @Test
    void identicalSearchIsOnlyReusedWithinTheSameOwnerAndSession() {
        NaverSearchService naver = mock(NaverSearchService.class);
        String a = "a".repeat(64);
        String first = scopedKey(naver, 41L, a);
        assertEquals(first, scopedKey(naver, 41L, a));
        assertNotEquals(first, scopedKey(naver, 42L, a));
        assertNotEquals(first, scopedKey(naver, 41L, "b".repeat(64)));
        assertFalse(first.contains(a));
        assertEquals("same query", ReflectionTestUtils.invokeMethod(naver, "queryFromCacheKey", first));
        assertNotEquals(first, ReflectionTestUtils.invokeMethod(naver, "cacheKeyFor", "same query"));
    }

    @Test
    void acceptedTasksWithoutRunContextNeverShareTheUnboundCache() {
        NaverSearchService naver = mock(NaverSearchService.class);
        String unbound = ReflectionTestUtils.invokeMethod(naver, "cacheKeyFor", "same query");
        String first;
        try (var ignored = ChatRunExecutionContext.bindAcceptedTask()) {
            first = ReflectionTestUtils.invokeMethod(naver, "cacheKeyFor", "same query");
            assertNotEquals(unbound, first);
            assertEquals(first, ReflectionTestUtils.invokeMethod(naver, "cacheKeyFor", "same query"));
        }
        try (var ignored = ChatRunExecutionContext.bindAcceptedTask()) {
            assertNotEquals(first, ReflectionTestUtils.invokeMethod(naver, "cacheKeyFor", "same query"));
        }
        assertEquals(unbound, ReflectionTestUtils.invokeMethod(naver, "cacheKeyFor", "same query"));
    }

    @Test
    void snippetReinforcementDeduplicationHasSessionScope() {
        String a = ReflectionTestUtils.invokeMethod(NaverSearchService.class, "snippetCacheKey", 41L, "snippet");
        assertEquals(a, ReflectionTestUtils.invokeMethod(NaverSearchService.class, "snippetCacheKey", 41L, "snippet"));
        assertNotEquals(a, ReflectionTestUtils.invokeMethod(NaverSearchService.class, "snippetCacheKey", 42L, "snippet"));
    }

    private String scopedKey(NaverSearchService naver, Long id, String owner) {
        var runs = new ChatRunRegistry();
        var run = runs.beginOrJoin(id).context();
        run.requireChatOAuth(owner, "chatgpt-oauth:gpt-6.2-sol");
        try (var ignored = ChatRunExecutionContext.bind(run)) {
            return ReflectionTestUtils.invokeMethod(naver, "cacheKeyFor", "same query");
        } finally {
            ReflectionTestUtils.invokeMethod(runs, "shutdown");
        }
    }

    @Test
    void naverCacheKeyPreservesSyntaxAndPreventsCrossLanguageOrPipeCollisions() {
        NaverSearchService naver = mock(NaverSearchService.class);
        ReflectionTestUtils.setField(naver, "domainPolicy", "boost");
        ReflectionTestUtils.setField(naver, "allowlist", "");
        ReflectionTestUtils.setField(naver, "blockedDomainsCsv", "");
        ReflectionTestUtils.setField(naver, "keywordMinHits", 1);

        String cppKey = ReflectionTestUtils.invokeMethod(naver, "cacheKeyFor", "C++ compiler");
        String csharpKey = ReflectionTestUtils.invokeMethod(naver, "cacheKeyFor", "C# compiler");
        String cKey = ReflectionTestUtils.invokeMethod(naver, "cacheKeyFor", "C compiler");
        String semverKey = ReflectionTestUtils.invokeMethod(naver, "cacheKeyFor", "release 1.0.1");
        String spacedKey = ReflectionTestUtils.invokeMethod(naver, "cacheKeyFor", "release 1 0 1");

        assertEquals(3, Set.of(cppKey, csharpKey, cKey).size());
        assertNotEquals(semverKey, spacedKey);
        assertEquals(cppKey, ReflectionTestUtils.invokeMethod(naver, "cacheKeyFor", "  c++   compiler "));

        assertEquals("c++ compiler", ReflectionTestUtils.invokeMethod(naver, "queryFromCacheKey", cppKey));
        assertEquals("c# compiler", ReflectionTestUtils.invokeMethod(naver, "queryFromCacheKey", csharpKey));

        ReflectionTestUtils.setField(naver, "display", 30);
        ReflectionTestUtils.setField(naver, "enableDomainFilter", true);
        ReflectionTestUtils.setField(naver, "enableKeywordFilter", false);

        String pipeQuery = "site:docs.spring.io c++ || c#";
        SearchPolicy policy = ReflectionTestUtils.invokeMethod(naver, "defaultPolicy");
        String pipeKey = ReflectionTestUtils.invokeMethod(naver, "cacheKeyFor", pipeQuery, policy, 12);
        assertEquals(pipeQuery, ReflectionTestUtils.invokeMethod(naver, "queryFromCacheKey", pipeKey));
        assertEquals(12, (int) ReflectionTestUtils.invokeMethod(naver, "outboundDisplayFromCacheKey", pipeKey));
        SearchPolicy recovered = ReflectionTestUtils.invokeMethod(naver, "policyFromCacheKey", pipeKey);
        assertEquals("boost", recovered.domainPolicy());
        assertTrue(recovered.domainFilterEnabled());
        assertFalse(recovered.keywordFilterEnabled());
        assertEquals(1, recovered.keywordMinHits());
    }

    @Test
    void appendixIgnoresCodeSpanAndEscapedMarkersWhileAttributingProseMarkers() {
        RagEvidenceAttributionService attribution = mock(RagEvidenceAttributionService.class, CALLS_REAL_METHODS);
        RagEvidenceMetadata v1 = new RagEvidenceMetadata(
                "V1", "VECTOR", "Vector Internal Doc",
                "https://docs.example.org/vector-v1", null, null, null, null, null, null);
        RagEvidenceMetadata v2 = new RagEvidenceMetadata(
                "V2", "VECTOR", "Verified Prose Vector Doc",
                "https://docs.example.org/vector-v2", null, null, null, null, null, null);

        String codeOnly = """
                다음은 코드 예시입니다:
                ```python
                row = items[V1]
                ```
                인라인 `[V1]`, 다중 백틱 ``literal ` [V1]`` 및 이스케이프 \\[V2] 표기는 실제 인용이 아닙니다.""";
        String unchanged = attribution.appendFinalEvidenceAppendix(codeOnly, List.of(v1, v2));
        assertEquals(codeOnly, unchanged);
        assertEquals(0, TraceStore.get("rag.evidence.appendix.count"));
        assertEquals("skipped_no_body_markers", TraceStore.get("rag.evidence.appendix.mode"));

        TraceStore.clear();
        String mixed = codeOnly + "\n\n실제 본문 주장은 검증된 내부 문서를 따릅니다 [V2].";
        String withAppendix = attribution.appendFinalEvidenceAppendix(mixed, List.of(v1, v2));
        assertTrue(withAppendix.contains("vector-v2"));
        assertFalse(withAppendix.contains("vector-v1"));

        TraceStore.clear();
        String unclosedBacktick = "깨진 `백틱 한 줄\n\n그래도 다음 문단의 실제 인용 [V2]는 유지되어야 합니다.";
        String preserved = attribution.appendFinalEvidenceAppendix(unclosedBacktick, List.of(v1, v2));
        assertTrue(preserved.contains("vector-v2"));
        assertFalse(preserved.contains("vector-v1"));

        TraceStore.clear();
        String fence = "```python\nexample = [V1]\n";
        String prose = "\n\n실제 인용 [V2]와 짝수 역슬래시 \\\\[V1]은 유지됩니다.";
        String unclosedFence = fence + prose;
        String unclosedFenceResult = attribution.appendFinalEvidenceAppendix(unclosedFence, List.of(v1, v2));
        assertEquals(unclosedFence, unclosedFenceResult);
        assertEquals(0, TraceStore.get("rag.evidence.appendix.count"));
        assertEquals("skipped_no_body_markers", TraceStore.get("rag.evidence.appendix.mode"));

        TraceStore.clear();
        String closedFence = fence + "```" + prose;
        String closedFenceResult = attribution.appendFinalEvidenceAppendix(closedFence, List.of(v1, v2));
        assertTrue(closedFenceResult.contains("vector-v1"));
        assertTrue(closedFenceResult.contains("vector-v2"));
        assertEquals(2, TraceStore.get("rag.evidence.appendix.count"));
    }
}
