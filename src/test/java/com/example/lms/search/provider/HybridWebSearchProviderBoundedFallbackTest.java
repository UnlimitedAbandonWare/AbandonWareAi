package com.example.lms.search.provider;

import com.example.lms.api.ChatApiController;
import com.example.lms.api.PublicRequestBudgetGuard;
import com.example.lms.domain.ChatSession;
import com.example.lms.dto.ChatRequestDto;
import com.example.lms.gptsearch.dto.SearchMode;
import com.example.lms.learning.gemini.GeminiGateway;
import com.example.lms.search.TraceStore;
import com.example.lms.service.ChatHistoryService;
import com.example.lms.service.ChatResult;
import com.example.lms.service.ChatService;
import com.example.lms.service.NaverSearchService;
import com.example.lms.service.SettingsService;
import com.example.lms.service.chat.ChatRunRegistry;
import com.example.lms.service.chat.ChatStreamEmitter;
import com.example.lms.service.guard.GuardContext;
import com.example.lms.service.guard.GuardContextHolder;
import com.example.lms.service.web.BraveSearchService;
import com.example.lms.web.ClientOwnerKeyResolver;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.mockito.InOrder;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.test.util.ReflectionTestUtils;
import reactor.core.publisher.Mono;

import java.time.Duration;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.Set;
import java.util.concurrent.atomic.AtomicReference;
import java.util.function.Function;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNotEquals;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyInt;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.inOrder;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

class HybridWebSearchProviderBoundedFallbackTest {

    @Test
    void publicLightKeepsHiringResultsWhenColloquialTermsDifferFromPostingLanguage() {
        TraceStore.putInternal("web.publicLight", true);
        String query = "site:jobs.example.org 현재 RAG쪽 일자리 많냐?";
        var brave = usableBrave();
        String posting = "RAG개발 백엔드 엔지니어 채용\nURL: https://jobs.example.org/posting/123";
        String tutorial = "RAG 파이프라인 개념과 예제\nURL: https://jobs.example.org/blog/123";
        String unrelated = "회계 담당자 채용\nURL: https://jobs.example.org/posting/456";
        String substringOnly = "Storage 엔지니어 채용\nURL: https://jobs.example.org/posting/678";
        String differentSource = "RAG 백엔드 엔지니어 모집\nURL: https://other.example.org/posting/123";
        assertFalse(HybridWebSearchProvider.hasSufficientPublicCoverage(query, List.of(substringOnly), 1));
        org.mockito.Mockito.doReturn(com.example.lms.service.web.BraveSearchResult.ok(
                List.of(tutorial, unrelated, substringOnly, differentSource, posting), 0)).when(brave).searchWithMeta(query, 3);

        assertEquals(List.of(posting), publicLightResult(boundedProvider(null, brave, null), query));
    }

    @Test
    void siteFilterHostNamesDoNotSatisfyPublicEvidenceFloor() {
        TraceStore.putInternal("web.publicLight", true);
        var brave = usableBrave();
        var naver = usableNaver();
        String query = "site:atlas.example.org 아틀라스 카르몬";
        String boilerplate = "Atlas Example official homepage\nURL: https://atlas.example.org/";
        String about = "Atlas Example organization homepage\nURL: https://atlas.example.org/about";
        String subject = "아틀라스 카르몬 공식 안내\nURL: https://atlas.example.org/entity";
        assertFalse(HybridWebSearchProvider.hasSufficientPublicCoverage(query, List.of(boilerplate, about), 3));
        when(brave.search(query, 3)).thenReturn(List.of(boilerplate, about));
        var trace = new NaverSearchService.SearchTrace();
        trace.outcomeClass = "NONE";
        when(naver.searchWithTraceSync(eq(query), eq(3), any(Duration.class)))
                .thenReturn(new NaverSearchService.SearchResult(List.of(subject), trace));

        var result = publicLightResult(boundedProvider(naver, brave, null), query);

        assertEquals(List.of(subject), result);
        verify(brave).searchWithMeta(query, 3);
        verify(naver).searchWithTraceSync(eq(query), eq(3), any(Duration.class));
    }

    @Test
    void publicCoverageRequiresBothTheSubjectAndTheRequestedHost() {
        String query = "SITE:atlas.example.org 아틀라스 카르몬";
        String scoped = "아틀라스 카르몬 공식 안내\nURL: https://docs.atlas.example.org/entity";
        String unrelatedHost = "아틀라스 카르몬 공식 안내\nURL: https://unrelated.example.net/entity";
        String deceptiveHost = "아틀라스 카르몬 공식 안내\nURL: https://notatlas.example.org/entity";
        assertTrue(HybridWebSearchProvider.hasSufficientPublicCoverage(query, List.of(scoped), 1));
        assertFalse(HybridWebSearchProvider.hasSufficientPublicCoverage(query, List.of(unrelatedHost), 1));
        assertFalse(HybridWebSearchProvider.hasSufficientPublicCoverage(query, List.of(deceptiveHost), 1));
    }

    @Test
    void publicLightRetainsSeparatePriceSourcesForBothComparisonOperands() {
        TraceStore.putInternal("web.publicLight", true);
        String query = "폴드6과 폴드7의 가격 차이를 말해봐";
        String fold6 = "갤럭시 Z 폴드6 국내 256GB 출고가 2,229,700원\nURL: https://news.samsung.com/kr/fold6";
        String fold7 = "갤럭시 Z 폴드 7 국내 256GB 출고가 2,379,300원\nURL: https://news.samsung.com/kr/fold7";
        String unrelated = "갤럭시 Z 플립7 국내 256GB 출고가 1,485,000원\nURL: https://news.samsung.com/kr/flip7";
        String otherGeneration = "갤럭시 Z 폴드70 국내 256GB 출고가 2,379,300원\nURL: https://example.org/fold70";
        var naver = usableNaver();
        var brave = usableBrave();
        when(brave.search(query, 3)).thenReturn(List.of(fold6, unrelated));
        var trace = new NaverSearchService.SearchTrace();
        trace.outcomeClass = "NONE";
        when(naver.searchWithTraceSync(eq(query), eq(3), any(Duration.class)))
                .thenReturn(new NaverSearchService.SearchResult(List.of(fold7, otherGeneration), trace));

        var result = publicLightResult(boundedProvider(naver, brave, null), query);

        assertEquals(Set.of(fold6, fold7), Set.copyOf(result));
        assertTrue(HybridWebSearchProvider.hasSufficientPublicCoverage(query, result, 3));
        assertFalse(HybridWebSearchProvider.hasSufficientPublicCoverage(query,
                List.of(fold6, fold6.replace("/fold6", "/fold6-copy")), 3));
    }

    @Test
    void publicLightRetainsFourDistinctLocatorsAcrossProvidersWhenFourAreRequired() {
        TraceStore.putInternal("web.publicLight", true);
        var guard = GuardContext.defaultContext();
        guard.setMinCitations(4);
        GuardContextHolder.set(guard);
        var brave = usableBrave();
        var naver = usableNaver();
        String query = "Atlas Telescope";
        String first = "Atlas Telescope overview\nURL: https://example.org/overview";
        String second = "Atlas Telescope specifications\nURL: https://example.org/spec";
        String third = "Atlas Telescope observations\nURL: https://example.net/observations";
        String fourth = "Atlas Telescope operations\nURL: https://example.com/operations";
        var initial = List.of("Atlas Telescope summary without a locator", first, second, third);
        when(brave.search(eq(query), anyInt())).thenAnswer(call -> initial.stream()
                .limit(call.<Integer>getArgument(1)).toList());
        var trace = new NaverSearchService.SearchTrace();
        trace.outcomeClass = "NONE";
        when(naver.searchWithTraceSync(eq(query), anyInt(), org.mockito.ArgumentMatchers.any(java.time.Duration.class)))
                .thenAnswer(call -> {
                    java.time.Duration remaining = call.getArgument(2);
                    assertTrue(remaining.toMillis() > 0 && remaining.toMillis() <= 1_500);
                    return new NaverSearchService.SearchResult(List.of(first, fourth), trace);
                });

        var results = publicLightResult(boundedProvider(naver, brave, null), query, 4);

        assertEquals(4, results.size());
        assertEquals(Set.of(first, second, third, fourth), Set.copyOf(results));
        verify(brave).searchWithMeta(query, 4);
        verify(naver).searchWithTraceSync(eq(query), eq(4), org.mockito.ArgumentMatchers.any(java.time.Duration.class));
    }

    @Test
    void publicLightTriesAlternateWhenInitialUrlsCannotBeCited() {
        TraceStore.putInternal("web.publicLight", true);
        TraceStore.put("rag.dynamic.route", "LITE_RAG");
        var guard = GuardContext.defaultContext();
        guard.setMinCitations(4);
        GuardContextHolder.set(guard);
        var brave = usableBrave();
        var naver = usableNaver();
        String query = "Atlas Telescope";
        var clean = List.of(
                "Atlas Telescope overview\nURL: https://example.org/overview",
                "Atlas Telescope specifications\nURL: https://example.org/spec",
                "Atlas Telescope observations\nURL: https://example.net/observations",
                "Atlas Telescope operations\nURL: https://example.com/operations");
        var opaque = clean.stream().map(result -> result + "?opaque=synthetic").toList();
        when(brave.search(query, 4)).thenReturn(opaque);
        var trace = new NaverSearchService.SearchTrace();
        trace.outcomeClass = "NONE";
        when(naver.searchWithTraceSync(eq(query), eq(4), any(Duration.class))).thenAnswer(call -> {
            Duration remaining = call.getArgument(2);
            assertTrue(remaining.toMillis() > 0 && remaining.toMillis() <= 1_500);
            return new NaverSearchService.SearchResult(clean, trace);
        });

        var results = publicLightResult(boundedProvider(naver, brave, null), query, 4);

        verify(naver).searchWithTraceSync(eq(query), eq(4), any(Duration.class));
        assertEquals(4, results.size());
        assertEquals(Set.copyOf(clean), Set.copyOf(results));
    }

    @Test
    void publicFreshSearchUsesAdmittedFloorAfterPrefetchInvalidation() {
        var history = mock(ChatHistoryService.class);
        var chat = mock(ChatService.class);
        var settings = mock(SettingsService.class);
        var search = mock(WebSearchProvider.class);
        var owners = mock(ClientOwnerKeyResolver.class);
        var registry = new ChatRunRegistry();
        ReflectionTestUtils.setField(registry, "replayCapacity", 32);
        ReflectionTestUtils.setField(registry, "ttlSeconds", 60);
        var controller = new ChatApiController(history, chat, null, settings, null, search,
                null, null, null, null, null, null, null, null, null, new ChatStreamEmitter(),
                new ObjectMapper(), null, registry, owners);
        ReflectionTestUtils.setField(controller, "publicRequestBudgetGuard", mock(PublicRequestBudgetGuard.class));
        when(settings.getAllSettings()).thenReturn(Map.of());
        when(settings.getChatAdminOverrides()).thenReturn(Map.of());
        String owner = "00000000-0000-0000-0000-000000000001";
        String query = "Atlas Telescope Specifications";
        when(owners.ownerKey()).thenReturn(owner);
        var session = new ChatSession(query, owner, "ANON");
        session.setId(42L);
        when(history.startNewSession(any(), any(), any(), any(), any())).thenReturn(Optional.of(session));
        var snippets = List.of(
                "Atlas Telescope Specifications\nURL: https://example.org/overview",
                "Atlas Telescope Specifications\nURL: https://example.org/optics",
                "Atlas Telescope Specifications\nURL: https://example.org/mount",
                "Atlas Telescope Specifications\nURL: https://example.org/camera");
        var trace = new NaverSearchService.SearchTrace();
        trace.outcomeClass = "NONE";
        when(search.searchWithTrace(eq(query), anyInt())).thenAnswer(call -> new NaverSearchService.SearchResult(
                snippets.subList(0, call.<Integer>getArgument(1)), trace));
        var fresh = new AtomicReference<List<String>>();
        when(chat.continueChat(any(ChatRequestDto.class), any())).thenAnswer(call -> {
            GuardContextHolder.getOrDefault().setMinCitations(4);
            Function<String, List<String>> supplier = call.getArgument(1);
            fresh.set(supplier.apply(query));
            return ChatResult.of("fixture answer", "fixture-model", false);
        });
        var request = new MockHttpServletRequest("POST", "/api/chat/stream");
        request.addHeader("X-Awx-Chat-Surface", "chat");
        var dto = ChatRequestDto.builder().message(query).useRag(true).searchMode(SearchMode.FORCE_LIGHT)
                .webTopK(3).build();

        try {
            controller.chatStream(dto, false, false, null, request).collectList().block(Duration.ofSeconds(10));
            InOrder calls = inOrder(search);
            calls.verify(search).searchWithTrace(query, 3);
            calls.verify(search).searchWithTrace(query, 4);
            assertEquals(snippets, fresh.get());
        } finally {
            ReflectionTestUtils.invokeMethod(registry, "shutdown");
        }
    }

    @Test
    void publicLightRunsAvailableProvidersOnceAndFusesRelevantLocators() {
        TraceStore.putInternal("web.publicAdaptive", true);
        TraceStore.putInternal("web.publicLight", true);
        TraceStore.put("chat.search.autoDecision.depth", "DEEP");
        var naver = usableNaver();
        var brave = usableBrave();
        var naverTrace = new NaverSearchService.SearchTrace();
        naverTrace.outcomeClass = "NONE";
        String query = "서울 지하철 노선";
        String corroborated = "서울 지하철 노선 안내\nURL: https://example.org/routes";
        String other = "서울 지하철 운행 안내\nURL: https://example.org/tickets";
        when(naver.searchWithTraceSync(anyString(), eq(3), org.mockito.ArgumentMatchers.any(java.time.Duration.class)))
                .thenReturn(new NaverSearchService.SearchResult(List.of(other, corroborated), naverTrace));
        org.mockito.Mockito.doReturn(
                new com.example.lms.service.web.BraveSearchResult(
                        List.of("unrelated offer", corroborated + "#updated"),
                        com.example.lms.service.web.BraveSearchResult.Status.OK, 200, 0, "synthetic", 2))
                .when(brave).searchWithMeta(anyString(), eq(3));
        var provider = boundedProvider(naver, brave, null);
        var searchExecutor = java.util.concurrent.Executors.newFixedThreadPool(3);
        try {
            ReflectionTestUtils.setField(provider, "searchIoExecutor", searchExecutor);
            assertEquals(List.of(corroborated, other), provider.search(query, 3));
        } finally {
            searchExecutor.shutdownNow();
        }
        verify(naver).searchWithTraceSync(eq(query), eq(3), org.mockito.ArgumentMatchers.any(java.time.Duration.class));
        verify(brave).searchWithMeta(query, 3);
        assertEquals(4, TraceStore.get("chat.search.light.candidates"));
        assertEquals(2, TraceStore.get("chat.search.light.results"));
    }

    @Test
    void publicLightMatchesKoreanTopicInflectionsAndIgnoresRequestWording() {
        TraceStore.putInternal("web.publicLight", true);
        var naver = usableNaver();
        var brave = usableBrave();
        var naverTrace = new NaverSearchService.SearchTrace();
        naverTrace.outcomeClass = "NONE";
        String query = "기상청에서 기후 평년값에 사용하는 기준 기간과 출처를 확인해 주세요.";
        String relevant = "Title: 기후평년값\n1991~2020년 관측값을 평균합니다.\nURL: https://example.org/normals";
        String irrelevant = "Title: 공사 일정\n자료 출처를 확인해 주세요.\nURL: https://example.org/unrelated";
        when(naver.searchWithTraceSync(eq(query), eq(3), org.mockito.ArgumentMatchers.any(java.time.Duration.class)))
                .thenReturn(new NaverSearchService.SearchResult(List.of(irrelevant, relevant), naverTrace));
        assertEquals(List.of(relevant), publicLightResult(boundedProvider(naver, brave, null), query));
    }

    @Test
    void publicSearchReservesTimeForExaWhenTheSecondProviderStallsAfterRateLimit() {
        TraceStore.putInternal("web.publicLight", true);
        var naver = usableNaver();
        var brave = usableBrave();
        var exa = mock(ExaWebSearchService.class);
        var exaStarted = new java.util.concurrent.CountDownLatch(1);
        String query = "Java records syntax";
        when(exa.canStartLiteSearch(query)).thenReturn(true);
        when(exa.liteWaitMs()).thenReturn(500L);
        org.mockito.Mockito.doReturn(new com.example.lms.service.web.BraveSearchResult(
                List.of(), com.example.lms.service.web.BraveSearchResult.Status.HTTP_429, 429, 0, "synthetic", 0))
                .when(brave).searchWithMeta(query, 3);
        when(naver.searchWithTraceSync(eq(query), eq(3), org.mockito.ArgumentMatchers.any(java.time.Duration.class)))
                .thenAnswer(call -> {
                    exaStarted.await(3, java.util.concurrent.TimeUnit.SECONDS);
                    return null;
                });
        String link = "Java records syntax\nURL: https://openjdk.org/jeps/395";
        when(exa.search(eq(query), eq(3), eq(false), org.mockito.ArgumentMatchers.longThat(ms -> ms >= 400L)))
                .thenAnswer(call -> {
                    exaStarted.countDown();
                    return new ExaWebSearchService.SearchResult(List.of(link), "OK", 200, 1, true, false);
                });
        var provider = boundedProvider(naver, brave, null);
        ReflectionTestUtils.setField(provider, "exaWebSearchService", exa);
        assertEquals(List.of(link), publicLightResult(provider, query));
        verify(brave, times(1)).searchWithMeta(query, 3);
        verify(naver, times(1)).searchWithTraceSync(eq(query), eq(3),
                org.mockito.ArgumentMatchers.any(java.time.Duration.class));
        verify(exa, times(1)).search(eq(query), eq(3), eq(false), org.mockito.ArgumentMatchers.anyLong());
    }

    @Test
    void publicLightRetainsLatePreferredEvidenceWhenExaCannotStart() {
        TraceStore.putInternal("web.publicLight", true);
        var naver = usableNaver();
        var brave = usableBrave();
        String query = "Java records syntax";
        String link = "Java records syntax\nURL: https://openjdk.org/jeps/395";
        org.mockito.Mockito.doAnswer(call -> {
            new java.util.concurrent.CountDownLatch(1).await(950, java.util.concurrent.TimeUnit.MILLISECONDS);
            return com.example.lms.service.web.BraveSearchResult.ok(List.of(link), 0);
        }).when(brave).searchWithMeta(query, 3);
        assertEquals(List.of(link), publicLightResult(boundedProvider(naver, brave, null), query));
        verify(naver, never()).searchWithTraceSync(eq(query), eq(3),
                org.mockito.ArgumentMatchers.any(java.time.Duration.class));
    }

    @Test
    void exaLimitDoesNotStopAllowedBraveEvidence() {
        for (var exaResult : List.of(
                new ExaWebSearchService.SearchResult(List.of(), "LOCAL_CREDIT_EXHAUSTED", 0, 0, false, false),
                new ExaWebSearchService.SearchResult(List.of(), "TRUE_ZERO", 200, 0, true, false))) {
            TraceStore.clear();
            TraceStore.putInternal("web.publicLight", true);
            TraceStore.put("chat.search.autoDecision.depth", "DEEP");
            var brave = usableBrave();
            var exa = mock(ExaWebSearchService.class);
            String query = "Java records syntax";
            String link = "Java records syntax\nURL: https://openjdk.org/jeps/395";
            when(exa.canStartLiteSearch(query)).thenReturn(true);
            when(exa.liteWaitMs()).thenReturn(500L);
            org.mockito.Mockito.doReturn(com.example.lms.service.web.BraveSearchResult.ok(List.of(link), 0))
                    .when(brave).searchWithMeta(query, 3);
            when(exa.search(eq(query), eq(3), eq(false), org.mockito.ArgumentMatchers.anyLong()))
                    .thenReturn(exaResult);
            var provider = boundedProvider(null, brave, null);
            ReflectionTestUtils.setField(provider, "exaWebSearchService", exa);
            assertEquals(List.of(link), publicLightResult(provider, query));
            verify(brave, times(1)).searchWithMeta(query, 3);
            verify(exa, times(1)).search(eq(query), eq(3), eq(false), org.mockito.ArgumentMatchers.anyLong());
        }
    }

    @Test
    void publicSearchFusesByDeclaredSourceInsteadOfRepeatedInlineLink() {
        TraceStore.putInternal("web.publicLight", true);
        String query = "Java records syntax";
        var brave = usableBrave();
        String first = "Java records syntax reference https://example.org/context\nURL: https://openjdk.org/jeps/395";
        String second = "Java records syntax guide https://example.org/context\nURL: https://dev.java/learn/records/";
        String repeated = first.replace("example.org/context", "example.org/other") + "?utm_source=synthetic";
        org.mockito.Mockito.doReturn(com.example.lms.service.web.BraveSearchResult.ok(
                List.of(first, second, repeated), 0)).when(brave).searchWithMeta(query, 3);
        assertEquals(List.of(first, second), publicLightResult(boundedProvider(null, brave, null), query));
    }


    @Test
    void publicLightStopsAfterRelevantLinkedEvidenceFromThePreferredProvider() {
        TraceStore.putInternal("web.publicLight", true);
        var naver = usableNaver();
        var brave = usableBrave();
        String query = "서울 지하철 노선";
        String link = "- <a href=\"https://example.org/routes\" target=\"_blank\" rel=\"noopener\">"
                + "서울 지하철 노선 안내</a>: 운행과 환승 안내";
        var trace = new NaverSearchService.SearchTrace();
        trace.outcomeClass = "NONE";
        when(naver.searchWithTraceSync(eq(query), eq(3), org.mockito.ArgumentMatchers.any(java.time.Duration.class)))
                .thenReturn(new NaverSearchService.SearchResult(List.of(link), trace));
        assertEquals(List.of(link), publicLightResult(boundedProvider(naver, brave, null), query));
        verify(brave, never()).searchWithMeta(anyString(), eq(3));
    }

    @Test
    void publicLightContinuesWhenAnExplicitlyRequestedOfficialDocumentIsMissing() {
        TraceStore.putInternal("web.publicLight", true);
        var naver = usableNaver();
        var brave = usableBrave();
        String query = "방금 답변에 이어서, 이번에는 웹 검색을 반드시 실행해 OpenJDK JEP 444를 확인해 주세요. "
                + "Java 20의 JEP 436에서 Preview였던 가상 스레드가 Java 21에서 Final이 된 사실과, "
                + "두 JEP의 번호가 재사용된 이전 자료에서 나온 것인지 확인할 수 있게 공식 근거를 붙여 주세요.";
        String first = "OpenJDK JEP 444 Virtual Threads Final\nURL: https://openjdk.org/jeps/444";
        String second = "OpenJDK JEP 436 Virtual Threads Second Preview\nURL: https://openjdk.org/jeps/436";
        String wrong = "OpenJDK JEP 425 Virtual Threads Preview\nURL: https://openjdk.org/jeps/425";
        String bodyLink = "OpenJDK JEP 436 Virtual Threads summary at https://openjdk.org/jeps/436";
        when(brave.search(eq(query), eq(3))).thenReturn(List.of(first, wrong, bodyLink));
        var trace = new NaverSearchService.SearchTrace();
        trace.outcomeClass = "NONE";
        when(naver.searchWithTraceSync(eq(query), eq(3), org.mockito.ArgumentMatchers.any(java.time.Duration.class)))
                .thenReturn(new NaverSearchService.SearchResult(List.of(second), trace));

        var results = publicLightResult(boundedProvider(naver, brave, null), query);
        assertEquals(List.of(first, second), results.stream().limit(2).toList());
        assertFalse(results.contains(bodyLink));
        verify(naver).searchWithTraceSync(eq(query), eq(3), org.mockito.ArgumentMatchers.any(java.time.Duration.class));
    }

    @Test
    void publicLightStopsWhenTheFirstProviderHasBothRequestedOfficialDocuments() {
        TraceStore.putInternal("web.publicLight", true);
        var naver = usableNaver();
        var brave = usableBrave();
        String query = "Compare OpenJDK JEP 444 and JEP 436 virtual threads. Cite the official documents.";
        String first = "OpenJDK JEP 444 Virtual Threads Final\nURL: https://openjdk.org/jeps/444";
        String second = "OpenJDK JEP 436 Virtual Threads Second Preview\nURL: https://openjdk.org/jeps/436";
        String context = "OpenJDK JEP 444 and JEP 436 Virtual Threads comparison\nURL: https://example.org/threads";
        when(brave.search(eq(query), eq(3))).thenReturn(List.of(context, first, second));

        assertEquals(List.of(first, second, context), publicLightResult(boundedProvider(naver, brave, null), query));
        verify(naver, never()).searchWithTraceSync(anyString(), eq(3), org.mockito.ArgumentMatchers.any(java.time.Duration.class));
    }

    @Test
    void explicitPublisherDocumentUsesOneAvailableAlternateAndRetainsOneExactPrimary() {
        TraceStore.putInternal("web.publicAdaptive", true);
        TraceStore.putInternal("web.publicLight", true);
        String query = "What does OpenJDK JEP 395 say about Java records? Cite the official document.";
        var guard = GuardContext.defaultContext();
        guard.setUserQuery(query);
        guard.setOfficialOnly(true);
        GuardContextHolder.set(guard);
        var brave = usableBrave();
        var naver = usableNaver();
        String community = "OpenJDK JEP 395 Java records community notes\nURL: https://example.org/records";
        String primary = "OpenJDK JEP 395 Java records\nURL: https://openjdk.org/jeps/395";
        String lookalike = "OpenJDK JEP 395 Java records\nURL: https://openjdk.org.example.org/jeps/395";
        when(brave.search(eq(query), eq(3))).thenReturn(List.of(community));
        var trace = new NaverSearchService.SearchTrace();
        trace.outcomeClass = "NONE";
        when(naver.searchWithTraceSync(eq(query), eq(3), org.mockito.ArgumentMatchers.any(java.time.Duration.class)))
                .thenAnswer(call -> {
                    java.time.Duration actual = call.getArgument(2);
                    assertTrue(actual.toMillis() > 0 && actual.toMillis() <= 1_500);
                    return new NaverSearchService.SearchResult(List.of(lookalike, primary, primary + "#details"), trace);
                });

        var result = publicLightResult(boundedProvider(naver, brave, null), query);

        assertEquals(primary, result.get(0));
        assertTrue(result.contains(community));
        assertFalse(result.contains(primary + "#details"));
        assertEquals(1, TraceStore.get("chat.search.light.primaryDiscovered"));
        assertEquals(1, TraceStore.get("chat.search.light.primarySelected"));
        assertEquals(2, TraceStore.get("chat.search.light.providerSlots"));
        verify(brave, times(1)).searchWithMeta(query, 3);
        verify(naver, times(1)).searchWithTraceSync(eq(query), eq(3),
                org.mockito.ArgumentMatchers.any(java.time.Duration.class));
    }

    @Test
    void publicLightCompletesAnExactOfficialLocatorThroughExaOnlyWhenMissing() {
        String query = "What does OpenJDK JEP 395 say about Java records? Cite the official document.";
        String primary = "OpenJDK JEP 395 Java records\nURL: https://openjdk.org/jeps/395";
        String community = "OpenJDK JEP 395 Java records community notes\nURL: https://example.org/records";
        String alternate = "OpenJDK JEP 395 Java records tutorial\nURL: https://example.net/records";
        for (boolean alreadyCovered : List.of(true, false)) {
            TraceStore.clear();
            TraceStore.putInternal("web.publicAdaptive", true);
            TraceStore.putInternal("web.publicLight", true);
            var guard = GuardContext.defaultContext();
            guard.setUserQuery(query);
            guard.setOfficialOnly(true);
            GuardContextHolder.set(guard);
            var brave = usableBrave();
            var naver = usableNaver();
            var exa = mock(ExaWebSearchService.class);
            when(exa.canStartLiteSearch(query)).thenReturn(true);
            when(exa.liteWaitMs()).thenReturn(500L);
            when(brave.search(eq(query), eq(3))).thenReturn(List.of(community));
            var trace = new NaverSearchService.SearchTrace();
            trace.outcomeClass = "NONE";
            when(naver.searchWithTraceSync(eq(query), eq(3), org.mockito.ArgumentMatchers.any(java.time.Duration.class)))
                    .thenReturn(new NaverSearchService.SearchResult(
                            List.of(alreadyCovered ? primary : alternate), trace));
            when(exa.search(eq(query), eq(3), eq(false), org.mockito.ArgumentMatchers.anyLong()))
                    .thenReturn(new ExaWebSearchService.SearchResult(List.of(primary), "NONE", 200, 1, true, false));
            var provider = boundedProvider(naver, brave, null);
            ReflectionTestUtils.setField(provider, "exaWebSearchService", exa);

            assertEquals(primary, publicLightResult(provider, query).get(0));
            assertEquals(1, TraceStore.get("chat.search.light.primarySelected"));
            verify(brave).searchWithMeta(query, 3);
            verify(naver).searchWithTraceSync(eq(query), eq(3), org.mockito.ArgumentMatchers.any(java.time.Duration.class));
            verify(exa, times(alreadyCovered ? 0 : 1))
                    .search(eq(query), eq(3), eq(false), org.mockito.ArgumentMatchers.anyLong());
        }
    }

    private static String officialJep395Query() {
        return "What does OpenJDK JEP 395 say about Java records? Cite the official document.";
    }

    private static String officialJep395Snippet() {
        return "OpenJDK JEP 395 Java records\nURL: https://openjdk.org/jeps/395";
    }

    private static void useOfficialJep395Light(String query) {
        TraceStore.putInternal("web.publicLight", true);
        var guard = GuardContext.defaultContext();
        guard.setUserQuery(query);
        guard.setOfficialOnly(true);
        GuardContextHolder.set(guard);
    }

    private static void healthyNaverOfficial(NaverSearchService naver, String query, String primary) {
        var trace = new NaverSearchService.SearchTrace();
        trace.outcomeClass = "NONE";
        when(naver.searchWithTraceSync(eq(query), eq(3), any(Duration.class)))
                .thenReturn(new NaverSearchService.SearchResult(List.of(primary), trace));
    }

    private static void assertSingleOfficialFallback(String primary, List<String> result,
            BraveSearchService brave, NaverSearchService naver, String query, int braveCalls) {
        assertEquals(List.of(primary), result);
        assertEquals(1, TraceStore.get("chat.search.light.primaryDiscovered"));
        assertEquals(1, TraceStore.get("chat.search.light.primarySelected"));
        assertEquals(2, TraceStore.get("chat.search.light.providerSlots"));
        verify(brave, times(braveCalls)).searchWithMeta(query, 3);
        verify(naver, times(1)).searchWithTraceSync(eq(query), eq(3), any(Duration.class));
    }

    private static java.util.concurrent.ThreadPoolExecutor countingSingleThreadExecutor(
            java.util.concurrent.CountDownLatch submissions) {
        return new java.util.concurrent.ThreadPoolExecutor(1, 1, 0L,
                java.util.concurrent.TimeUnit.MILLISECONDS, new java.util.concurrent.LinkedBlockingQueue<>()) {
            @Override
            public void execute(Runnable command) {
                submissions.countDown();
                super.execute(command);
            }
        };
    }

    private static com.abandonware.ai.addons.budget.TimeBudget fakeTimeBudget(long budgetMs,
            java.util.concurrent.atomic.AtomicLong clock) throws Exception {
        var constructor = com.abandonware.ai.addons.budget.TimeBudget.class
                .getDeclaredConstructor(long.class, java.util.function.LongSupplier.class);
        constructor.setAccessible(true);
        return constructor.newInstance(budgetMs, (java.util.function.LongSupplier) clock::get);
    }

    @Test
    void a01QueuedWorkerParentCancellationReturnsClientCancelledWithoutProviderIo() throws Exception {
        TraceStore.putInternal("web.publicLight", true);
        var parent = new com.abandonware.ai.addons.budget.TimeBudget(10_000L);
        com.abandonware.ai.addons.budget.TimeBudgetContext.set(parent);
        var brave = usableBrave();
        var naver = usableNaver();
        var provider = boundedProvider(naver, brave, null);
        var enteredBlocker = new java.util.concurrent.CountDownLatch(1);
        var releaseBlocker = new java.util.concurrent.CountDownLatch(1);
        var submissions = new java.util.concurrent.CountDownLatch(2);
        var executor = countingSingleThreadExecutor(submissions);
        var controllerFailure = new AtomicReference<Throwable>();
        try {
            executor.execute(() -> {
                enteredBlocker.countDown();
                try {
                    releaseBlocker.await();
                } catch (InterruptedException interrupted) {
                    Thread.currentThread().interrupt();
                }
            });
            assertTrue(enteredBlocker.await(2, java.util.concurrent.TimeUnit.SECONDS));
            ReflectionTestUtils.setField(provider, "searchIoExecutor", executor);
            var controller = new Thread(() -> {
                try {
                    if (!submissions.await(2, java.util.concurrent.TimeUnit.SECONDS)) {
                        throw new IllegalStateException("search attempt was not queued");
                    }
                    parent.cancel();
                } catch (Throwable failure) {
                    controllerFailure.set(failure);
                } finally {
                    releaseBlocker.countDown();
                }
            });
            controller.start();

            assertEquals(List.of(), provider.search("queued synthetic public search", 3));

            controller.join(2_000L);
            assertFalse(controller.isAlive());
            assertNull(controllerFailure.get());
            assertEquals("SKIPPED_BY_POLICY", TraceStore.get("chat.subsystem.legacyWebState"));
            assertEquals(1, TraceStore.get("web.hybrid.execution.submitted"));
            assertEquals(1, TraceStore.get("web.hybrid.execution.skippedBeforeStart"));
            verify(brave, never()).searchWithMeta(anyString(), anyInt());
            verify(naver, never()).searchWithTraceSync(anyString(), anyInt(), any(Duration.class));
        } finally {
            releaseBlocker.countDown();
            executor.shutdownNow();
            com.abandonware.ai.addons.budget.TimeBudgetContext.clear();
        }
    }

    @Test
    void a02QueuedWorkerDeadlineExpiryReturnsTimeoutOrBudgetNotTrueZero() throws Exception {
        TraceStore.putInternal("web.publicLight", true);
        var clock = new java.util.concurrent.atomic.AtomicLong(1_000_000_000L);
        var parent = fakeTimeBudget(1_500L, clock);
        com.abandonware.ai.addons.budget.TimeBudgetContext.set(parent);
        var brave = usableBrave();
        var naver = usableNaver();
        var provider = boundedProvider(naver, brave, null);
        var enteredBlocker = new java.util.concurrent.CountDownLatch(1);
        var releaseBlocker = new java.util.concurrent.CountDownLatch(1);
        var submissions = new java.util.concurrent.CountDownLatch(2);
        var executor = countingSingleThreadExecutor(submissions);
        var controllerFailure = new AtomicReference<Throwable>();
        try {
            executor.execute(() -> {
                enteredBlocker.countDown();
                try {
                    releaseBlocker.await();
                } catch (InterruptedException interrupted) {
                    Thread.currentThread().interrupt();
                }
            });
            assertTrue(enteredBlocker.await(2, java.util.concurrent.TimeUnit.SECONDS));
            ReflectionTestUtils.setField(provider, "searchIoExecutor", executor);
            var controller = new Thread(() -> {
                try {
                    if (!submissions.await(2, java.util.concurrent.TimeUnit.SECONDS)) {
                        throw new IllegalStateException("search attempt was not queued");
                    }
                    clock.addAndGet(java.util.concurrent.TimeUnit.MILLISECONDS.toNanos(2_000L));
                } catch (Throwable failure) {
                    controllerFailure.set(failure);
                } finally {
                    releaseBlocker.countDown();
                }
            });
            controller.start();

            assertEquals(List.of(), provider.search("queued synthetic public search", 3));

            controller.join(2_000L);
            assertFalse(controller.isAlive());
            assertNull(controllerFailure.get());
            assertEquals("EXECUTION_FAILED", TraceStore.get("chat.subsystem.legacyWebState"));
            assertEquals("TIMEOUT_OR_BUDGET", TraceStore.get("chat.subsystem.legacyReason"));
            assertNotEquals("TRUE_ZERO", TraceStore.get("chat.subsystem.legacyReason"));
            assertEquals(1, TraceStore.get("web.hybrid.execution.submitted"));
            assertEquals(1, TraceStore.get("web.hybrid.execution.skippedBeforeStart"));
            verify(brave, never()).searchWithMeta(anyString(), anyInt());
            verify(naver, never()).searchWithTraceSync(anyString(), anyInt(), any(Duration.class));
        } finally {
            releaseBlocker.countDown();
            executor.shutdownNow();
            com.abandonware.ai.addons.budget.TimeBudgetContext.clear();
        }
    }

    @Test
    void a03UnexpectedNullFutureMapsToProviderErrorAndAllowsHealthyFallback() throws Exception {
        var clock = new java.util.concurrent.atomic.AtomicLong(1_000_000_000L);
        com.abandonware.ai.addons.budget.TimeBudgetContext.set(fakeTimeBudget(10_000L, clock));
        try {
            var awaitLightSearch = HybridWebSearchProvider.class.getDeclaredMethod("awaitLightSearch",
                    String.class, java.util.concurrent.Future.class, long.class);
            awaitLightSearch.setAccessible(true);
            Object absent = awaitLightSearch.invoke(null, "BRAVE",
                    java.util.concurrent.CompletableFuture.completedFuture(null),
                    System.nanoTime() + java.util.concurrent.TimeUnit.MILLISECONDS.toNanos(5_000L));
            Object outcome = absent.getClass().getDeclaredMethod("outcome").invoke(absent);
            assertEquals("PROVIDER_ERROR", outcome);
        } finally {
            com.abandonware.ai.addons.budget.TimeBudgetContext.clear();
        }

        TraceStore.clear();
        String query = officialJep395Query();
        String primary = officialJep395Snippet();
        useOfficialJep395Light(query);
        var brave = usableBrave();
        var naver = usableNaver();
        org.mockito.Mockito.doReturn(new com.example.lms.service.web.BraveSearchResult(
                List.of(), com.example.lms.service.web.BraveSearchResult.Status.EXCEPTION,
                null, 0L, "synthetic failure", 0L)).when(brave).searchWithMeta(query, 3);
        healthyNaverOfficial(naver, query, primary);

        var result = publicLightResult(boundedProvider(naver, brave, null), query);

        assertSingleOfficialFallback(primary, result, brave, naver, query, 1);
    }

    @Test
    void a04SingleOfficialPrimary429FallsBackToHealthySecondProviderOnce() {
        String query = officialJep395Query();
        String primary = officialJep395Snippet();
        useOfficialJep395Light(query);
        var brave = usableBrave();
        var naver = usableNaver();
        org.mockito.Mockito.doReturn(new com.example.lms.service.web.BraveSearchResult(
                List.of(), com.example.lms.service.web.BraveSearchResult.Status.HTTP_429,
                429, 0L, "synthetic 429", 0L)).when(brave).searchWithMeta(query, 3);
        healthyNaverOfficial(naver, query, primary);

        var result = publicLightResult(boundedProvider(naver, brave, null), query);

        assertSingleOfficialFallback(primary, result, brave, naver, query, 1);
    }

    @Test
    void a05SingleOfficialPrimary401OrUnconfiguredFallsBackToHealthySecondProviderOnce() {
        for (String mode : List.of("http401", "unconfigured")) {
            TraceStore.clear();
            String query = officialJep395Query();
            String primary = officialJep395Snippet();
            useOfficialJep395Light(query);
            var brave = usableBrave();
            var naver = usableNaver();
            if ("unconfigured".equals(mode)) {
                when(brave.isEnabled()).thenReturn(false);
            } else {
                org.mockito.Mockito.doReturn(new com.example.lms.service.web.BraveSearchResult(
                        List.of(), com.example.lms.service.web.BraveSearchResult.Status.HTTP_ERROR,
                        401, 0L, "synthetic 401", 0L)).when(brave).searchWithMeta(query, 3);
            }
            healthyNaverOfficial(naver, query, primary);

            var result = publicLightResult(boundedProvider(naver, brave, null), query);

            assertSingleOfficialFallback(primary, result, brave, naver, query,
                    "unconfigured".equals(mode) ? 0 : 1);
        }
    }

    @Test
    void a19AttemptLocalClientCancelFallsBackToHealthySecondProviderOnce() {
        String query = officialJep395Query();
        String primary = officialJep395Snippet();
        useOfficialJep395Light(query);
        var brave = usableBrave();
        var naver = usableNaver();
        var primaryStarted = new java.util.concurrent.CountDownLatch(1);
        org.mockito.Mockito.doAnswer(call -> {
            primaryStarted.countDown();
            return new com.example.lms.service.web.BraveSearchResult(
                    List.of(), com.example.lms.service.web.BraveSearchResult.Status.EXCEPTION,
                    null, 0L, "cancelled", 0L);
        }).when(brave).searchWithMeta(query, 3);
        healthyNaverOfficial(naver, query, primary);

        var result = publicLightResult(boundedProvider(naver, brave, null), query);

        assertEquals(0L, primaryStarted.getCount());
        assertSingleOfficialFallback(primary, result, brave, naver, query, 1);
    }

    @Test
    void a19TrueParentCancelStopsOfficialFallbackImmediately() throws Exception {
        String query = officialJep395Query();
        useOfficialJep395Light(query);
        var parent = new com.abandonware.ai.addons.budget.TimeBudget(10_000L);
        com.abandonware.ai.addons.budget.TimeBudgetContext.set(parent);
        var brave = usableBrave();
        var naver = usableNaver();
        var primaryStarted = new java.util.concurrent.CountDownLatch(1);
        org.mockito.Mockito.doAnswer(call -> {
            primaryStarted.countDown();
            parent.cancel();
            return new com.example.lms.service.web.BraveSearchResult(
                    List.of(), com.example.lms.service.web.BraveSearchResult.Status.EXCEPTION,
                    null, 0L, "cancelled", 0L);
        }).when(brave).searchWithMeta(query, 3);
        try {
            var result = publicLightResult(boundedProvider(naver, brave, null), query);

            assertEquals(List.of(), result);
            assertEquals(0L, primaryStarted.getCount());
            assertEquals(0, TraceStore.get("chat.search.light.primarySelected"));
            assertEquals(1, TraceStore.get("chat.search.light.providerSlots"));
            assertEquals("SKIPPED_BY_POLICY", TraceStore.get("chat.subsystem.legacyWebState"));
            verify(brave, times(1)).searchWithMeta(query, 3);
            verify(naver, never()).searchWithTraceSync(anyString(), anyInt(), any(Duration.class));
        } finally {
            com.abandonware.ai.addons.budget.TimeBudgetContext.clear();
        }
    }

    @Test
    void namedOfficialDocumentPairRespectsIndependentAndNoCitationRequests() {
        String question = "Compare OpenJDK JEP 444 and JEP 436 virtual threads.";
        assertTrue(com.example.lms.util.QueryTypeHeuristics.javaOfficialJepPair(question).isEmpty());
        assertTrue(com.example.lms.util.QueryTypeHeuristics.javaOfficialJepPair(
                question + " Cite two official sources.").isEmpty());
        assertTrue(com.example.lms.util.QueryTypeHeuristics.javaOfficialJepPair(
                question + " Cite the official documents without any links.").isEmpty());
        assertTrue(com.example.lms.util.QueryTypeHeuristics.javaOfficialJepPair(
                question + " Cite the official documents. Do not provide official sources.").isEmpty());
        assertTrue(com.example.lms.util.QueryTypeHeuristics.javaOfficialJepPair(
                question + " Cite the official documents. The sources must be independent.").isEmpty());
        assertTrue(com.example.lms.util.QueryTypeHeuristics.javaOfficialJepPair(
                question + " Cite the official documents. Add a source from a second publisher.").isEmpty());
        assertTrue(com.example.lms.util.QueryTypeHeuristics.javaOfficialJepPair(
                "Translate the expression \"cite official documents\" beside OpenJDK JEP 444 and JEP 436.").isEmpty());
        assertTrue(com.example.lms.util.QueryTypeHeuristics.javaOfficialJepPair(
                question + " Translate `공식 근거를 붙여 주세요`.").isEmpty());
    }

    @Test
    void publicLightRejectsAnIncidentalMentionForTheConfirmedAliasTarget() {
        TraceStore.putInternal("web.publicLight", true);
        TraceStore.putInternal("web.publicLight.confirmedSubject", true);
        var naver = usableNaver();
        var brave = usableBrave();
        String query = "네리아 조합은?";
        var trace = new NaverSearchService.SearchTrace();
        trace.outcomeClass = "NONE";
        when(naver.searchWithTraceSync(eq(query), eq(3), org.mockito.ArgumentMatchers.any(java.time.Duration.class)))
                .thenReturn(new NaverSearchService.SearchResult(List.of(
                        "- <a href=\"https://example.org/other\" target=\"_blank\" rel=\"noopener\">"
                                + "알드린 조합 추천</a>: 네리아도 플레이할 수 있어요."), trace));
        String bound = "네리아 조합 추천\n네리아 중심의 파티입니다.\nURL: https://example.org/wanted";
        org.mockito.Mockito.doReturn(com.example.lms.service.web.BraveSearchResult.ok(List.of(bound), 0))
                .when(brave).searchWithMeta(query, 3);
        assertEquals(List.of(bound), publicLightResult(boundedProvider(naver, brave, null), query));
        verify(brave).searchWithMeta(query, 3);
    }

    @Test
    void publicLightDoesNotStripAnExplicitSiteOrExclusionInSubjectRecovery() {
        TraceStore.putInternal("web.publicLight", true);
        TraceStore.putInternal("web.publicLight.confirmedSubject", true);
        var naver = usableNaver();
        var brave = usableBrave();
        String query = "네리아 조합은? site:example.org -알드린";
        var trace = new NaverSearchService.SearchTrace();
        trace.outcomeClass = "TRUE_ZERO";
        when(naver.searchWithTraceSync(eq(query), eq(3), org.mockito.ArgumentMatchers.any(java.time.Duration.class)))
                .thenReturn(new NaverSearchService.SearchResult(List.of(), trace));
        org.mockito.Mockito.doReturn(com.example.lms.service.web.BraveSearchResult.ok(List.of(), 0))
                .when(brave).searchWithMeta(query, 3);
        assertEquals(List.of(), publicLightResult(boundedProvider(naver, brave, null), query));
        verify(naver, never()).searchWithTraceSync(eq("네리아"), eq(3),
                org.mockito.ArgumentMatchers.any(java.time.Duration.class));
        verify(brave, never()).searchWithMeta("네리아", 3);
    }

    private static List<String> publicLightResult(HybridWebSearchProvider provider, String query) {
        return publicLightResult(provider, query, 3);
    }

    private static List<String> publicLightResult(HybridWebSearchProvider provider, String query, int topK) {
        var executor = java.util.concurrent.Executors.newFixedThreadPool(3);
        try {
            ReflectionTestUtils.setField(provider, "searchIoExecutor", executor);
            return provider.search(query, topK);
        } finally {
            executor.shutdownNow();
        }
    }

    @Test
    void publicStableKoreanSearchUsesNaverAndStopsWhenCoverageIsEnough() {
        TraceStore.putInternal("web.publicAdaptive", true);
        var naver = usableNaver();
        var brave = usableBrave();
        var hits = List.of("서울 지하철 노선과 승차권 안내\nURL: https://seoulmetro.co.kr/tickets",
                "서울 지하철 노선별 운행 안내\nURL: https://seoulmetro.co.kr/routes");
        var trace = new NaverSearchService.SearchTrace();
        ReflectionTestUtils.setField(trace, "outcomeClass", "NONE");
        when(naver.searchWithTraceSync(anyString(), eq(3), org.mockito.ArgumentMatchers.any(java.time.Duration.class)))
                .thenReturn(new NaverSearchService.SearchResult(hits, trace));
        assertEquals(hits, boundedProvider(naver, brave, null).search("서울 지하철 노선", 3));
        assertEquals("naver-first", TraceStore.get("webSearch.providerPreference"));
        verify(brave, never()).searchWithMeta(anyString(), eq(3));
    }

    @Test
    void publicKoreanQuotaFailureSwitchesToBraveWithoutReplayingNaver() {
        TraceStore.putInternal("web.publicAdaptive", true);
        var naver = usableNaver();
        var brave = usableBrave();
        var trace = new NaverSearchService.SearchTrace();
        ReflectionTestUtils.setField(trace, "outcomeClass", "RATE_LIMIT");
        when(naver.searchWithTraceSync(anyString(), eq(3), org.mockito.ArgumentMatchers.any(java.time.Duration.class)))
                .thenReturn(new NaverSearchService.SearchResult(List.of(), trace));
        var hits = List.of("서울 지하철 노선 안내");
        when(brave.searchCacheOnly(anyString(), eq(3))).thenReturn(hits);
        assertEquals(hits, boundedProvider(naver, brave, null).search("서울 지하철 노선", 3));
        verify(naver, times(1)).searchWithTraceSync(anyString(), eq(3),
                org.mockito.ArgumentMatchers.any(java.time.Duration.class));
        verify(brave, times(1)).searchCacheOnly(anyString(), eq(3));
    }

    @Test
    void publicOfficialFreshnessAndLocaleChangeTheInitialProvider() {
        assertTrue(HybridWebSearchProvider.preferNaverForPublicQuery("서울 지하철 노선"));
        assertFalse(HybridWebSearchProvider.preferNaverForPublicQuery("공식 문서의 오늘 최신 판"));
        assertFalse(HybridWebSearchProvider.preferNaverForPublicQuery("PostgreSQL version policy"));
    }

    @Test
    void twoSnippetsFromOneUrlDoNotClosePublicSearch() {
        var hits = List.of("OpenJDK JEP describes records\nURL: https://example.org/java?utm_source=a",
                "OpenJDK JEP discusses record changes\nURL: https://example.org/java#records");
        assertFalse(HybridWebSearchProvider.hasSufficientPublicWebCoverage("OpenJDK JEP records", hits, 3));
        assertFalse(HybridWebSearchProvider.hasSufficientPublicWebCoverage("OpenJDK JEP latest official update", hits, 3));
    }

    @Test
    void directBraveLeavesTheAnswerReserveOnTheOriginalClock() throws Exception {
        verifyBraveAnswerReserve(false);
    }

    @Test
    void conversateBraveSupplementLeavesTheAnswerReserve() throws Exception {
        verifyBraveAnswerReserve(true);
    }

    @Test
    void slowBraveLeavesTimeForHealthyNaverAlternate() throws Exception {
        verifySlowPrimaryAllocation(true);
    }

    @Test
    void slowBraveKeepsFullOptionalBudgetWithoutAnEligibleAlternate() throws Exception {
        verifySlowPrimaryAllocation(false);
    }

    private void verifySlowPrimaryAllocation(boolean alternateEligible) throws Exception {
        verifySlowPrimaryAllocation(alternateEligible, 1_000L);
    }

    @Test
    void tinyOptionalBudgetKeepsBothProviderWindowsPositive() throws Exception {
        verifySlowPrimaryAllocation(true, 200L);
    }

    private void verifySlowPrimaryAllocation(boolean alternateEligible, long optionalMs) throws Exception {
        var clock = new java.util.concurrent.atomic.AtomicLong(1_000_000_000L);
        var constructor = com.abandonware.ai.addons.budget.TimeBudget.class
                .getDeclaredConstructor(long.class, java.util.function.LongSupplier.class);
        constructor.setAccessible(true);
        var parent = constructor.newInstance(1_200L + optionalMs, (java.util.function.LongSupplier) clock::get);
        var brave = usableBrave();
        var naver = usableNaver();
        when(naver.isEnabled()).thenReturn(alternateEligible);
        var observed = new java.util.concurrent.atomic.AtomicLong();
        org.mockito.Mockito.doAnswer(call -> {
            long allowed = com.abandonware.ai.addons.budget.TimeBudgetContext.get().remainingMillis();
            observed.set(allowed);
            clock.addAndGet(java.util.concurrent.TimeUnit.MILLISECONDS.toNanos(allowed));
            return com.example.lms.service.web.BraveSearchResult.ok(List.of(), allowed);
        }).when(brave).searchWithMeta(anyString(), eq(3));
        org.mockito.Mockito.doAnswer(call -> {
            assertTrue(((java.time.Duration) call.getArgument(2)).toMillis() >= 100L);
            clock.addAndGet(java.util.concurrent.TimeUnit.MILLISECONDS.toNanos(100L));
            var trace = new NaverSearchService.SearchTrace();
            trace.outcomeClass = "NONE";
            return new NaverSearchService.SearchResult(List.of("synthetic evidence"), trace);
        }).when(naver).searchWithTraceSync(anyString(), eq(3), org.mockito.ArgumentMatchers.any(java.time.Duration.class));
        com.abandonware.ai.addons.budget.TimeBudgetContext.set(parent);
        TraceStore.putInternal("web.answerReserveMs", 1_200L);
        try {
            assertEquals(alternateEligible ? List.of("synthetic evidence") : List.of(),
                    boundedProvider(naver, brave, null).search("synthetic subject", 3));
            assertEquals(alternateEligible ? optionalMs - Math.min(250L, optionalMs / 2L) : optionalMs,
                    observed.get());
            assertTrue(parent.remainingMillis() >= 1_200L);
            org.junit.jupiter.api.Assertions.assertSame(parent,
                    com.abandonware.ai.addons.budget.TimeBudgetContext.get());
            verify(brave, times(1)).searchWithMeta(anyString(), eq(3));
            verify(naver, times(alternateEligible ? 1 : 0)).searchWithTraceSync(
                    anyString(), eq(3), org.mockito.ArgumentMatchers.any(java.time.Duration.class));
        } finally {
            com.abandonware.ai.addons.budget.TimeBudgetContext.clear();
        }
    }

    private void verifyBraveAnswerReserve(boolean conversate) throws Exception {
        var clock = new java.util.concurrent.atomic.AtomicLong(1_000_000_000L);
        var constructor = com.abandonware.ai.addons.budget.TimeBudget.class
                .getDeclaredConstructor(long.class, java.util.function.LongSupplier.class);
        constructor.setAccessible(true);
        var parent = constructor.newInstance(2_200L, (java.util.function.LongSupplier) clock::get);
        var brave = usableBrave();
        var naver = usableNaver();
        if (!conversate) when(naver.isEnabled()).thenReturn(false);
        when(naver.searchSnippetsSync(anyString(), eq(3))).thenReturn(List.of());
        var observed = new java.util.concurrent.atomic.AtomicLong();
        org.mockito.Mockito.doAnswer(call -> {
            long allowed = com.abandonware.ai.addons.budget.TimeBudgetContext.get().remainingMillis();
            observed.set(allowed);
            clock.addAndGet(java.util.concurrent.TimeUnit.MILLISECONDS.toNanos(allowed));
            return com.example.lms.service.web.BraveSearchResult.ok(List.of("synthetic evidence"), allowed);
        }).when(brave).searchWithMeta(anyString(), eq(3));
        com.abandonware.ai.addons.budget.TimeBudgetContext.set(parent);
        TraceStore.putInternal("web.answerReserveMs", 1_200L);
        if (conversate) TraceStore.put("conversate.web.singleCycle", true);
        try {
            assertEquals(List.of("synthetic evidence"), boundedProvider(naver, brave, null)
                    .search("synthetic subject", 3));
            assertEquals(1_000L, observed.get(), "Brave may consume only optional search time");
            assertEquals(1_200L, parent.remainingMillis(), "answer time must survive a slow search");
            org.junit.jupiter.api.Assertions.assertSame(parent,
                    com.abandonware.ai.addons.budget.TimeBudgetContext.get());
        } finally {
            com.abandonware.ai.addons.budget.TimeBudgetContext.clear();
        }
    }

    @Test
    void parentCancellationIsVisibleInsideTheBraveBudget() {
        var parent = new com.abandonware.ai.addons.budget.TimeBudget(10_000L);
        var brave = usableBrave();
        org.mockito.Mockito.doAnswer(call -> {
            parent.cancel();
            org.junit.jupiter.api.Assertions.assertTrue(
                    com.abandonware.ai.addons.budget.TimeBudgetContext.get().expired());
            return com.example.lms.service.web.BraveSearchResult.disabled(0L);
        }).when(brave).searchWithMeta(anyString(), eq(3));
        com.abandonware.ai.addons.budget.TimeBudgetContext.set(parent);
        TraceStore.putInternal("web.answerReserveMs", 1_200L);
        try {
            assertEquals(List.of(), boundedProvider(usableNaver(), brave, null).search("subject", 3));
            org.junit.jupiter.api.Assertions.assertSame(parent,
                    com.abandonware.ai.addons.budget.TimeBudgetContext.get());
        } finally {
            com.abandonware.ai.addons.budget.TimeBudgetContext.clear();
        }
    }

    @Test
    void conversateCacheMissThatExhaustsSearchTimeRecordsNoLiveCall() throws Exception {
        var clock = new java.util.concurrent.atomic.AtomicLong(1_000_000_000L);
        var constructor = com.abandonware.ai.addons.budget.TimeBudget.class
                .getDeclaredConstructor(long.class, java.util.function.LongSupplier.class);
        constructor.setAccessible(true);
        var parent = constructor.newInstance(2_200L, (java.util.function.LongSupplier) clock::get);
        var brave = usableBrave();
        var naver = usableNaver();
        when(naver.searchSnippetsSync(anyString(), eq(3))).thenReturn(List.of());
        org.mockito.Mockito.doAnswer(call -> {
            clock.addAndGet(java.util.concurrent.TimeUnit.MILLISECONDS.toNanos(1_000L));
            return List.of();
        }).when(brave).searchCacheOnly(anyString(), eq(3));
        TraceStore.put("conversate.web.singleCycle", true);
        TraceStore.putInternal("web.answerReserveMs", 1_200L);
        com.abandonware.ai.addons.budget.TimeBudgetContext.set(parent);
        try {
            assertEquals(List.of(), boundedProvider(naver, brave, null).search("subject", 3));
            verify(brave, never()).searchWithMeta(anyString(), org.mockito.ArgumentMatchers.anyInt());
            var receipt = (java.util.Map<?, ?>) TraceStore.get("conversate.search.BRAVE");
            assertEquals(0, receipt.get("requestCount"));
            assertEquals("TIMEOUT_OR_BUDGET", receipt.get("failureReason"));
            assertEquals(1_200L, parent.remainingMillis());
        } finally {
            com.abandonware.ai.addons.budget.TimeBudgetContext.clear();
        }
    }

    @Test
    void braveFailureRestoresTheOriginalScopedBudget() {
        var parent = new com.abandonware.ai.addons.budget.TimeBudget(10_000L);
        var brave = usableBrave();
        org.mockito.Mockito.doThrow(new IllegalStateException("synthetic failure"))
                .when(brave).searchWithMeta(anyString(), eq(3));
        com.abandonware.ai.addons.budget.TimeBudgetContext.set(parent);
        TraceStore.putInternal("web.answerReserveMs", 1_200L);
        try {
            assertEquals(List.of(), boundedProvider(mock(NaverSearchService.class), brave, null)
                    .search("subject", 3));
            org.junit.jupiter.api.Assertions.assertSame(parent,
                    com.abandonware.ai.addons.budget.TimeBudgetContext.scopedBudget());
            verify(brave, times(1)).searchWithMeta("subject", 3);
        } finally {
            com.abandonware.ai.addons.budget.TimeBudgetContext.clear();
        }
    }

    @Test
    void answerReserveThatConsumesTheBudgetSkipsLiveSearch() {
        var parent = new com.abandonware.ai.addons.budget.TimeBudget(1_200L);
        var brave = usableBrave();
        var naver = usableNaver();
        com.abandonware.ai.addons.budget.TimeBudgetContext.set(parent);
        TraceStore.putInternal("web.answerReserveMs", 1_200L);
        try {
            assertEquals(List.of(), boundedProvider(naver, brave, null).search("subject", 3));
            verify(brave, never()).searchWithMeta(anyString(), org.mockito.ArgumentMatchers.anyInt());
            verify(naver, never()).searchWithTraceSync(anyString(), org.mockito.ArgumentMatchers.anyInt(),
                    org.mockito.ArgumentMatchers.any(java.time.Duration.class));
            org.junit.jupiter.api.Assertions.assertSame(parent,
                    com.abandonware.ai.addons.budget.TimeBudgetContext.get());
        } finally {
            com.abandonware.ai.addons.budget.TimeBudgetContext.clear();
        }
    }

    @Test void conversateNaverEnoughSkipsBraveAndAllExpansion() {
        TraceStore.put("conversate.web.singleCycle",true);
        var naver=usableNaver();var brave=usableBrave();var gateway=mock(GeminiGateway.class);
        var hits=List.of("서울 지하철 이용 방법 안내", "서울 지하철 노선 이용 안내", "서울 지하철 승차권 안내");
        when(naver.searchSnippetsSync(anyString(),eq(3))).thenReturn(hits);
        assertEquals(hits,boundedProvider(naver,brave,gateway).search("서울 지하철 이용 방법",3));
        assertEquals("provider_search_method",((java.util.Map<?,?>)TraceStore.get("conversate.search.NAVER")).get("requestCountScope"));
        verify(brave,never()).searchWithMeta(anyString(),eq(3));
        verify(gateway,never()).expandSearchQueryOnce(anyString());
    }

    @Test void conversateAdmissionAndBudgetFailuresDoNotCascadeToBrave() {
        for(String failure:List.of("AUTH_OR_CONFIG","RATE_LIMIT","TIMEOUT_OR_BUDGET","CLIENT_CANCELLED","PROVIDER_ERROR")){
            TraceStore.clear();TraceStore.put("conversate.web.singleCycle",true);
            var naver=usableNaver();var brave=usableBrave();var gateway=mock(GeminiGateway.class);
            var trace=new NaverSearchService.SearchTrace();ReflectionTestUtils.setField(trace,"outcomeClass",failure);
            org.mockito.Mockito.doReturn(new NaverSearchService.SearchResult(List.of(),trace)).when(naver).searchWithTraceSync(anyString(), eq(3), org.mockito.ArgumentMatchers.any(java.time.Duration.class));
            assertEquals(List.of(),boundedProvider(naver,brave,gateway).search("서울 지하철 이용 방법",3));
            verify(brave,never()).searchWithMeta(anyString(),eq(3));
            assertEquals(failure,TraceStore.get("web.boundedRoute.terminalReason"));
        }
    }

    @Test
    void conversateLossyAuthAndQuotaClassificationDoesNotCascade() {
        for (int status : List.of(429, 401, 403)) {
            TraceStore.clear();
            TraceStore.put("conversate.web.singleCycle", true);
            var naver = usableNaver();
            var brave = usableBrave();
            org.mockito.Mockito.doAnswer(call -> {
                TraceStore.put("web.naver.httpStatus", status);
                TraceStore.put("web.naver.rateLimited", status == 429);
                var trace = new NaverSearchService.SearchTrace();
                ReflectionTestUtils.setField(trace, "outcomeClass", "PROVIDER_ERROR");
                return new NaverSearchService.SearchResult(List.of(), trace);
            }).when(naver).searchWithTraceSync(anyString(), eq(3),
                    org.mockito.ArgumentMatchers.any(java.time.Duration.class));

            assertEquals(List.of(), boundedProvider(naver, brave, null).search("synthetic subject", 3));
            verify(brave, never()).searchCacheOnly(anyString(), org.mockito.ArgumentMatchers.anyInt());
            verify(brave, never()).searchWithMeta(anyString(), org.mockito.ArgumentMatchers.anyInt());
            assertEquals("PROVIDER_ERROR", TraceStore.get("web.boundedRoute.terminalReason"));
        }
    }

    @Test
    void conversateSchemaFailureUsesOneAlternateAndKeepsBothReceipts() {
        for (String failure : List.of("PARSE_ERROR")) {
            TraceStore.clear();
            TraceStore.put("conversate.web.singleCycle", true);
            var naver = usableNaver();
            var brave = usableBrave();
            var gateway = mock(GeminiGateway.class);
            var trace = new NaverSearchService.SearchTrace();
            ReflectionTestUtils.setField(trace, "outcomeClass", failure);
            org.mockito.Mockito.doReturn(new NaverSearchService.SearchResult(List.of(), trace))
                    .when(naver).searchWithTraceSync(anyString(), eq(3),
                            org.mockito.ArgumentMatchers.any(java.time.Duration.class));
            when(brave.search(anyString(), eq(3))).thenReturn(List.of("alternate evidence"));

            assertEquals(List.of("alternate evidence"),
                    boundedProvider(naver, brave, gateway).search("synthetic private subject", 3));
            var first = (java.util.Map<?, ?>) TraceStore.get("conversate.search.NAVER");
            var second = (java.util.Map<?, ?>) TraceStore.get("conversate.search.BRAVE");
            assertNotNull(second);
            assertEquals(failure, first.get("failureReason"));
            assertEquals("NONE", second.get("failureReason"));
            assertEquals("provider_failure", second.get("fallbackReason"));
            assertEquals(1, first.get("requestCount"));
            assertEquals(1, second.get("requestCount"));
            assertEquals("initial-hit", TraceStore.get("web.boundedRoute.terminalReason"));
            assertFalse(first.toString().contains("private"));
            assertFalse(second.toString().contains("private"));
            verify(naver, times(1)).searchWithTraceSync(anyString(), eq(3),
                    org.mockito.ArgumentMatchers.any(java.time.Duration.class));
            verify(brave, times(1)).searchWithMeta(anyString(), eq(3));
            verify(gateway, never()).expandSearchQueryOnce(anyString());
        }
    }

    @Test
    void conversateThrownProviderFailureIsTerminal() {
        TraceStore.put("conversate.web.singleCycle", true);
        var naver = usableNaver();
        var brave = usableBrave();
        var gateway = mock(GeminiGateway.class);
        org.mockito.Mockito.doThrow(new IllegalStateException("synthetic private error body"))
                .when(naver).searchWithTraceSync(anyString(), eq(3),
                        org.mockito.ArgumentMatchers.any(java.time.Duration.class));
        assertEquals(List.of(), boundedProvider(naver, brave, gateway).search("synthetic subject", 3));
        assertEquals("PROVIDER_ERROR", TraceStore.get("web.boundedRoute.terminalReason"));
        var first = (java.util.Map<?, ?>) TraceStore.get("conversate.search.NAVER");
        var second = (java.util.Map<?, ?>) TraceStore.get("conversate.search.BRAVE");
        assertNull(second);
        assertEquals("PROVIDER_ERROR", first.get("failureReason"));
        assertFalse(first.toString().contains("private"));
        verify(naver, times(1)).searchWithTraceSync(anyString(), eq(3),
                org.mockito.ArgumentMatchers.any(java.time.Duration.class));
        verify(brave, never()).searchWithMeta(anyString(), eq(3));
        verify(gateway, never()).expandSearchQueryOnce(anyString());
    }

    @Test
    void conversateSchemaAndAlternateFailuresKeepBothReceipts() {
        TraceStore.put("conversate.web.singleCycle", true);
        var naver = usableNaver();
        var brave = usableBrave();
        var trace = new NaverSearchService.SearchTrace();
        ReflectionTestUtils.setField(trace, "outcomeClass", "PARSE_ERROR");
        org.mockito.Mockito.doReturn(new NaverSearchService.SearchResult(List.of(), trace))
                .when(naver).searchWithTraceSync(anyString(), eq(3),
                        org.mockito.ArgumentMatchers.any(java.time.Duration.class));
        org.mockito.Mockito.doReturn(new com.example.lms.service.web.BraveSearchResult(List.of(),
                com.example.lms.service.web.BraveSearchResult.Status.EXCEPTION,
                null, 1L, "json-parse-error", 0)).when(brave).searchWithMeta(anyString(), eq(3));
        assertEquals(List.of(), boundedProvider(naver, brave, null).search("synthetic subject", 3));
        assertEquals("PARSE_ERROR", ((java.util.Map<?, ?>) TraceStore.get("conversate.search.NAVER")).get("failureReason"));
        assertEquals("PARSE_ERROR", ((java.util.Map<?, ?>) TraceStore.get("conversate.search.BRAVE")).get("failureReason"));
        assertEquals("PARSE_ERROR", TraceStore.get("web.boundedRoute.terminalReason"));
        verify(brave, times(1)).searchWithMeta(anyString(), eq(3));
    }

    @Test
    void conversateFailureCanUseAlternateCacheWithoutLiveDispatch() {
        TraceStore.put("conversate.web.singleCycle", true);
        var naver = usableNaver();
        var brave = usableBrave();
        var trace = new NaverSearchService.SearchTrace();
        ReflectionTestUtils.setField(trace, "outcomeClass", "PARSE_ERROR");
        org.mockito.Mockito.doReturn(new NaverSearchService.SearchResult(List.of(), trace))
                .when(naver).searchWithTraceSync(anyString(), eq(3),
                        org.mockito.ArgumentMatchers.any(java.time.Duration.class));
        when(brave.searchCacheOnly("cached subject", 3)).thenReturn(List.of("cached evidence"));

        assertEquals(List.of("cached evidence"), boundedProvider(naver, brave, null).search("cached subject", 3));
        var second = (java.util.Map<?, ?>) TraceStore.get("conversate.search.BRAVE");
        assertEquals(0, second.get("requestCount"));
        assertEquals("NONE", second.get("failureReason"));
        verify(brave, never()).searchWithMeta(anyString(), org.mockito.ArgumentMatchers.anyInt());
    }

    @Test
    void conversateProviderFailureCannotSpendTheAnswerReserve() throws Exception {
        TraceStore.put("conversate.web.singleCycle", true);
        TraceStore.putInternal("web.answerReserveMs", 1_200L);
        var clock = new java.util.concurrent.atomic.AtomicLong();
        var constructor = com.abandonware.ai.addons.budget.TimeBudget.class
                .getDeclaredConstructor(long.class, java.util.function.LongSupplier.class);
        constructor.setAccessible(true);
        var parent = constructor.newInstance(2_000L, (java.util.function.LongSupplier) clock::get);
        var naver = usableNaver();
        var brave = usableBrave();
        org.mockito.Mockito.doAnswer(call -> {
            clock.set(java.util.concurrent.TimeUnit.MILLISECONDS.toNanos(900));
            var trace = new NaverSearchService.SearchTrace();
            ReflectionTestUtils.setField(trace, "outcomeClass", "PARSE_ERROR");
            return new NaverSearchService.SearchResult(List.of(), trace);
        }).when(naver).searchWithTraceSync(anyString(), eq(3),
                org.mockito.ArgumentMatchers.any(java.time.Duration.class));
        com.abandonware.ai.addons.budget.TimeBudgetContext.set(parent);
        try {
            assertEquals(List.of(), boundedProvider(naver, brave, null).search("synthetic subject", 3));
            verify(brave, never()).searchCacheOnly(anyString(), org.mockito.ArgumentMatchers.anyInt());
            verify(brave, never()).searchWithMeta(anyString(), org.mockito.ArgumentMatchers.anyInt());
            assertEquals(1_100L, parent.remainingMillis());
        } finally {
            com.abandonware.ai.addons.budget.TimeBudgetContext.clear();
        }
    }

    @Test
    void concurrentConversateFailoverReceiptsStayWithTheirOwnRequest() throws Exception {
        var naver = usableNaver();
        var brave = usableBrave();
        var provider = boundedProvider(naver, brave, null);
        var barrier = new java.util.concurrent.CyclicBarrier(2);
        org.mockito.Mockito.doAnswer(call -> {
            String query = call.getArgument(0);
            barrier.await(5, java.util.concurrent.TimeUnit.SECONDS);
            var trace = new NaverSearchService.SearchTrace();
            boolean failed = query.startsWith("first");
            ReflectionTestUtils.setField(trace, "outcomeClass", failed ? "PARSE_ERROR" : "NONE");
            return new NaverSearchService.SearchResult(failed ? List.of()
                    : List.of("second subject first evidence", "second subject second evidence"), trace);
        }).when(naver).searchWithTraceSync(anyString(), eq(3),
                org.mockito.ArgumentMatchers.any(java.time.Duration.class));
        when(brave.search(anyString(), eq(3))).thenReturn(List.of("first subject alternate evidence"));
        var executor = java.util.concurrent.Executors.newFixedThreadPool(2);
        try {
            var first = executor.submit(() -> requestReceipts(provider, "first subject"));
            var second = executor.submit(() -> requestReceipts(provider, "second subject"));
            var recovered = first.get(10, java.util.concurrent.TimeUnit.SECONDS);
            var direct = second.get(10, java.util.concurrent.TimeUnit.SECONDS);
            assertEquals("PARSE_ERROR", recovered.get("naverFailure"));
            assertEquals("NONE", direct.get("naverFailure"));
            assertEquals(true, recovered.get("hasBrave"));
            assertEquals(false, direct.get("hasBrave"));
            verify(brave, times(1)).searchWithMeta(eq("first subject"), eq(3));
            verify(brave, never()).searchWithMeta(eq("second subject"), eq(3));
        } finally {
            executor.shutdownNow();
        }
    }

    private static java.util.Map<String, Object> requestReceipts(HybridWebSearchProvider provider, String query) {
        TraceStore.clear();
        TraceStore.put("conversate.web.singleCycle", true);
        try {
            provider.search(query, 3);
            var naver = (java.util.Map<?, ?>) TraceStore.get("conversate.search.NAVER");
            return java.util.Map.of("naverFailure", naver.get("failureReason"),
                    "hasBrave", TraceStore.get("conversate.search.BRAVE") != null);
        } finally {
            TraceStore.clear();
        }
    }

    @Test void conversateLatestRequestMergesNaverThenBrave() {
        TraceStore.put("conversate.web.singleCycle",true);
        var naver=usableNaver();var brave=usableBrave();var gateway=mock(GeminiGateway.class);
        when(naver.searchSnippetsSync(anyString(),eq(3))).thenReturn(List.of("서울 최신 교통 안내"));
        when(brave.search(anyString(),eq(3))).thenReturn(List.of("서울 최신 교통 교차검증"));
        assertEquals(List.of("서울 최신 교통 안내","서울 최신 교통 교차검증"),boundedProvider(naver,brave,gateway).search("서울 최신 교통 정보",3));
        var order=inOrder(naver,brave);order.verify(naver).searchWithTraceSync(anyString(), eq(3), org.mockito.ArgumentMatchers.any(java.time.Duration.class));order.verify(brave).searchWithMeta(anyString(),eq(3));
    }

    @Test void conversateLowRelevanceAndTrueZeroUseOnlyOneBraveSupplement() {
        for(var hits:List.of(List.<String>of(),List.of("축구 경기 결과","영화 개봉 안내","게임 소식"))){
            TraceStore.clear();TraceStore.put("conversate.web.singleCycle",true);
            var naver=usableNaver();var brave=usableBrave();var gateway=mock(GeminiGateway.class);
            when(naver.searchSnippetsSync(anyString(),eq(3))).thenReturn(hits);
            when(brave.search(anyString(),eq(3))).thenReturn(List.of("서울 지하철 이용 안내"));
            var results=boundedProvider(naver,brave,gateway).search("서울 지하철 이용 방법",3);
            assertEquals(List.of("서울 지하철 이용 안내"),results);
            verify(brave,times(1)).searchWithMeta(anyString(),eq(3));
            verify(naver,times(1)).searchWithTraceSync(anyString(), eq(3), org.mockito.ArgumentMatchers.any(java.time.Duration.class));
            verify(gateway,never()).expandSearchQueryOnce(anyString());
            var receipt=(java.util.Map<?,?>)TraceStore.get("conversate.search.BRAVE");
            assertEquals(hits.isEmpty()?"insufficient_results":"low_relevance_or_coverage",receipt.get("fallbackReason"));
            assertFalse(receipt.toString().contains("서울"));
        }
    }

    @Test
    void conversateSingleCycleNeverExpandsEvenWhenGlobalBoundedModeIsOff() {
        for (boolean bounded : List.of(true, false)) {
            TraceStore.clear();TraceStore.put("conversate.web.singleCycle",true);
            var brave=usableBrave();var naver=usableNaver();var gateway=mock(GeminiGateway.class);
            when(brave.search(anyString(),eq(3))).thenReturn(List.of());
            when(naver.searchSnippetsSync(anyString(),eq(3))).thenReturn(List.of());
            when(gateway.expandSearchQueryOnce(anyString())).thenReturn(Mono.just(expansion("expanded query","")));
            var provider=boundedProvider(naver,brave,gateway);
            ReflectionTestUtils.setField(provider,"boundedFallbackEnabled",bounded);
            assertEquals(List.of(),provider.search("synthetic current subject",3));
            verify(brave,times(1)).searchWithMeta(anyString(),eq(3));
            verify(naver,times(1)).searchWithTraceSync(anyString(), eq(3), org.mockito.ArgumentMatchers.any(java.time.Duration.class));
            verify(gateway,never()).expandSearchQueryOnce(anyString());
            assertEquals(1,TraceStore.get("web.boundedRoute.providerCycles"));
        }
    }

    @Test
    void providerFailuresAreNotZeroResultsAndDoNotTriggerGeminiExpansion() {
        var statuses=List.of(com.example.lms.service.web.BraveSearchResult.Status.HTTP_ERROR,
                com.example.lms.service.web.BraveSearchResult.Status.HTTP_429,
                com.example.lms.service.web.BraveSearchResult.Status.HTTP_ERROR,
                com.example.lms.service.web.BraveSearchResult.Status.EXCEPTION);
        var codes=List.of(401,429,504,200);
        var reasons=List.of("AUTH_OR_CONFIG","RATE_LIMIT","TIMEOUT_OR_BUDGET","PARSE_ERROR");
        for(int i=0;i<statuses.size();i++){
            TraceStore.clear();var brave=usableBrave();var naver=mock(NaverSearchService.class);var gateway=mock(GeminiGateway.class);
            org.mockito.Mockito.doReturn(new com.example.lms.service.web.BraveSearchResult(List.of(),statuses.get(i),codes.get(i),0,i==3?"json-parse-error":"synthetic-private-error",0)).when(brave).searchWithMeta(anyString(),eq(3));
            when(gateway.expandSearchQueryOnce(anyString())).thenReturn(Mono.just(expansion("unnecessary expanded query","")));
            var result=boundedProvider(naver,brave,gateway).searchWithTrace("synthetic original query",3);
            assertEquals("BOUNDED:"+reasons.get(i),result.trace().steps.get(0).query);
            verify(gateway,never()).expandSearchQueryOnce(anyString());verify(brave,times(1)).searchWithMeta(anyString(),eq(3));
        }
    }

    @Test
    void completedCacheHitAvoidsOutboundMetadataAndFallbackCalls() {
        NaverSearchService naver=usableNaver();BraveSearchService brave=usableBrave();
        GeminiGateway gateway=mock(GeminiGateway.class);
        when(brave.searchCacheOnly("cached subject",3)).thenReturn(List.of("cached result"));
        assertEquals(List.of("cached result"),boundedProvider(naver,brave,gateway).search("cached subject",3));
        verify(brave,times(1)).searchCacheOnly("cached subject",3);
        verify(brave,never()).searchWithMeta(anyString(),org.mockito.ArgumentMatchers.anyInt());
        verify(naver,never()).searchWithTraceSync(anyString(), org.mockito.ArgumentMatchers.anyInt(), org.mockito.ArgumentMatchers.any(java.time.Duration.class));
        verify(gateway,never()).expandSearchQueryOnce(anyString());
    }
    @Test void postRagSupplementNeverRepeatsNaverOrBrave(){
        TraceStore.put("conversate.web.singleCycle",true);
        var naver=usableNaver();var brave=usableBrave();var gateway=mock(GeminiGateway.class);
        when(naver.searchSnippetsSync(anyString(),eq(3))).thenReturn(List.of("서울 지하철 첫 안내","서울 지하철 둘째 안내","서울 지하철 셋째 안내"));
        when(brave.search(anyString(),eq(3))).thenReturn(List.of("서울 지하철 추가 근거"));
        var provider=boundedProvider(naver,brave,gateway);
        provider.search("서울 지하철",3);verify(brave,never()).searchWithMeta(anyString(),org.mockito.ArgumentMatchers.anyInt());
        TraceStore.put("conversate.web.ragSupplement",true);
        assertEquals(List.of("서울 지하철 추가 근거"),provider.search("서울 지하철",3));
        assertEquals(List.of(),provider.search("서울 지하철",3));
        verify(naver,times(1)).searchWithTraceSync(anyString(), eq(3), org.mockito.ArgumentMatchers.any(java.time.Duration.class));verify(brave,times(1)).searchWithMeta(anyString(),eq(3));
        verify(gateway,never()).expandSearchQueryOnce(anyString());
        assertEquals("rag_evidence_insufficient",((java.util.Map<?,?>)TraceStore.get("conversate.search.BRAVE")).get("fallbackReason"));
    }
    @Test void postRagSupplementRejectsMissingOrChangedInitialQueryAndPrivacyBlock(){
        TraceStore.put("conversate.web.singleCycle",true);TraceStore.put("conversate.web.ragSupplement",true);
        var naver=usableNaver();var brave=usableBrave();var provider=boundedProvider(naver,brave,null);
        assertEquals(List.of(),provider.search("서울 지하철",3));
        TraceStore.context().remove("conversate.web.ragSupplement");
        when(naver.searchSnippetsSync(anyString(),eq(3))).thenReturn(List.of("서울 지하철 안내1","서울 지하철 안내2"));
        provider.search("서울 지하철",3);TraceStore.put("conversate.web.ragSupplement",true);
        assertEquals(List.of(),provider.search("다른 질문",3));
        ReflectionTestUtils.setField(provider,"blockWebSearch",true);
        assertEquals(List.of(),provider.search("서울 지하철",3));
        verify(naver,times(1)).searchWithTraceSync(anyString(), eq(3), org.mockito.ArgumentMatchers.any(java.time.Duration.class));verify(brave,never()).searchWithMeta(anyString(),org.mockito.ArgumentMatchers.anyInt());
    }
    @Test void postRagBraveFailuresAndCacheHitsAreTerminal(){
        for(String mode:List.of("cache","disabled","quota","timeout","error","zero")){
            TraceStore.clear();TraceStore.put("conversate.web.singleCycle",true);
            var naver=usableNaver();var brave=usableBrave();var gateway=mock(GeminiGateway.class);
            when(naver.searchSnippetsSync(anyString(),eq(3))).thenReturn(List.of("서울 지하철 안내1","서울 지하철 안내2"));
            var provider=boundedProvider(naver,brave,gateway);provider.search("서울 지하철",3);
            String expectedFailure=switch(mode){case "disabled"->"AUTH_OR_CONFIG";case "quota"->"RATE_LIMIT";case "timeout"->"TIMEOUT_OR_BUDGET";case "error"->"PROVIDER_ERROR";case "zero"->"TRUE_ZERO";default->"NONE";};
            if(mode.equals("cache"))when(brave.searchCacheOnly("서울 지하철",3)).thenReturn(List.of("캐시된 추가 자료"));
            else if(mode.equals("disabled"))when(brave.isEnabled()).thenReturn(false);
            else {
                int status=switch(mode){case "quota"->429;case "timeout"->504;case "error"->500;default->200;};
                var state=mode.equals("quota")?com.example.lms.service.web.BraveSearchResult.Status.HTTP_429:
                        mode.equals("zero")?com.example.lms.service.web.BraveSearchResult.Status.OK:com.example.lms.service.web.BraveSearchResult.Status.HTTP_ERROR;
                org.mockito.Mockito.doReturn(new com.example.lms.service.web.BraveSearchResult(List.of(),state,status,0,"synthetic",0))
                        .when(brave).searchWithMeta("서울 지하철",3);
            }
            TraceStore.put("conversate.web.ragSupplement",true);var result=provider.search("서울 지하철",3);
            assertEquals(mode.equals("cache")?List.of("캐시된 추가 자료"):List.of(),result);
            assertEquals(List.of(),provider.search("서울 지하철",3));
            var receipt=(java.util.Map<?,?>)TraceStore.get("conversate.search.BRAVE");
            assertEquals(expectedFailure,receipt.get("failureReason"));
            assertEquals(mode.equals("cache")||mode.equals("disabled")?0:1,receipt.get("requestCount"));
            verify(naver,times(1)).searchWithTraceSync(anyString(), eq(3), org.mockito.ArgumentMatchers.any(java.time.Duration.class));verify(gateway,never()).expandSearchQueryOnce(anyString());
        }
    }
    @AfterEach
    void clearTrace() {
        TraceStore.clear();
        GuardContextHolder.clear();
    }

    @Test
    void braveHitStopsBeforeNaverLocalRewriteAndGemini() {
        NaverSearchService naver = usableNaver();
        BraveSearchService brave = usableBrave();
        GeminiGateway gateway = mock(GeminiGateway.class);
        when(brave.search(anyString(), eq(5))).thenReturn(List.of("brave-hit"));
        HybridWebSearchProvider provider = boundedProvider(naver, brave, gateway);

        assertEquals(List.of("brave-hit"), provider.search("bounded search query", 5));

        verify(brave, times(1)).search("bounded search query", 5);
        verify(naver, never()).searchSnippetsSync(anyString(), eq(5));
        verify(gateway, never()).expandSearchQueryOnce(anyString());
    }

    @Test
    void emptyInitialCycleUsesOneGeminiExpansionAndExactlyOneResearchCycle() {
        NaverSearchService naver = usableNaver();
        BraveSearchService brave = usableBrave();
        GeminiGateway gateway = mock(GeminiGateway.class);
        String original = "What are the verified official release date details for Alpha Product";
        String expanded = original + " documentation";
        when(brave.search(anyString(), eq(5))).thenReturn(List.of(), List.of());
        when(naver.searchSnippetsSync(anyString(), eq(5)))
                .thenReturn(List.of(), List.of("naver-research-hit"));
        when(gateway.expandSearchQueryOnce(anyString()))
                .thenReturn(Mono.just(expansion(expanded, "")));
        HybridWebSearchProvider provider = boundedProvider(naver, brave, gateway);

        assertEquals(List.of("naver-research-hit"), provider.search(original, 5));

        verify(brave, times(2)).search(anyString(), eq(5));
        verify(brave, times(2)).searchCacheOnly(anyString(), eq(5));
        verify(brave, times(2)).searchWithMeta(anyString(), eq(5));
        verify(naver, times(2)).searchWithTraceSync(anyString(), eq(5), org.mockito.ArgumentMatchers.any(java.time.Duration.class));
        verify(naver, times(2)).searchSnippetsSync(anyString(), eq(5));
        verify(gateway, times(1)).expandSearchQueryOnce(anyString());
        InOrder order = inOrder(brave, naver, gateway);
        order.verify(brave).search(original, 5);
        order.verify(naver).searchSnippetsSync(original, 5);
        order.verify(gateway).expandSearchQueryOnce(anyString());
        order.verify(brave).search(expanded, 5);
        order.verify(naver).searchSnippetsSync(expanded, 5);
    }

    @Test
    void disabledOrBlankGeminiExpansionDoesNotResearch() {
        NaverSearchService naver = usableNaver();
        BraveSearchService brave = usableBrave();
        GeminiGateway gateway = mock(GeminiGateway.class);
        when(brave.search(anyString(), eq(5))).thenReturn(List.of());
        when(naver.searchSnippetsSync(anyString(), eq(5))).thenReturn(List.of());
        when(gateway.expandSearchQueryOnce(anyString()))
                .thenReturn(Mono.just(expansion("", "purpose-disabled")));
        HybridWebSearchProvider provider = boundedProvider(naver, brave, gateway);

        assertEquals(List.of(), provider.search("empty bounded search query", 5));

        verify(brave, times(1)).search(anyString(), eq(5));
        verify(naver, times(1)).searchSnippetsSync(anyString(), eq(5));
        verify(gateway, times(1)).expandSearchQueryOnce(anyString());
    }

    @Test
    void emptyResearchCycleTerminatesWithoutThirdCycleOrRecursion() {
        NaverSearchService naver = usableNaver();
        BraveSearchService brave = usableBrave();
        GeminiGateway gateway = mock(GeminiGateway.class);
        when(brave.search(anyString(), eq(5))).thenReturn(List.of());
        when(naver.searchSnippetsSync(anyString(), eq(5))).thenReturn(List.of());
        when(gateway.expandSearchQueryOnce(anyString()))
                .thenReturn(Mono.just(expansion("empty bounded search query evidence", "")));
        HybridWebSearchProvider provider = boundedProvider(naver, brave, gateway);

        assertEquals(List.of(), provider.search("empty bounded search query", 5));

        verify(brave, times(2)).search(anyString(), eq(5));
        verify(brave, times(2)).searchCacheOnly(anyString(), eq(5));
        verify(brave, times(2)).searchWithMeta(anyString(), eq(5));
        verify(naver, times(2)).searchWithTraceSync(anyString(), eq(5), org.mockito.ArgumentMatchers.any(java.time.Duration.class));
        verify(naver, times(2)).searchSnippetsSync(anyString(), eq(5));
        verify(gateway, times(1)).expandSearchQueryOnce(anyString());
    }

    @Test
    void traceEntryPointReusesTheSameBoundedProviderBudget() {
        NaverSearchService naver = usableNaver();
        BraveSearchService brave = usableBrave();
        GeminiGateway gateway = mock(GeminiGateway.class);
        when(brave.search(anyString(), eq(4))).thenReturn(List.of());
        when(naver.searchSnippetsSync(anyString(), eq(4))).thenReturn(List.of());
        when(gateway.expandSearchQueryOnce(anyString()))
                .thenReturn(Mono.just(expansion("", "purpose-disabled")));
        HybridWebSearchProvider provider = boundedProvider(naver, brave, gateway);

        NaverSearchService.SearchResult result = provider.searchWithTrace("bounded trace query", 4);

        assertEquals(List.of(), result.snippets());
        assertEquals(3, result.trace().steps.size());
        assertEquals("BOUNDED:purpose-disabled", result.trace().steps.get(0).query);
        assertEquals(0, result.trace().steps.get(0).returned);
        assertEquals(0, result.trace().steps.get(0).afterFilter);
        verify(brave, times(1)).search(anyString(), eq(4));
        verify(naver, times(1)).searchSnippetsSync(anyString(), eq(4));
        verify(gateway, times(1)).expandSearchQueryOnce(anyString());
    }

    @Test
    void boundedTraceDistinguishesEmptyResearchFromExpansionFailure() {
        NaverSearchService naver = usableNaver();
        BraveSearchService brave = usableBrave();
        GeminiGateway gateway = mock(GeminiGateway.class);
        when(brave.search(anyString(), eq(4))).thenReturn(List.of());
        when(naver.searchSnippetsSync(anyString(), eq(4))).thenReturn(List.of());
        when(gateway.expandSearchQueryOnce(anyString()))
                .thenReturn(Mono.just(expansion("synthetic expanded query", "")))
                .thenReturn(Mono.error(new IllegalStateException("synthetic private error")));
        HybridWebSearchProvider provider = boundedProvider(naver, brave, gateway);

        NaverSearchService.SearchResult empty = provider.searchWithTrace("synthetic query", 4);
        NaverSearchService.SearchResult failed = provider.searchWithTrace("synthetic query", 4);

        assertEquals(List.of(), empty.snippets());
        assertEquals(List.of(), failed.snippets());
        assertEquals("BOUNDED:research-empty", empty.trace().steps.get(0).query);
        assertEquals("BOUNDED:gemini-expansion-failed", failed.trace().steps.get(0).query);
        verify(brave, times(3)).search(anyString(), eq(4));
        verify(naver, times(3)).searchSnippetsSync(anyString(), eq(4));
        verify(gateway, times(2)).expandSearchQueryOnce(anyString());
    }

    @Test
    void boundedTraceRedactsQueryAndReportsReturnedResults() {
        NaverSearchService naver = usableNaver();
        BraveSearchService brave = usableBrave();
        when(brave.search(anyString(), eq(4))).thenReturn(List.of("synthetic result"));
        HybridWebSearchProvider provider = boundedProvider(naver, brave, null);
        String query = "synthetic confidential query";

        NaverSearchService.SearchResult result = provider.searchWithTrace(query, 4);

        assertEquals(List.of("synthetic result"), result.snippets());
        assertNotNull(result.trace().queryHash);
        assertFalse(result.trace().queryHash.isBlank());
        assertFalse(result.trace().query.contains(query));
        assertEquals(query.length(), result.trace().queryLength);
        assertEquals("BOUNDED:initial-hit", result.trace().steps.get(0).query);
        assertEquals(1, result.trace().steps.get(0).returned);
        assertEquals(1, result.trace().steps.get(0).afterFilter);
        assertEquals(result.trace().totalMs, result.trace().steps.get(0).tookMs);
    }

    @Test
    void guardedTraceDoesNotReuseThePreviousTerminalReason() {
        NaverSearchService naver = usableNaver();
        BraveSearchService brave = usableBrave();
        when(brave.search(anyString(), eq(4))).thenReturn(List.of("synthetic result"));
        HybridWebSearchProvider provider = boundedProvider(naver, brave, null);
        provider.searchWithTrace("synthetic query", 4);

        assertEquals("BOUNDED:blank-query", provider.searchWithTrace(" ", 4).trace().steps.get(0).query);
        ReflectionTestUtils.setField(provider, "blockWebSearch", true);
        assertEquals("BOUNDED:privacy-blocked", provider.searchWithTrace("synthetic query", 4)
                .trace().steps.get(0).query);
        try {
            Thread.currentThread().interrupt();
            assertNull(provider.searchWithTrace("synthetic query", 4).trace());
        } finally {
            Thread.interrupted();
        }
        verify(brave, times(1)).search(anyString(), eq(4));
        verify(naver, never()).searchSnippetsSync(anyString(), eq(4));
    }

    @Test
    void returnedTraceKeepsFailedBraveBeforeSuccessfulNaver() {
        var naver = usableNaver();
        var brave = usableBrave();
        org.mockito.Mockito.doReturn(new com.example.lms.service.web.BraveSearchResult(List.of(),
                com.example.lms.service.web.BraveSearchResult.Status.EXCEPTION,
                null, 2L, "json-parse-error", 0)).when(brave).searchWithMeta(anyString(), eq(3));
        when(naver.searchSnippetsSync(anyString(), eq(3))).thenReturn(List.of("retained evidence"));

        var result = boundedProvider(naver, brave, null).searchWithTrace("synthetic confidential subject", 3);

        assertEquals("BOUNDED:initial-hit", result.trace().steps.get(0).query);
        assertEquals(3, result.trace().steps.size());
        assertProviderStep(result.trace().steps.get(1), "BRAVE", "PARSE_ERROR", 1);
        assertProviderStep(result.trace().steps.get(2), "NAVER", "NONE", 1);
        assertTrue(result.trace().steps.get(1).query.contains("terminal=false"));
        assertTrue(result.trace().steps.get(2).query.contains("terminal=true"));
        assertTrue(result.trace().steps.get(2).query.contains("fallback=primary_unavailable_or_empty"));
        assertEquals(1, result.trace().steps.get(2).afterFilter);
        assertEquals("NONE", result.trace().outcomeClass);
        verify(brave, times(1)).searchWithMeta(anyString(), eq(3));
        verify(naver, times(1)).searchWithTraceSync(anyString(), eq(3),
                org.mockito.ArgumentMatchers.any(java.time.Duration.class));
    }

    @Test
    void boundedBraveFirstOverlapsStalledPrimaryWithOneAlternateAttempt() {
        var brave = usableBrave();
        var naver = usableNaver();
        var alternateStarted = new java.util.concurrent.CountDownLatch(1);
        var alternateOverlapped = new java.util.concurrent.atomic.AtomicBoolean();
        org.mockito.Mockito.doAnswer(call -> {
            alternateOverlapped.set(alternateStarted.await(1_400, java.util.concurrent.TimeUnit.MILLISECONDS));
            return new com.example.lms.service.web.BraveSearchResult(List.of(),
                    com.example.lms.service.web.BraveSearchResult.Status.EXCEPTION,
                    null, 0L, "timeout", 0);
        }).when(brave).searchWithMeta(anyString(), eq(3));
        var failure = new NaverSearchService.SearchTrace();
        ReflectionTestUtils.setField(failure, "outcomeClass", "TIMEOUT_OR_BUDGET");
        org.mockito.Mockito.doAnswer(call -> {
            alternateStarted.countDown();
            return new NaverSearchService.SearchResult(List.of(), failure);
        }).when(naver).searchWithTraceSync(anyString(), eq(3), any(Duration.class));

        var result = boundedProvider(naver, brave, null).searchWithTrace("synthetic stalled lookup", 3);

        assertTrue(alternateOverlapped.get());
        assertEquals(List.of(), result.snippets());
        assertEquals("TIMEOUT_OR_BUDGET", result.trace().outcomeClass);
        assertEquals(3, result.trace().steps.size());
        assertProviderStep(result.trace().steps.get(1), "BRAVE", "TIMEOUT_OR_BUDGET", 1);
        assertProviderStep(result.trace().steps.get(2), "NAVER", "TIMEOUT_OR_BUDGET", 1);
        verify(brave, times(1)).searchWithMeta(anyString(), eq(3));
        verify(naver, times(1)).searchWithTraceSync(anyString(), eq(3), any(Duration.class));
    }

    @Test
    void boundedBraveFirstInterruptedWaitDoesNotStartTheAlternate() throws Exception {
        var brave = usableBrave();
        var naver = usableNaver();
        var primaryStarted = new java.util.concurrent.CountDownLatch(1);
        var releasePrimary = new java.util.concurrent.CountDownLatch(1);
        org.mockito.Mockito.doAnswer(call -> {
            primaryStarted.countDown();
            releasePrimary.await(3, java.util.concurrent.TimeUnit.SECONDS);
            return com.example.lms.service.web.BraveSearchResult.ok(List.of(), 0);
        }).when(brave).searchWithMeta(anyString(), eq(3));
        var provider = boundedProvider(naver, brave, null);
        var observed = new java.util.concurrent.FutureTask<>(() -> {
            var result = provider.searchWithTrace("synthetic interrupted lookup", 3);
            assertTrue(Thread.currentThread().isInterrupted());
            assertEquals(List.of(), result.snippets());
            assertEquals("CLIENT_CANCELLED", result.trace().outcomeClass);
            return result;
        });
        var caller = new Thread(observed, "bounded-search-test-caller");
        try {
            caller.start();
            assertTrue(primaryStarted.await(2, java.util.concurrent.TimeUnit.SECONDS));
            caller.interrupt();
            assertProviderStep(observed.get(2, java.util.concurrent.TimeUnit.SECONDS).trace().steps.get(1),
                    "BRAVE", "CLIENT_CANCELLED", 1);
            verify(naver, never()).searchWithTraceSync(anyString(), eq(3), any(Duration.class));
        } finally {
            releasePrimary.countDown();
        }
    }

    @Test
    void returnedBothFailureTraceIsRedactedAndDoesNotExpand() {
        var naver = usableNaver();
        var brave = usableBrave();
        var gateway = mock(GeminiGateway.class);
        org.mockito.Mockito.doThrow(new IllegalStateException("synthetic-private-error-and-key"))
                .when(brave).searchWithMeta(anyString(), eq(3));
        var failure = new NaverSearchService.SearchTrace();
        ReflectionTestUtils.setField(failure, "outcomeClass", "PARSE_ERROR");
        org.mockito.Mockito.doReturn(new NaverSearchService.SearchResult(List.of(), failure))
                .when(naver).searchWithTraceSync(anyString(), eq(3),
                        org.mockito.ArgumentMatchers.any(java.time.Duration.class));

        var result = boundedProvider(naver, brave, gateway).searchWithTrace("synthetic-confidential-query", 3);

        assertEquals(List.of(), result.snippets());
        assertEquals("BOUNDED:PROVIDER_ERROR", result.trace().steps.get(0).query);
        assertEquals(3, result.trace().steps.size());
        assertProviderStep(result.trace().steps.get(1), "BRAVE", "PROVIDER_ERROR", 1);
        assertProviderStep(result.trace().steps.get(2), "NAVER", "PARSE_ERROR", 1);
        for (var step : result.trace().steps) {
            assertFalse(step.query.contains("private"));
            assertFalse(step.query.contains("confidential"));
            assertFalse(step.query.contains("key"));
        }
        assertEquals("PROVIDER_ERROR", result.trace().outcomeClass);
        verify(gateway, never()).expandSearchQueryOnce(anyString());
    }

    @Test
    void returnedCacheAndDisabledStepsDoNotClaimProviderMethodCalls() {
        var naver = usableNaver();
        var brave = usableBrave();
        when(brave.searchCacheOnly("cached synthetic subject", 3)).thenReturn(List.of("cached evidence"));
        var provider = boundedProvider(naver, brave, null);
        var cached = provider.searchWithTrace("cached synthetic subject", 3);
        assertEquals(2, cached.trace().steps.size());
        assertProviderStep(cached.trace().steps.get(1), "BRAVE", "NONE", 0);
        assertTrue(cached.trace().steps.get(1).query.contains("cache=HIT"));
        verify(brave, never()).searchWithMeta(anyString(), eq(3));
        verify(naver, never()).searchWithTraceSync(anyString(), eq(3),
                org.mockito.ArgumentMatchers.any(java.time.Duration.class));

        when(brave.isEnabled()).thenReturn(false);
        when(naver.searchSnippetsSync(anyString(), eq(3))).thenReturn(List.of("retained evidence"));
        var disabled = provider.searchWithTrace("disabled synthetic subject", 3);
        assertEquals(3, disabled.trace().steps.size());
        assertProviderStep(disabled.trace().steps.get(1), "BRAVE", "AUTH_OR_CONFIG", 0);
        assertProviderStep(disabled.trace().steps.get(2), "NAVER", "NONE", 1);
        assertFalse(disabled.trace().steps.get(1).query.contains("cache=HIT"));
    }

    @Test
    void concurrentTraceEntriesFilterActualExecutionAndRestoreSharedParent() throws Exception {
        var parent = new java.util.concurrent.ConcurrentHashMap<String, Object>();
        parent.put("searchExecutionId", "hash:eeeeeeeeeeee");
        parent.put("web.brave.attempt.runs", List.of(java.util.Map.of(
                "searchExecutionId", "hash:dddddddddddd", "receiptKind", "hybrid_provider_search_method",
                "provider", "BRAVE", "failureReason", "OLD_PRIVATE_REASON")));
        var naver = usableNaver();
        var brave = usableBrave();
        var barrier = new java.util.concurrent.CyclicBarrier(2);
        var dispatchIds = new java.util.concurrent.ConcurrentHashMap<String, String>();
        org.mockito.Mockito.doAnswer(call -> {
            String query = call.getArgument(0);
            dispatchIds.put(query, String.valueOf(TraceStore.get("searchExecutionId")));
            barrier.await(5, java.util.concurrent.TimeUnit.SECONDS);
            return query.startsWith("cached") ? List.of("cached evidence") : List.of();
        }).when(brave).searchCacheOnly(anyString(), eq(3));
        org.mockito.Mockito.doReturn(new com.example.lms.service.web.BraveSearchResult(List.of(),
                com.example.lms.service.web.BraveSearchResult.Status.EXCEPTION,
                null, 0L, "json-parse-error", 0)).when(brave).searchWithMeta(anyString(), eq(3));
        when(naver.searchSnippetsSync(anyString(), eq(3))).thenReturn(List.of("retained evidence"));
        var provider = boundedProvider(naver, brave, null);
        var executor = java.util.concurrent.Executors.newFixedThreadPool(2);
        try {
            var recoveredFuture = executor.submit(() -> tracedWithParent(provider, "failed synthetic subject", parent));
            var cachedFuture = executor.submit(() -> tracedWithParent(provider, "cached synthetic subject", parent));
            var recovered = recoveredFuture.get(10, java.util.concurrent.TimeUnit.SECONDS);
            var cached = cachedFuture.get(10, java.util.concurrent.TimeUnit.SECONDS);
            assertEquals(3, recovered.trace().steps.size());
            assertEquals(2, cached.trace().steps.size());
            assertNotEquals(dispatchIds.get("failed synthetic subject"), dispatchIds.get("cached synthetic subject"));
            for (var result : List.of(recovered, cached)) {
                String ownId = result == recovered ? dispatchIds.get("failed synthetic subject") : dispatchIds.get("cached synthetic subject");
                for (var step : result.trace().steps.subList(1, result.trace().steps.size())) {
                    assertTrue(step.query.contains("execution=" + ownId));
                    assertFalse(step.query.contains("dddddddddddd"));
                    assertFalse(step.query.contains("PRIVATE"));
                }
            }
            assertProviderStep(cached.trace().steps.get(1), "BRAVE", "NONE", 0);
            verify(brave, times(1)).searchWithMeta(eq("failed synthetic subject"), eq(3));
            verify(brave, never()).searchWithMeta(eq("cached synthetic subject"), eq(3));
            assertEquals("hash:eeeeeeeeeeee", parent.get("searchExecutionId"));
        } finally {
            executor.shutdownNow();
        }
    }

    @Test
    void concurrentReturnedSummaryUsesItsOwnTerminalOutcome() throws Exception {
        var failureMarked = new java.util.concurrent.CountDownLatch(1);
        var cachedFinished = new java.util.concurrent.CountDownLatch(1);
        var failedThread = new java.util.concurrent.atomic.AtomicReference<Thread>();
        var parent = new java.util.concurrent.ConcurrentHashMap<String, Object>() {
            @Override public Object put(String key, Object value) {
                Object previous = super.put(key, value);
                if ("web.boundedRoute.completed".equals(key) && Boolean.TRUE.equals(value)
                        && Thread.currentThread() == failedThread.get()) {
                    failureMarked.countDown();
                    try { assertTrue(cachedFinished.await(5, java.util.concurrent.TimeUnit.SECONDS)); }
                    catch (InterruptedException interrupted) { Thread.currentThread().interrupt(); throw new IllegalStateException(interrupted); }
                }
                return previous;
            }
        };
        parent.put("searchExecutionId", "hash:eeeeeeeeeeee");
        var naver = usableNaver();
        var brave = usableBrave();
        org.mockito.Mockito.doAnswer(call -> {
            String query = call.getArgument(0);
            if (!query.startsWith("cached")) return List.of();
            assertTrue(failureMarked.await(5, java.util.concurrent.TimeUnit.SECONDS));
            return List.of("cached evidence");
        }).when(brave).searchCacheOnly(anyString(), eq(3));
        org.mockito.Mockito.doReturn(new com.example.lms.service.web.BraveSearchResult(List.of(),
                com.example.lms.service.web.BraveSearchResult.Status.EXCEPTION,
                null, 0L, "json-parse-error", 0)).when(brave).searchWithMeta(anyString(), eq(3));
        var failure = new NaverSearchService.SearchTrace();
        ReflectionTestUtils.setField(failure, "outcomeClass", "PARSE_ERROR");
        org.mockito.Mockito.doReturn(new NaverSearchService.SearchResult(List.of(), failure))
                .when(naver).searchWithTraceSync(anyString(), eq(3),
                        org.mockito.ArgumentMatchers.any(java.time.Duration.class));
        var provider = boundedProvider(naver, brave, null);
        var executor = java.util.concurrent.Executors.newFixedThreadPool(2);
        try {
            var failed = executor.submit(() -> {
                failedThread.set(Thread.currentThread());
                return tracedWithParent(provider, "failed synthetic subject", parent);
            });
            var cached = executor.submit(() -> {
                try { return tracedWithParent(provider, "cached synthetic subject", parent); }
                finally { cachedFinished.countDown(); }
            });
            var failedResult = failed.get(10, java.util.concurrent.TimeUnit.SECONDS);
            var cachedResult = cached.get(10, java.util.concurrent.TimeUnit.SECONDS);
            assertEquals("BOUNDED:PARSE_ERROR", failedResult.trace().steps.get(0).query);
            assertEquals("PARSE_ERROR", failedResult.trace().outcomeClass);
            assertEquals("BOUNDED:initial-hit", cachedResult.trace().steps.get(0).query);
            assertEquals("NONE", cachedResult.trace().outcomeClass);
        } finally {
            executor.shutdownNow();
        }
    }

    @Test
    void returnedConversateTraceKeepsSchemaFailureBeforeCachedAlternate() {
        TraceStore.put("conversate.web.singleCycle", true);
        var naver = usableNaver();
        var brave = usableBrave();
        var failure = new NaverSearchService.SearchTrace();
        ReflectionTestUtils.setField(failure, "outcomeClass", "PARSE_ERROR");
        org.mockito.Mockito.doReturn(new NaverSearchService.SearchResult(List.of(), failure))
                .when(naver).searchWithTraceSync(anyString(), eq(3),
                        org.mockito.ArgumentMatchers.any(java.time.Duration.class));
        when(brave.searchCacheOnly("cached synthetic subject", 3)).thenReturn(List.of("cached evidence"));
        var result = boundedProvider(naver, brave, null).searchWithTrace("cached synthetic subject", 3);
        assertEquals(3, result.trace().steps.size());
        assertEquals("BOUNDED:initial-hit", result.trace().steps.get(0).query);
        assertProviderStep(result.trace().steps.get(1), "NAVER", "PARSE_ERROR", 1);
        assertProviderStep(result.trace().steps.get(2), "BRAVE", "NONE", 0);
        assertTrue(result.trace().steps.get(2).query.contains("cache=HIT"));
        assertTrue(result.trace().steps.get(2).query.contains("fallback=provider_failure"));
        verify(brave, never()).searchWithMeta(anyString(), eq(3));
    }

    @Test
    void providerRateLimitAtAnswerReserveKeepsTheProviderOutcome() throws Exception {
        var clock = new java.util.concurrent.atomic.AtomicLong();
        var constructor = com.abandonware.ai.addons.budget.TimeBudget.class
                .getDeclaredConstructor(long.class, java.util.function.LongSupplier.class);
        constructor.setAccessible(true);
        var parent = constructor.newInstance(2_200L, (java.util.function.LongSupplier) clock::get);
        var brave = usableBrave();
        var gateway = mock(GeminiGateway.class);
        org.mockito.Mockito.doAnswer(call -> {
            clock.set(java.util.concurrent.TimeUnit.MILLISECONDS.toNanos(1_000L));
            return new com.example.lms.service.web.BraveSearchResult(List.of(),
                    com.example.lms.service.web.BraveSearchResult.Status.HTTP_429,
                    429, 1_000L, "fixture", 0);
        }).when(brave).searchWithMeta(anyString(), eq(3));
        com.abandonware.ai.addons.budget.TimeBudgetContext.set(parent);
        TraceStore.putInternal("web.answerReserveMs", 1_200L);
        try {
            var result = boundedProvider(null, brave, gateway).searchWithTrace("synthetic subject", 3);
            assertEquals(List.of(), result.snippets());
            assertEquals("BOUNDED:RATE_LIMIT", result.trace().steps.get(0).query);
            assertProviderStep(result.trace().steps.get(1), "BRAVE", "RATE_LIMIT", 1);
            assertEquals("RATE_LIMIT", result.trace().outcomeClass);
            verify(brave, times(1)).searchWithMeta(anyString(), eq(3));
            verify(gateway, never()).expandSearchQueryOnce(anyString());
        } finally {
            com.abandonware.ai.addons.budget.TimeBudgetContext.clear();
        }
    }

    @Test
    void traceEntryKeepsTheOriginalAnswerReserveAndRestoresBudget() throws Exception {
        var clock = new java.util.concurrent.atomic.AtomicLong();
        var constructor = com.abandonware.ai.addons.budget.TimeBudget.class
                .getDeclaredConstructor(long.class, java.util.function.LongSupplier.class);
        constructor.setAccessible(true);
        var parent = constructor.newInstance(2_200L, (java.util.function.LongSupplier) clock::get);
        var naver = usableNaver();
        var brave = usableBrave();
        org.mockito.Mockito.doAnswer(call -> {
            long allowed = com.abandonware.ai.addons.budget.TimeBudgetContext.get().remainingMillis();
            assertEquals(750L, allowed);
            clock.addAndGet(java.util.concurrent.TimeUnit.MILLISECONDS.toNanos(allowed));
            return com.example.lms.service.web.BraveSearchResult.ok(List.of("retained evidence"), allowed);
        }).when(brave).searchWithMeta(anyString(), eq(3));
        com.abandonware.ai.addons.budget.TimeBudgetContext.set(parent);
        TraceStore.putInternal("web.answerReserveMs", 1_200L);
        try {
            var result = boundedProvider(naver, brave, null).searchWithTrace("synthetic subject", 3);
            assertEquals(List.of("retained evidence"), result.snippets());
            assertEquals(1_450L, parent.remainingMillis());
            org.junit.jupiter.api.Assertions.assertSame(parent,
                    com.abandonware.ai.addons.budget.TimeBudgetContext.get());
            assertEquals(2, result.trace().steps.size());
            assertProviderStep(result.trace().steps.get(1), "BRAVE", "NONE", 1);
            verify(naver, never()).searchWithTraceSync(anyString(), eq(3),
                    org.mockito.ArgumentMatchers.any(java.time.Duration.class));
        } finally {
            com.abandonware.ai.addons.budget.TimeBudgetContext.clear();
        }
    }

    private static NaverSearchService.SearchResult tracedWithParent(HybridWebSearchProvider provider,
            String query, java.util.Map<String, Object> parent) {
        TraceStore.installContext(parent);
        try {
            var result = provider.searchWithTrace(query, 3);
            assertEquals("hash:eeeeeeeeeeee", TraceStore.get("searchExecutionId"));
            return result;
        } finally {
            TraceStore.installContext(new java.util.concurrent.ConcurrentHashMap<>());
        }
    }

    private static void assertProviderStep(NaverSearchService.SearchStep step, String provider,
            String failure, int requests) {
        assertTrue(step.query.startsWith("PROVIDER:" + provider + ":" + failure + ":"), step.query);
        assertTrue(step.query.contains("scope=provider_search_method"), step.query);
        assertTrue(step.query.contains("requests=" + requests), step.query);
        assertTrue(step.tookMs >= 0L);
    }

    private static HybridWebSearchProvider boundedProvider(
            NaverSearchService naver,
            BraveSearchService brave,
            GeminiGateway gateway) {
        HybridWebSearchProvider provider = new HybridWebSearchProvider(naver, brave);
        ReflectionTestUtils.setField(provider, "boundedFallbackEnabled", true);
        ReflectionTestUtils.setField(provider, "geminiGateway", gateway);
        return provider;
    }

    private static BraveSearchService usableBrave() {
        BraveSearchService brave = mock(BraveSearchService.class);
        when(brave.isEnabled()).thenReturn(true);
        when(brave.isCoolingDown()).thenReturn(false);
        // The existing list fixtures also supply the richer outcome consumed by the bounded path.
        when(brave.searchWithMeta(anyString(),org.mockito.ArgumentMatchers.anyInt())).thenAnswer(call->
                com.example.lms.service.web.BraveSearchResult.ok(brave.search(call.getArgument(0),call.getArgument(1)),0));
        return brave;
    }

    private static NaverSearchService usableNaver() {
        NaverSearchService naver = mock(NaverSearchService.class);
        when(naver.isEnabled()).thenReturn(true);
        when(naver.searchWithTraceSync(anyString(), org.mockito.ArgumentMatchers.anyInt(), org.mockito.ArgumentMatchers.any(java.time.Duration.class))).thenAnswer(call->{
            List<String> snippets=naver.searchSnippetsSync(call.getArgument(0),call.getArgument(1));
            var trace=new NaverSearchService.SearchTrace();
            ReflectionTestUtils.setField(trace,"outcomeClass",snippets.isEmpty()?"TRUE_ZERO":"NONE");
            return new NaverSearchService.SearchResult(snippets,trace);
        });
        return naver;
    }

    @Test
    void expansionCannotDropOriginalSubjectDateSourceOrExclusion(){
        var brave=usableBrave();var naver=usableNaver();var gateway=mock(GeminiGateway.class);
        when(brave.search(anyString(),eq(3))).thenReturn(List.of());
        when(naver.searchSnippetsSync(anyString(),eq(3))).thenReturn(List.of());
        when(gateway.expandSearchQueryOnce(anyString())).thenReturn(Mono.just(expansion("Beta Product official sources","")));
        String original="Alpha Product after:2026-09-01 site:example.org -rumor";
        var result=boundedProvider(naver,brave,gateway).searchWithTrace(original,3);
        assertEquals("BOUNDED:query-constraints-changed",result.trace().steps.get(0).query);
        verify(gateway).expandSearchQueryOnce(original);
        verify(brave,times(1)).search(anyString(),eq(3));verify(naver,times(1)).searchSnippetsSync(anyString(),eq(3));
    }

    private static GeminiGateway.SearchExpansion expansion(String query, String fallbackReason) {
        return new GeminiGateway.SearchExpansion(query, new GeminiGateway.ProviderStatus(
                "gemini",
                "search-expansion",
                "gemini-2.5-flash-test",
                fallbackReason == null || fallbackReason.isBlank(),
                true,
                1,
                200,
                1L,
                false,
                "allowed",
                fallbackReason == null ? "" : fallbackReason,
                ""));
    }

    @Test
    void searchBraveFirstDoesNotLogAllProvidersFailedWhenPrimaryHitsReturn() {
        TraceStore.clear();
        TraceStore.putInternal("web.publicAdaptive", true);
        var brave = usableBrave();
        var naver = usableNaver();
        String query = "Compare OpenJDK JEP 444 and JEP 436 virtual threads. Cite the official documents.";
        String hit = "OpenJDK JEP 444\nURL: https://openjdk.org/jeps/444";
        when(brave.search(query, 3)).thenReturn(List.of(hit));
        when(naver.searchSnippetsSync(anyString(), eq(3),
                org.mockito.ArgumentMatchers.any(java.time.Duration.class)))
                .thenThrow(new RuntimeException("naver timeout"));

        HybridWebSearchProvider provider = new HybridWebSearchProvider(naver, brave);
        ReflectionTestUtils.setField(provider, "primary", "BRAVE");

        var logger = (ch.qos.logback.classic.Logger) org.slf4j.LoggerFactory.getLogger(HybridWebSearchProvider.class);
        var appender = new ch.qos.logback.core.read.ListAppender<ch.qos.logback.classic.spi.ILoggingEvent>();
        appender.start();
        logger.addAppender(appender);
        try {
            List<String> results = provider.search(query, 3);
            assertEquals(List.of(hit), results);
            assertFalse(appender.list.stream()
                    .anyMatch(ev -> ev.getFormattedMessage().contains("All search providers failed")));
            assertTrue(appender.list.stream()
                    .anyMatch(ev -> ev.getFormattedMessage().contains("returning primary hits count=1")));
        } finally {
            logger.detachAppender(appender);
            TraceStore.clear();
        }
    }
}
