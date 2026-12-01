package com.example.lms.api;

import com.example.lms.domain.ChatSession;
import com.example.lms.dto.ChatRequestDto;
import com.example.lms.gptsearch.dto.SearchMode;
import com.example.lms.search.TraceStore;
import com.example.lms.search.provider.WebSearchProvider;
import com.example.lms.service.ChatHistoryService;
import com.example.lms.service.ChatResult;
import com.example.lms.service.ChatService;
import com.example.lms.service.NaverSearchService;
import com.example.lms.service.SettingsService;
import com.example.lms.service.chat.ChatRunRegistry;
import com.example.lms.service.guard.GuardContextHolder;
import com.example.lms.web.ClientOwnerKeyResolver;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.Test;
import org.springframework.http.HttpStatus;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.test.util.ReflectionTestUtils;

import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.function.Function;
import java.util.stream.IntStream;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyInt;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.inOrder;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

class ChatApiSyncFreshSearchFloorTest {
    private static final String QUERY = "Atlas Telescope Specifications";
    private static final int PREFETCH_TOP_K = 3;

    @Test
    void scopeChangeElevatesFreshSearchAndItsTrace() {
        assertFreshSearch(4, QUERY, 4, "filter_scope_mismatch");
    }

    @Test
    void freshSearchCapsTheCitationFloorAtTen() {
        assertFreshSearch(15, QUERY, 10, "filter_scope_mismatch");
    }

    @Test
    void freshSearchRetainsTopKWhenTheCitationFloorIsLower() {
        assertFreshSearch(2, QUERY, PREFETCH_TOP_K, "filter_scope_mismatch");
    }

    @Test
    void queryChangeRetainsTopKWhenTheCitationFloorIsNull() {
        assertFreshSearch(null, "Atlas Telescope Assembly Instructions", PREFETCH_TOP_K, "query_mismatch");
    }

    private static void assertFreshSearch(Integer floor, String retryQuery, int expectedTopK, String mismatchReason) {
        var history = mock(ChatHistoryService.class);
        var chat = mock(ChatService.class);
        var settings = mock(SettingsService.class);
        var search = mock(WebSearchProvider.class);
        var owners = mock(ClientOwnerKeyResolver.class);
        var registry = new ChatRunRegistry();
        ReflectionTestUtils.setField(registry, "replayCapacity", 32);
        ReflectionTestUtils.setField(registry, "ttlSeconds", 60);
        var controller = new ChatApiController(history, chat, null, settings, null, search,
                null, null, null, null, null, null, null, null, null, null,
                new ObjectMapper(), null, registry, owners);
        ReflectionTestUtils.setField(controller, "publicRequestBudgetGuard", mock(PublicRequestBudgetGuard.class));

        when(settings.getAllSettings()).thenReturn(Map.of());
        when(settings.getChatAdminOverrides()).thenReturn(Map.of());
        String owner = "00000000-0000-0000-0000-000000000001";
        when(owners.ownerKey()).thenReturn(owner);
        var session = new ChatSession(QUERY, owner, "ANON");
        session.setId(42L);
        when(history.startNewSession(any(), any(), any(), any(), any())).thenReturn(Optional.of(session));

        var snippets = IntStream.rangeClosed(1, 10)
                .mapToObj(index -> retryQuery + "\nURL: https://example.org/source-" + index)
                .toList();
        var searchTrace = new NaverSearchService.SearchTrace();
        searchTrace.outcomeClass = "NONE";
        when(search.searchWithTrace(eq(QUERY), eq(PREFETCH_TOP_K))).thenReturn(
                new NaverSearchService.SearchResult(snippets.subList(0, PREFETCH_TOP_K), searchTrace));
        when(search.search(eq(retryQuery), anyInt())).thenAnswer(call ->
                snippets.subList(0, Math.min(snippets.size(), call.getArgument(1, Integer.class))));
        when(chat.continueChat(any(ChatRequestDto.class), any())).thenAnswer(call -> {
            GuardContextHolder.getOrDefault().setMinCitations(floor);
            Function<String, List<String>> supplier = call.getArgument(1);
            assertEquals(snippets.subList(0, expectedTopK), supplier.apply(retryQuery));
            assertEquals(PREFETCH_TOP_K, TraceStore.get("chatApi.web.prefetch.sync.topK"));
            assertEquals("fresh_search", TraceStore.get("chatApi.web.prefetch.decision"));
            assertEquals(mismatchReason, TraceStore.get("chatApi.web.prefetch.mismatchReason"));
            assertEquals(expectedTopK, TraceStore.get("chatApi.web.prefetch.sync.retry.topK"));
            assertEquals(expectedTopK, TraceStore.get("chatApi.web.prefetch.sync.retry.snippetCount"));
            return ChatResult.of("fixture answer", "fixture-model", false);
        });

        var dto = ChatRequestDto.builder().message(QUERY).useWebSearch(true).useRag(false)
                .searchMode(SearchMode.FORCE_LIGHT).webTopK(PREFETCH_TOP_K).build();
        try {
            var request = new MockHttpServletRequest("POST", "/api/chat/sync");
            assertEquals(HttpStatus.OK, controller.chatSync(dto, null, request).getStatusCode());
            var ordered = inOrder(search);
            ordered.verify(search).searchWithTrace(QUERY, PREFETCH_TOP_K);
            ordered.verify(search).search(retryQuery, expectedTopK);
            ordered.verifyNoMoreInteractions();
        } finally {
            ReflectionTestUtils.invokeMethod(registry, "shutdown");
        }
    }
}
