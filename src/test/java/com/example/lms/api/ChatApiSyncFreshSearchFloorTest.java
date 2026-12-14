package com.example.lms.api;

import com.example.lms.domain.ChatSession;
import com.example.lms.domain.enums.ExecutionMode;
import com.example.lms.dto.ChatRequestDto;
import com.example.lms.gptsearch.dto.SearchMode;
import com.example.lms.search.TraceStore;
import com.example.lms.search.provider.WebSearchProvider;
import com.example.lms.service.AttachmentOwnerIdentity;
import com.example.lms.service.ChatHistoryService;
import com.example.lms.service.ChatResult;
import com.example.lms.service.ChatService;
import com.example.lms.service.ChatWorkflow;
import com.example.lms.service.NaverSearchService;
import com.example.lms.service.SettingsService;
import com.example.lms.service.chat.ChatRunRegistry;
import com.example.lms.service.guard.GuardContextHolder;
import com.example.lms.web.ClientOwnerKeyResolver;
import com.fasterxml.jackson.databind.ObjectMapper;
import dev.langchain4j.data.document.Metadata;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.rag.content.Content;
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
import static org.junit.jupiter.api.Assertions.assertInstanceOf;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyInt;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.inOrder;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;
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

    @Test
    void browserSyncSearchesForAnExplicitlyVerifiedConceptInAutoMode() {
        assertBrowserSearch("What is a recursive function?", true, SearchMode.AUTO, 1);
    }

    @Test
    void browserSyncAnswersAnOrdinaryConceptWithoutWebSearch() {
        assertBrowserSearch("What is a recursive function?", false, SearchMode.AUTO, 0);
    }

    @Test
    void browserSyncKeepsSelfContainedArithmeticDirect() {
        assertBrowserSearch("25000원 + 5000원", false, SearchMode.AUTO, 0);
    }

    @Test
    void browserSyncRespectsSearchOffWithExplicitVerification() {
        assertBrowserSearch("What is a recursive function?", true, SearchMode.OFF, 0);
    }

    @Test
    void syncReusesPriorEvidenceWithoutEagerFallbackSearch() {
        var fixture = new SyncFixture();
        when(fixture.search.searchWithTrace(any(), anyInt()))
                .thenReturn(new NaverSearchService.SearchResult(List.of(), null));
        var evidence = List.of(Content.from(TextSegment.from("OpenAI 공식 가격과 검색 비용 안내",
                        Metadata.from(Map.of("url", "https://developers.openai.com/api/docs/pricing", "kind", "WEB")))),
                Content.from(TextSegment.from("OpenAI pricing includes web search cost details.",
                        Metadata.from(Map.of("url", "https://openai.com/api/pricing/", "kind", "WEB")))));
        when(fixture.chat.continueChat(any(ChatRequestDto.class), any())).thenAnswer(call -> {
            var supplier = assertInstanceOf(ChatWorkflow.WebEvidenceSupplier.class, call.getArgument(1));
            assertTrue(supplier.priorTurnEvidence());
            assertEquals(2, supplier.evidence(call.getArgument(0, ChatRequestDto.class).getMessage()).size());
            return ChatResult.of("second answer", "fixture-model", false);
        });
        try {
            var priorRun = fixture.registry.beginOrJoin(42L).context();
            String ownerHash = AttachmentOwnerIdentity.forAnonymous(SyncFixture.OWNER).hash();
            assertTrue(fixture.registry.priorWebEvidence(priorRun, ownerHash).isEmpty());
            assertTrue(priorRun.bindPersistedUserMessage(41L));
            assertTrue(fixture.registry.stageWebEvidence(priorRun, ownerHash, evidence, false));
            assertTrue(priorRun.markGenerationSucceeded());
            assertTrue(priorRun.tryBeginTranscriptCommit());
            assertTrue(priorRun.markPersisted());
            assertTrue(priorRun.recordFinalEmit("ok", false));
            String priorRunId = ReflectionTestUtils.invokeMethod(priorRun, "runId");
            assertTrue(fixture.registry.acknowledgeFinalDeliveryExact(42L, priorRunId));
            assertTrue(fixture.registry.markDone(priorRun));

            var followup = ChatRequestDto.builder().sessionId(42L).message("앞서 확인한 OpenAI의 공식 가격은?")
                    .useWebSearch(true).useRag(false).searchMode(SearchMode.AUTO)
                    .executionMode(ExecutionMode.AUTO).webTopK(PREFETCH_TOP_K).build();
            var nextRequest = new MockHttpServletRequest("POST", "/api/chat/sync");
            assertEquals(HttpStatus.OK, fixture.controller.chatSync(followup, null, nextRequest).getStatusCode());
            verify(fixture.search, times(0)).searchWithTrace(any(), anyInt());
            verify(fixture.search, times(0)).search(any(), anyInt());
        } finally {
            ReflectionTestUtils.invokeMethod(fixture.registry, "shutdown");
        }
    }

    @Test
    void browserSyncKeepsPublicRoutingWhenTheCitationFloorChanges() {
        var fixture = new SyncFixture();
        String query = "What is a recursive function?";
        when(fixture.search.searchWithTrace(eq(query), anyInt())).thenAnswer(call -> {
            assertEquals(true, TraceStore.get("web.publicLight"));
            return new NaverSearchService.SearchResult(List.of(), null);
        });
        when(fixture.chat.continueChat(any(ChatRequestDto.class), any())).thenAnswer(call -> {
            GuardContextHolder.getOrDefault().setMinCitations(7);
            Function<String, List<String>> supplier = call.getArgument(1);
            supplier.apply(query);
            return ChatResult.of("fixture answer", "fixture-model", false);
        });
        var request = new MockHttpServletRequest("POST", "/api/chat/sync");
        request.addHeader("X-Awx-Chat-Surface", "chat");
        var dto = ChatRequestDto.builder().message(query).useVerification(true)
                .searchMode(SearchMode.AUTO).webTopK(PREFETCH_TOP_K).build();
        try {
            assertEquals(HttpStatus.OK, fixture.controller.chatSync(dto, null, request).getStatusCode());
            verify(fixture.search, times(2)).searchWithTrace(eq(query), anyInt());
            verify(fixture.search).searchWithTrace(query, 7);
            verify(fixture.search, times(0)).search(any(), anyInt());
        } finally {
            ReflectionTestUtils.invokeMethod(fixture.registry, "shutdown");
        }
    }

    @org.junit.jupiter.params.ParameterizedTest
    @org.junit.jupiter.params.provider.ValueSource(ints = {0, 1, 2, 401, 403, 429})
    void browserAutoRetriesOnlyAnUncoveredConceptWithoutTerminalReceipt(int initial) {
        var fixture = new SyncFixture();
        String query = "What is a recursive function?";
        String rewrite = "recursive function definition";
        var snippets = List.of("Recursive function definition and base case\nURL: https://example.org/recursive",
                "Recursive function definition and recursion example\nURL: https://example.com/recursion");
        var hits = initial > 2 ? List.<String>of() : snippets.subList(0, initial);
        when(fixture.search.searchWithTrace(any(), anyInt()))
                .thenReturn(new NaverSearchService.SearchResult(hits, null));
        when(fixture.chat.continueChat(any(ChatRequestDto.class), any())).thenAnswer(call -> {
            if (initial > 2) TraceStore.put("web.brave.attempt.runs", List.of(Map.of("httpStatus", initial)));
            Function<String, List<String>> supplier = call.getArgument(1);
            var result = supplier.apply(rewrite);
            if (initial == 2) assertEquals(hits, result);
            return ChatResult.of("fixture answer", "fixture-model", false);
        });
        var request = new MockHttpServletRequest("POST", "/api/chat/sync");
        request.addHeader("X-Awx-Chat-Surface", "chat");
        var dto = ChatRequestDto.builder().message(query).useVerification(true).executionMode(ExecutionMode.AUTO)
                .searchMode(SearchMode.AUTO).webTopK(PREFETCH_TOP_K).build();
        try {
            assertEquals(HttpStatus.OK, fixture.controller.chatSync(dto, null, request).getStatusCode());
            verify(fixture.search, times(initial < 2 ? 2 : 1)).searchWithTrace(anyString(), anyInt());
            verify(fixture.search, times(0)).search(any(), anyInt());
        } finally {
            ReflectionTestUtils.invokeMethod(fixture.registry, "shutdown");
        }
    }

    @org.junit.jupiter.params.ParameterizedTest
    @org.junit.jupiter.params.provider.ValueSource(ints = {401, 403, 429})
    void controllerDispatchDoesNotRefreshAfterATerminalReceipt(int httpStatus) {
        var fixture = new SyncFixture();
        when(fixture.search.searchWithTrace(anyString(), anyInt()))
                .thenReturn(new NaverSearchService.SearchResult(List.of("unexpected web result"), null));
        when(fixture.search.search(anyString(), anyInt())).thenReturn(List.of("unexpected web result"));
        var previous = TraceStore.context();
        try {
            TraceStore.installContext(new java.util.HashMap<>());
            TraceStore.put("web.brave.attempt.runs", List.of(Map.of("httpStatus", httpStatus)));

            assertTrue(fixture.controller.searchPrefetch(QUERY, PREFETCH_TOP_K, true, false).snippets().isEmpty());
            assertTrue(fixture.controller.searchPrefetch(QUERY, PREFETCH_TOP_K, false, false).snippets().isEmpty());
            List<String> retry = ReflectionTestUtils.invokeMethod(fixture.controller, "searchPrefetchRetry",
                    QUERY, PREFETCH_TOP_K, false, null);
            assertEquals(List.of(), retry);
            org.mockito.Mockito.verifyNoInteractions(fixture.search);
            assertEquals(httpStatus == 429 ? "rate_limit" : "auth_or_config",
                    TraceStore.get("webSearch.failureClass"));
        } finally {
            TraceStore.installContext(previous);
            ReflectionTestUtils.invokeMethod(fixture.registry, "shutdown");
        }
    }

    private static void assertBrowserSearch(String query, boolean verifyEvidence, SearchMode mode, int expectedCalls) {
        var fixture = new SyncFixture();
        when(fixture.search.searchWithTrace(any(), anyInt()))
                .thenReturn(new NaverSearchService.SearchResult(List.of(), null));
        when(fixture.chat.continueChat(any(ChatRequestDto.class), any()))
                .thenReturn(ChatResult.of("fixture answer", "fixture-model", false));
        var request = new MockHttpServletRequest("POST", "/api/chat/sync");
        request.addHeader("X-Awx-Chat-Surface", "chat");
        var dto = ChatRequestDto.builder().message(query).useVerification(verifyEvidence)
                .searchMode(mode).webTopK(PREFETCH_TOP_K).build();
        try {
            assertEquals(HttpStatus.OK, fixture.controller.chatSync(dto, null, request).getStatusCode());
            verify(fixture.search, times(expectedCalls)).searchWithTrace(eq(query), anyInt());
        } finally {
            ReflectionTestUtils.invokeMethod(fixture.registry, "shutdown");
        }
    }

    private static void assertFreshSearch(Integer floor, String retryQuery, int expectedTopK, String mismatchReason) {
        var fixture = new SyncFixture();
        var search = fixture.search;
        var snippets = IntStream.rangeClosed(1, 10)
                .mapToObj(index -> retryQuery + "\nURL: https://example.org/source-" + index)
                .toList();
        var searchTrace = new NaverSearchService.SearchTrace();
        searchTrace.outcomeClass = "NONE";
        when(search.searchWithTrace(eq(QUERY), eq(PREFETCH_TOP_K))).thenReturn(
                new NaverSearchService.SearchResult(snippets.subList(0, PREFETCH_TOP_K), searchTrace));
        when(search.search(eq(retryQuery), anyInt())).thenAnswer(call ->
                snippets.subList(0, Math.min(snippets.size(), call.getArgument(1, Integer.class))));
        when(fixture.chat.continueChat(any(ChatRequestDto.class), any())).thenAnswer(call -> {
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
            assertEquals(HttpStatus.OK, fixture.controller.chatSync(dto, null, request).getStatusCode());
            var ordered = inOrder(search);
            ordered.verify(search).searchWithTrace(QUERY, PREFETCH_TOP_K);
            ordered.verify(search).search(retryQuery, expectedTopK);
            ordered.verifyNoMoreInteractions();
        } finally {
            ReflectionTestUtils.invokeMethod(fixture.registry, "shutdown");
        }
    }

    private static final class SyncFixture {
        static final String OWNER = "00000000-0000-0000-0000-000000000001";
        final ChatService chat = mock(ChatService.class);
        final WebSearchProvider search = mock(WebSearchProvider.class);
        final ChatRunRegistry registry = new ChatRunRegistry();
        final ChatApiController controller;

        SyncFixture() {
            var history = mock(ChatHistoryService.class);
            var settings = mock(SettingsService.class);
            var owners = mock(ClientOwnerKeyResolver.class);
            ReflectionTestUtils.setField(registry, "replayCapacity", 32);
            ReflectionTestUtils.setField(registry, "ttlSeconds", 60);
            controller = new ChatApiController(history, chat, null, settings, null, search,
                    null, null, null, null, null, null, null, null, null, null,
                    new ObjectMapper(), null, registry, owners);
            ReflectionTestUtils.setField(controller, "publicRequestBudgetGuard", mock(PublicRequestBudgetGuard.class));

            when(settings.getAllSettings()).thenReturn(Map.of());
            when(settings.getChatAdminOverrides()).thenReturn(Map.of());
            when(owners.ownerKey()).thenReturn(OWNER);
            var session = new ChatSession(QUERY, OWNER, "ANON");
            session.setId(42L);
            when(history.startNewSession(any(), any(), any(), any(), any())).thenReturn(Optional.of(session));
            when(history.getSessionForRequest(42L)).thenReturn(session);
            when(history.appendMessageReturningId(eq(42L), eq("assistant"), anyString())).thenReturn(43L);
        }
    }
}
