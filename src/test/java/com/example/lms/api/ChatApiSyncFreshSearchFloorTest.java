package com.example.lms.api;

import com.example.lms.domain.ChatSession;
import com.example.lms.domain.enums.ExecutionMode;
import com.example.lms.dto.ChatRequestDto;
import com.example.lms.dto.RagEvidenceMetadata;
import com.example.lms.gptsearch.dto.SearchMode;
import com.example.lms.orchestration.control.RagControlCoordinator;
import com.example.lms.orchestration.control.RagControlPresentationBoundary;
import com.example.lms.orchestration.control.RagControlProjectionRenderer;
import com.example.lms.orchestration.control.RagControlProperties;
import com.example.lms.orchestration.control.RagControlRolloutState;
import com.example.lms.orchestration.control.RagControlRuntimeAdapter;
import com.example.lms.orchestration.control.RagGuardProbeComposer;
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
import com.example.lms.service.chat.ChatRunExecutionContext;
import com.example.lms.service.chat.ChatStreamEmitter;
import com.example.lms.service.guard.GuardContextHolder;
import com.example.lms.web.ClientOwnerKeyResolver;
import com.fasterxml.jackson.databind.ObjectMapper;
import dev.langchain4j.data.document.Metadata;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.rag.content.Content;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.http.HttpStatus;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.test.util.ReflectionTestUtils;

import java.time.Duration;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.Set;
import java.util.concurrent.atomic.AtomicReference;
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
import static org.mockito.Mockito.clearInvocations;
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

    @ParameterizedTest
    @CsvSource({"sync, sync", "sync, stream", "stream, sync", "stream, stream"})
    void storedFirstAnswerReusesItsEvidenceThroughTheActualEndpoints(String first, String second) {
        var fixture = new SyncFixture();
        fixture.useRealPresentationBoundary();
        String followup = "앞의 두 자료를 비교해줘";
        String firstUrl = "https://fixture.invalid/first";
        String secondUrl = "https://fixture.invalid/second";
        var documents = List.of(retainedFixturePassage(firstUrl), retainedFixturePassage(secondUrl));
        var evidence = List.of(new RagEvidenceMetadata("W1", "WEB", "First", firstUrl, null, null, null, 1, null, null),
                new RagEvidenceMetadata("W2", "WEB", "Second", secondUrl, null, null, null, 2, null, null));
        when(fixture.history.appendMessageReturningId(eq(42L), eq("user"), eq(QUERY))).thenReturn(401L);
        when(fixture.history.appendMessageReturningId(eq(42L), eq("user"), eq(followup))).thenReturn(403L);
        when(fixture.history.appendMessageReturningId(eq(42L), eq("assistant"), anyString())).thenReturn(402L, 404L);
        when(fixture.search.searchWithTrace(any(), anyInt()))
                .thenReturn(new NaverSearchService.SearchResult(List.of(), null));
        when(fixture.search.search(any(), anyInt())).thenReturn(List.of());
        var origin = new AtomicReference<Long>();
        when(fixture.chat.continueChat(any(ChatRequestDto.class), any())).thenAnswer(call -> {
            var request = call.getArgument(0, ChatRequestDto.class);
            capturePresentation(true, 2, false);
            if (QUERY.equals(request.getMessage())) {
                return new ChatResult("First reference [W1] and second reference [W2].", "fixture-model",
                        true, Set.of(), evidence, null, null, documents);
            }
            var supplier = assertInstanceOf(ChatWorkflow.WebEvidenceSupplier.class, call.getArgument(1));
            assertTrue(supplier.priorTurnEvidence());
            assertEquals(documents.stream().map(Content::textSegment).toList(),
                    supplier.evidence(request.getMessage()).stream().map(Content::textSegment).toList());
            var run = ChatRunExecutionContext.current();
            origin.set(run.priorWebEvidenceSnapshot(AttachmentOwnerIdentity.forAnonymous(SyncFixture.OWNER).hash())
                    .originUserMessageId());
            return new ChatResult("Second answer compares [W1] and [W2].", "fixture-model",
                    true, Set.of(), evidence, null, null, documents);
        });
        try {
            assertTrue(fixture.request(first, QUERY));
            if ("stream".equals(first)) {
                String runToken = fixture.registry.currentRunToken(42L).orElseThrow();
                var finalAck = fixture.controller.acknowledgeRun(42L, Map.of("phase", "final"), runToken, null);
                assertEquals(true, finalAck.getBody().get("acknowledged"));
                var recoveryAck = fixture.controller.acknowledgeRun(42L, Map.of("phase", "recovery"), runToken, null);
                assertEquals(true, recoveryAck.getBody().get("acknowledged"));
            }
            clearInvocations(fixture.search);
            assertTrue(fixture.request(second, followup));
            assertEquals(401L, origin.get());
            verify(fixture.history).appendMessageReturningId(eq(42L), eq("user"), eq(QUERY));
            verify(fixture.history).appendMessageReturningId(eq(42L), eq("user"), eq(followup));
            verify(fixture.search, times(0)).searchWithTrace(any(), anyInt());
            verify(fixture.search, times(0)).search(any(), anyInt());
        } finally {
            ReflectionTestUtils.invokeMethod(fixture.registry, "shutdown");
        }
    }

    @ParameterizedTest
    @ValueSource(booleans = {true, false})
    void syncCannotHandoffHeldEvidenceOrRetainedEvidenceWithoutPublicRows(boolean held) {
        var fixture = new SyncFixture();
        fixture.useRealPresentationBoundary();
        String url = "https://fixture.invalid/first";
        var evidence = new RagEvidenceMetadata("W1", "WEB", "First", url, null, null, null, 1, null, null);
        when(fixture.search.searchWithTrace(any(), anyInt()))
                .thenReturn(new NaverSearchService.SearchResult(List.of(), null));
        when(fixture.chat.continueChat(any(ChatRequestDto.class), any())).thenAnswer(call -> {
            capturePresentation(held, held ? 1 : 0, held);
            return new ChatResult(held ? "First reference [W1]." : "Ordinary explanation.", "fixture-model",
                    true, Set.of(), held ? List.of(evidence) : List.of(), null, null,
                    List.of(retainedFixturePassage(url)));
        });
        try {
            var response = fixture.sync(QUERY);
            assertEquals(HttpStatus.OK, response.getStatusCode());
            var body = response.getBody();
            assertEquals(held, Boolean.TRUE.equals(body.getAnswerHeld()));
            assertTrue(body.getEvidence().isEmpty());
            var next = fixture.registry.beginOrJoin(42L).context();
            assertTrue(next.priorWebEvidenceSnapshot(AttachmentOwnerIdentity.forAnonymous(SyncFixture.OWNER).hash())
                    .documents().isEmpty());
        } finally {
            ReflectionTestUtils.invokeMethod(fixture.registry, "shutdown");
        }
    }

    private static void capturePresentation(boolean ragRequested, int citations, boolean held) {
        RagControlRuntimeAdapter.capturePresentationInput(new RagControlRuntimeAdapter.RuntimeInput(
                ragRequested, citations, citations, false, true, !held, held, true, held));
    }

    private static Content retainedFixturePassage(String url) {
        return Content.from(TextSegment.from("Verified fixture excerpt for " + url,
                Metadata.from(Map.of("url", url, "kind", "WEB", "verifiedOfficial", "true"))));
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
        final ChatHistoryService history = mock(ChatHistoryService.class);
        final ChatApiController controller;

        SyncFixture() {
            var settings = mock(SettingsService.class);
            var owners = mock(ClientOwnerKeyResolver.class);
            ReflectionTestUtils.setField(registry, "replayCapacity", 32);
            ReflectionTestUtils.setField(registry, "ttlSeconds", 60);
            controller = new ChatApiController(history, chat, null, settings, null, search,
                    null, null, null, null, null, null, null, null, null, new ChatStreamEmitter(),
                    new ObjectMapper(), null, registry, owners);
            ReflectionTestUtils.setField(controller, "publicRequestBudgetGuard", mock(PublicRequestBudgetGuard.class));

            when(settings.getAllSettings()).thenReturn(Map.of());
            when(settings.getChatAdminOverrides()).thenReturn(Map.of());
            when(owners.ownerKey()).thenReturn(OWNER);
            var session = new ChatSession(QUERY, OWNER, "ANON");
            session.setId(42L);
            when(history.startNewSession(any(), any(), any(), any(), any())).thenReturn(Optional.of(session));
            when(history.getSessionForRequest(42L)).thenReturn(session);
            when(history.getSessionWithMessages(42L)).thenReturn(session);
            when(history.appendMessageReturningId(eq(42L), eq("assistant"), anyString())).thenReturn(43L);
        }

        boolean request(String transport, String query) {
            if ("sync".equals(transport)) return HttpStatus.OK.equals(sync(query).getStatusCode());
            var request = new MockHttpServletRequest("POST", "/api/chat/stream");
            request.addHeader("X-Awx-Chat-Surface", "chat");
            var events = controller.chatStream(dto(query), false, false, null, request)
                    .collectList().block(Duration.ofSeconds(15));
            return events.stream().anyMatch(e -> "final".equals(e.event()))
                    && events.stream().noneMatch(e -> "error".equals(e.event()));
        }

        org.springframework.http.ResponseEntity<com.example.lms.dto.ChatResponseDto> sync(String query) {
            var request = new MockHttpServletRequest("POST", "/api/chat/sync");
            request.addHeader("X-Awx-Chat-Surface", "chat");
            return controller.chatSync(dto(query), null, request);
        }

        private ChatRequestDto dto(String query) {
            return ChatRequestDto.builder().sessionId(42L).message(query).useWebSearch(true)
                    .useRag(false).searchMode(SearchMode.AUTO).executionMode(ExecutionMode.AUTO)
                    .webTopK(PREFETCH_TOP_K).build();
        }

        void useRealPresentationBoundary() {
            var rollout = new RagControlRolloutState(new RagControlProperties(1, 1.0, Long.MAX_VALUE));
            rollout.record(new RagControlRolloutState.Observation(true, false, false, false, 0));
            var boundary = new RagControlPresentationBoundary(new RagControlCoordinator(new RagGuardProbeComposer(), rollout),
                    new RagControlRuntimeAdapter(), new RagControlProjectionRenderer(), null);
            ReflectionTestUtils.setField(controller, "ragControlPresentationBoundary", boundary);
        }
    }
}
