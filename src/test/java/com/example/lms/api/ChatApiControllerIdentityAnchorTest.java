package com.example.lms.api;

import com.example.lms.domain.enums.AnswerMode;
import com.example.lms.dto.ChatRequestDto;
import com.example.lms.gptsearch.dto.SearchMode;
import com.example.lms.search.TraceStore;
import com.example.lms.search.provider.WebSearchProvider;
import com.example.lms.service.NaverSearchService;
import com.example.lms.service.SettingsService;
import com.example.lms.web.ClientOwnerKeyResolver;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;

import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

class ChatApiControllerIdentityAnchorTest {

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @Test
    void namedEntityLookupPopulatesInternalIdentityAnchorWithoutExposingInPublicTrace() {
        for (String[] pair : List.of(
                new String[]{"Hebi가 뭐냐?", "Hebi"},
                new String[]{"헤비가 누구야?", "헤비"},
                new String[]{"3M이 뭐냐?", "3M"})) {
            TraceStore.clear();
            String rewritten = ChatApiController.providerSearchQuery(pair[0]);
            assertEquals(pair[1] + " 소개", rewritten);
            assertEquals(Boolean.TRUE, TraceStore.get("chat.search.providerQuery.identityLookup"));
            assertEquals(pair[1], TraceStore.get("web.publicLight.identityAnchor"));
            assertFalse(TraceStore.getAll().containsKey("web.publicLight.identityAnchor"));
        }
    }

    @Test
    void timelessConceptsDoNotTriggerIdentityLookupAndClearPriorAnchor() {
        ChatApiController.providerSearchQuery("Hebi가 뭐냐?");
        assertEquals("Hebi", TraceStore.get("web.publicLight.identityAnchor"));

        for (String conceptQuery : List.of(
                "Heap이 뭐야?",
                "heap이 뭐야?",
                "재귀함수가 뭐야?",
                "TCP가 뭐냐?")) {
            String rewritten = ChatApiController.providerSearchQuery(conceptQuery);
            assertEquals(conceptQuery, rewritten, conceptQuery);
            assertNull(TraceStore.get("chat.search.providerQuery.identityLookup"), conceptQuery);
            assertNull(TraceStore.get("web.publicLight.identityAnchor"), conceptQuery);

            var request = ChatRequestDto.builder().message(conceptQuery).searchMode(SearchMode.AUTO).build();
            request.setUseWebSearch(true);
            assertFalse(ChatApiController.prefersAutomaticIdentityPlan(
                    request, AnswerMode.ALL_ROUNDER, false, null, null), conceptQuery);
        }
    }

    @Test
    void boundaryFilteringAcceptsProfileWithoutIntroAndRejectsFalsePrefixOrUrlOnly() {
        String genuine = "- <a href=\"https://hebi.co.kr\">Hebi 공식 사이트</a>: Hebi는 버추얼 아티스트 보컬리스트이다.";
        String falsePrefix = "- <a href=\"https://example.org/bird\">Hebibird</a>: Hebibird 상품 소개 페이지";
        String urlOnly = "- <a href=\"https://example.org/hebi\">무관한 문서</a>: 전혀 다른 내용만 포함되어 있음";

        List<String> filtered = ChatApiController.prioritizeDomainEvidenceSnippets(
                "Hebi가 뭐냐?", List.of(genuine, falsePrefix, urlOnly));
        assertEquals(List.of(genuine), filtered);
        assertEquals(1, TraceStore.get("chat.search.providerQuery.identityBoundaryMatches"));

        List<String> ordinary = ChatApiController.prioritizeDomainEvidenceSnippets(
                "자기소개 예시", List.of("자기소개 예시 템플릿", "면접 자기소개 예시"));
        assertEquals(2, ordinary.size());
    }

    @Test
    void bareAnchorFallbackRunsOnceOnHealthyEmptyAndBlocksRateLimitAuthAndTimeout() {
        TraceStore.append("web.naver.filter.runs", Map.of("provider", "NAVER", "failureReason", "FILTER_ZERO"));
        assertEquals("Hebi", ChatApiController.domainEvidenceFallbackSearchQuery("Hebi가 뭐냐?", "Hebi 소개", List.of()));
        assertEquals(Boolean.TRUE, TraceStore.get("chat.search.providerQuery.identityBareFallback"));

        for (String terminalFailure : List.of("RATE_LIMIT", "AUTH_OR_CONFIG", "TIMEOUT_OR_BUDGET", "BREAKER_OR_COOLDOWN")) {
            TraceStore.clear();
            TraceStore.append("web.brave.attempt.runs", Map.of("provider", "BRAVE", "failureReason", terminalFailure));
            assertNull(ChatApiController.domainEvidenceFallbackSearchQuery("Hebi가 뭐냐?", "Hebi 소개", List.of()),
                    terminalFailure);
        }

        TraceStore.clear();
        TraceStore.put("chat.search.light.reason", "timeout-budget-exhausted");
        assertNull(ChatApiController.domainEvidenceFallbackSearchQuery("Hebi가 뭐냐?", "Hebi 소개", List.of()));
    }

    @Test
    void bareAnchorFallbackVetoesMixedTerminalOutcomesAndLegacyAuthState() {
        TraceStore.append("web.naver.filter.runs", Map.of("provider", "NAVER", "failureReason", "NONE"));
        TraceStore.append("web.brave.attempt.runs", Map.of("provider", "BRAVE", "failureReason", "RATE_LIMIT"));
        assertNull(ChatApiController.domainEvidenceFallbackSearchQuery("Hebi가 뭐냐?", "Hebi 소개", List.of()));

        TraceStore.clear();
        TraceStore.append("web.brave.attempt.runs", Map.of("provider", "BRAVE", "failureReason", "FILTER_ZERO"));
        TraceStore.append("web.brave.attempt.runs", Map.of("provider", "BRAVE", "failureReason", "AUTH_OR_CONFIG"));
        assertNull(ChatApiController.domainEvidenceFallbackSearchQuery("Hebi가 뭐냐?", "Hebi 소개", List.of()));

        TraceStore.clear();
        TraceStore.append("web.naver.filter.runs", Map.of("provider", "NAVER", "failureReason", "FILTER_ZERO"));
        TraceStore.put("chat.subsystem.legacyWebState", "AUTH_OR_QUOTA_LIMITED");
        assertNull(ChatApiController.domainEvidenceFallbackSearchQuery("Hebi가 뭐냐?", "Hebi 소개", List.of()));
    }

    @Test
    void searchPrefetchAlwaysClearsIdentityAnchorEvenWhenPublicSearchIsFalse() {
        var settings = mock(SettingsService.class);
        when(settings.getAllSettings()).thenReturn(Map.of());
        var webProvider = mock(WebSearchProvider.class);
        var expected = new NaverSearchService.SearchResult(List.of(), null);
        when(webProvider.searchWithTrace("일반 질문", 5)).thenReturn(expected);
        var controller = new ChatApiController(null, null, null, settings, null,
                webProvider, null, null, null, null, null, null, null, null, null, null,
                new ObjectMapper(), null, null, mock(ClientOwnerKeyResolver.class));

        TraceStore.putInternal("web.publicLight.identityAnchor", "Hebi");
        assertEquals("Hebi", TraceStore.get("web.publicLight.identityAnchor"));
        var actual = controller.searchPrefetch("일반 질문", 5, false, false);
        assertEquals(expected, actual);
        assertNull(TraceStore.get("web.publicLight.identityAnchor"));
    }
}
