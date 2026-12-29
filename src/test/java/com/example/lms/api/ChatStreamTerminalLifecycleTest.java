package com.example.lms.api;

import ch.qos.logback.classic.Logger;
import ch.qos.logback.classic.spi.ILoggingEvent;
import ch.qos.logback.core.read.ListAppender;
import com.example.lms.domain.ChatSession;
import com.example.lms.dto.ChatRequestDto;
import com.example.lms.service.ChatResult;
import com.example.lms.dto.ChatStreamEvent;
import com.example.lms.gptsearch.dto.SearchMode;
import com.example.lms.service.ChatHistoryService;
import com.example.lms.service.ChatService;
import com.example.lms.service.SettingsService;
import com.example.lms.service.chat.ChatRunExecutionContext;
import com.example.lms.service.chat.ChatRunRegistry;
import com.example.lms.service.chat.ChatStreamEmitter;
import com.example.lms.web.ClientOwnerKeyResolver;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.Test;
import org.slf4j.LoggerFactory;
import org.springframework.http.codec.ServerSentEvent;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.test.util.ReflectionTestUtils;

import java.time.Duration;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Optional;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyLong;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.*;

class ChatStreamTerminalLifecycleTest {
    private static final long SESSION = 42L;
    private static final String OWNER = "00000000-0000-0000-0000-000000000001";
    private static final String SUCCESS_ANSWER = "The synthetic telescope display is available.";
    private static final String PRIVATE_FIXTURE = "synthetic error detail must stay on the server";

    @Test
    void modelErrorDeliversExactlyOneSanitizedTerminalPairToLiveAndReplay() {
        assertTerminalContract(new AssertionError(PRIVATE_FIXTURE));
    }

    @Test
    void syntheticStackOverflowUsesTheSameTerminalPath() {
        assertTerminalContract(new StackOverflowError(PRIVATE_FIXTURE));
    }

    @Test
    void ordinaryExceptionPreservesExactlyOneSanitizedTerminalPairToLiveAndReplay() {
        assertTerminalContract(new IllegalStateException(PRIVATE_FIXTURE));
    }

    @Test
    void concurrentOwnerCancellationSuppressesLateModelError() {
        assertTerminalContract(new AssertionError(PRIVATE_FIXTURE), true);
    }

    @Test
    void persistedSuccessRetainsOneFinalAndNoError() {
        assertTerminalContract(null);
    }

    @Test
    void publicSearchPairsObservedStartAndPartialEndInLiveAndReplay() {
        assertTerminalContract(null, false, null, null, false, false, false, () -> {
            ChatRunExecutionContext.reportRagStage("source_search_completed", "web", null);
            ChatRunExecutionContext.reportRagStage("source_search_started", "web", null);
            ChatRunExecutionContext.reportRagStage("source_search_started", "vector", null);
            ChatRunExecutionContext.reportRagStage("source_search_partial", "web", null);
            ChatRunExecutionContext.reportRagStage("source_search_failed", "web", null);
        });
    }

    @Test
    void postCommitModelMetaFailureStillDeliversCommittedFinalWithoutError() {
        var history = mock(ChatHistoryService.class);
        var chat = mock(ChatService.class);
        var settings = mock(SettingsService.class);
        var owners = mock(ClientOwnerKeyResolver.class);
        var runs = new ChatRunRegistry();
        ReflectionTestUtils.setField(runs, "replayCapacity", 256);
        ReflectionTestUtils.setField(runs, "ttlSeconds", 60);
        var controller = new ChatApiController(history, chat, null, settings, null, null,
                null, null, null, null, null, null, null, null, null, new ChatStreamEmitter(),
                new ObjectMapper(), null, runs, owners);
        ReflectionTestUtils.setField(controller, "publicRequestBudgetGuard", mock(PublicRequestBudgetGuard.class));
        when(settings.getAllSettings()).thenReturn(Map.of());
        when(settings.getChatAdminOverrides()).thenReturn(Map.of());
        when(owners.ownerKey()).thenReturn(OWNER);
        var session = new ChatSession("Synthetic chat", OWNER, "ANON");
        session.setId(SESSION);
        when(history.startNewSession(any(), any(), any(), any(), any())).thenReturn(Optional.of(session));
        when(chat.continueChat(any(ChatRequestDto.class), any()))
                .thenReturn(ChatResult.of(SUCCESS_ANSWER, "fixture-model", false));
        when(history.appendMessageReturningId(eq(SESSION), eq("user"), any())).thenReturn(1L);
        when(history.appendMessageReturningId(eq(SESSION), eq("assistant"), any())).thenReturn(2L);
        doThrow(new IllegalStateException(PRIVATE_FIXTURE))
                .when(history).appendMessage(eq(SESSION), eq("system"), any());

        var dto = ChatRequestDto.builder().message("Describe the fictional telescope's display.")
                .useRag(false).searchMode(SearchMode.OFF).build();
        var http = new MockHttpServletRequest("POST", "/api/chat/stream");
        http.addHeader("X-Awx-Chat-Surface", "chat");
        try {
            var live = controller.chatStream(dto, false, false, null, http)
                    .collectList().block(Duration.ofSeconds(10));
            var token = runs.currentRunToken(SESSION).orElseThrow();
            var replay = runs.attachExact(SESSION, token).orElseThrow()
                    .collectList().block(Duration.ofSeconds(10));
            assertAll(() -> assertSuccess(live), () -> assertSuccess(replay));
            verify(history).appendMessageReturningId(eq(SESSION), eq("assistant"), eq(SUCCESS_ANSWER));
        } finally {
            ReflectionTestUtils.invokeMethod(runs, "shutdown");
        }
    }

    @Test
    void linkageErrorRemainsAnOuterLifecycleFailure() throws InterruptedException {
        var logger = (Logger) LoggerFactory.getLogger(ChatApiController.class);
        var seen = new CountDownLatch(1);
        var messages = new ListAppender<ILoggingEvent>() {
            @Override
            protected void append(ILoggingEvent event) {
                if (event.getFormattedMessage().contains("stream-lifecycle-failed type=NoClassDefFoundError")) {
                    super.append(event);
                    seen.countDown();
                }
            }
        };
        messages.start();
        logger.addAppender(messages);
        try {
            assertTerminalContract(new NoClassDefFoundError(PRIVATE_FIXTURE));
            assertTrue(seen.await(3, TimeUnit.SECONDS), "Missing outer lifecycle diagnostic");
            assertEquals(1, messages.list.size());
            assertFalse(messages.list.get(0).getFormattedMessage().contains(PRIVATE_FIXTURE));
        } finally {
            logger.detachAppender(messages);
            messages.stop();
        }
    }

    private void assertTerminalContract(Throwable failure) {
        assertTerminalContract(failure, false);
    }

    @Test
    void upstreamSocketResetStillTerminatesBothLiveAndReplay() {
        assertTerminalContract(new IllegalStateException(PRIVATE_FIXTURE,
                new java.net.SocketException("Connection reset by peer")));
    }

    @Test
    void upstreamSocketResetAfterDetachmentStillTerminatesReplay() {
        assertTerminalContract(new IllegalStateException(PRIVATE_FIXTURE,
                new java.net.SocketException("Connection reset by peer")), false, null,
                null, false, false, false, null, true);
    }

    @Test
    void strictIncompleteDoesNotPublishUnverifiedDraft() {
        assertIncomplete("STRICT", false, false);
    }

    @Test
    void explicitVerificationDoesNotPublishUnverifiedDraft() {
        assertIncomplete(null, true, false);
    }

    @Test
    void ordinaryIncompleteRemainsVisibleWithoutSavingItAsAnAnswer() {
        assertIncomplete(null, false, true);
    }

    @Test
    void factModeHidesAnUnverifiedPartial() {
        assertIncomplete("FACT", false, false);
    }

    @Test
    void syncKeepsIncompleteStatusAndAppliesTheSamePublicationBoundary() {
        assertTerminalContract(incomplete(), false, "STRICT", false, false, true);
        assertTerminalContract(incomplete(), false, null, false, true, true);
    }

    @Test
    void terminalDraftHonorsEvidenceScopeAndRiskEvenWithoutAnExplicitMode() {
        var base = ChatRequestDto.builder().message("Explain an ordinary concept.").useVerification(false).build();
        assertTrue(com.example.lms.service.ChatInputPolicyStep.permitsTerminalDraft(base, List.of()));
        var plain = dev.langchain4j.rag.content.Content.from("Neutral unmarked text.");
        assertTrue(com.example.lms.service.ChatInputPolicyStep.permitsTerminalDraft(base, List.of(plain)));
        var official = dev.langchain4j.rag.content.Content.from(dev.langchain4j.data.segment.TextSegment.from(
                "Original requirement.", dev.langchain4j.data.document.Metadata.from("verifiedOfficial", "true")));
        assertFalse(com.example.lms.service.ChatInputPolicyStep.permitsTerminalDraft(base, List.of(plain, official)));
        for (var guarded : List.of(base.toBuilder().officialSourcesOnly(true).build(),
                base.toBuilder().ragAnswerPolicy("evidence_only").build(),
                base.toBuilder().message("/strict Explain this term.").build(),
                base.toBuilder().message("진단 요청").build())) {
            assertFalse(com.example.lms.service.ChatInputPolicyStep.permitsTerminalDraft(guarded, List.of()));
        }
    }

    private static com.example.lms.llm.gateway.LlmResponseTerminalException incomplete() {
        return new com.example.lms.llm.gateway.LlmResponseTerminalException(
                "chatgpt_oauth_response_incomplete", com.example.lms.llm.gateway.LlmFailureClass.NONE,
                "unfinished fixture", null, "incomplete", "max_output_tokens", null);
    }

    private void assertIncomplete(String mode, boolean verification, boolean visible) {
        assertTerminalContract(incomplete(), false, mode, verification, visible, false);
    }

    private void assertTerminalContract(Throwable failure, boolean cancelBeforeFailure) {
        assertTerminalContract(failure, cancelBeforeFailure, null, null, false, false);
    }

    private void assertTerminalContract(Throwable failure, boolean cancelBeforeFailure, String mode,
                                        Boolean verification, boolean visible, boolean sync) {
        assertTerminalContract(failure, cancelBeforeFailure, mode, verification, visible, sync, false);
    }

    @Test
    void incompleteRecapCannotPublishAnUnverifiedClaimAboutARetainedStandard() {
        assertTerminalContract(incomplete(), false, null, false, false, false, true);
        assertTerminalContract(incomplete(), false, null, false, false, true, true);
    }

    private void assertTerminalContract(Throwable failure, boolean cancelBeforeFailure, String mode,
                                        Boolean verification, boolean visible, boolean sync, boolean recap) {
        assertTerminalContract(failure, cancelBeforeFailure, mode, verification, visible, sync, recap, null);
    }

    private void assertTerminalContract(Throwable failure, boolean cancelBeforeFailure, String mode,
                                        Boolean verification, boolean visible, boolean sync, boolean recap,
                                        Runnable searchStages) {
        assertTerminalContract(failure, cancelBeforeFailure, mode, verification, visible, sync, recap, searchStages, false);
    }

    private void assertTerminalContract(Throwable failure, boolean cancelBeforeFailure, String mode,
                                        Boolean verification, boolean visible, boolean sync, boolean recap,
                                        Runnable searchStages, boolean detach) {
        var entered = new CompletableFuture<Void>();
        var detached = new CompletableFuture<Void>();
        var history = mock(ChatHistoryService.class);
        var chat = mock(ChatService.class);
        var settings = mock(SettingsService.class);
        var owners = mock(ClientOwnerKeyResolver.class);
        var runs = recap ? spy(new ChatRunRegistry()) : new ChatRunRegistry();
        ReflectionTestUtils.setField(runs, "replayCapacity", 256);
        ReflectionTestUtils.setField(runs, "ttlSeconds", 60);
        var controller = new ChatApiController(history, chat, null, settings, null, null,
                null, null, null, null, null, null, null, null, null, new ChatStreamEmitter(),
                new ObjectMapper(), null, runs, owners);
        ReflectionTestUtils.setField(controller, "publicRequestBudgetGuard", mock(PublicRequestBudgetGuard.class));
        when(settings.getAllSettings()).thenReturn(Map.of());
        when(settings.getChatAdminOverrides()).thenReturn(Map.of());
        when(owners.ownerKey()).thenReturn(OWNER);
        var session = new ChatSession("Synthetic chat", OWNER, "ANON");
        session.setId(SESSION);
        when(history.startNewSession(any(), any(), any(), any(), any())).thenReturn(Optional.of(session));
        var retained = new java.util.concurrent.atomic.AtomicReference<com.example.lms.service.ChatWorkflow.WebEvidenceSupplier>();
        when(chat.continueChat(any(ChatRequestDto.class), any())).thenAnswer(call -> {
            if (detach) {
                entered.complete(null);
                detached.get(10, TimeUnit.SECONDS);
            }
            if (searchStages != null) searchStages.run();
            if (recap) {
                if (com.example.lms.service.ChatWorkflow.isPriorWebEvidenceRequest(call.getArgument(0))
                        && call.getArgument(1) instanceof com.example.lms.service.ChatWorkflow.WebEvidenceSupplier supplier) {
                    retained.set(supplier);
                }
            }
            if (cancelBeforeFailure) {
                var currentToken = runs.currentRunToken(SESSION).orElseThrow();
                assertTrue(CompletableFuture.supplyAsync(() -> runs.cancelExact(SESSION, currentToken)).join());
            }
            if (failure != null) throw failure;
            return ChatResult.of(SUCCESS_ANSWER, "fixture-model", false);
        });
        when(history.appendMessageReturningId(eq(SESSION), eq("user"), any())).thenReturn(1L);
        when(history.appendMessageReturningId(eq(SESSION), eq("assistant"), any())).thenReturn(2L);
        var dto = ChatRequestDto.builder().message("Describe the fictional telescope's display.")
                .useRag(false).searchMode(SearchMode.OFF).build();
        if (verification != null) {
            dto = dto.toBuilder().mode(mode).useVerification(verification).build();
        }
        if (recap) {
            var metadata = dev.langchain4j.data.document.Metadata.from(Map.of("kind", "WEB", "verifiedNormative", "true",
                    "url", "https://docs.oracle.com/javase/specs/jls/se21/html/jls-8.html"));
            var passage = dev.langchain4j.rag.content.Content.from(dev.langchain4j.data.segment.TextSegment.from(
                    "A compact constructor may not contain a return statement.", metadata));
            doReturn(List.of(passage)).when(runs).priorWebEvidence(any(), any());
            when(history.getSessionForRequest(SESSION)).thenReturn(session);
            dto = dto.toBuilder().sessionId(SESSION).useWebSearch(true).useRag(true).searchMode(SearchMode.AUTO)
                    .executionMode(com.example.lms.domain.enums.ExecutionMode.AUTO)
                    .message("방금 답변의 내용과 그 근거를 한 문장으로 다시 설명해 줘. 방금 인용한 원문 링크도 같이 알려 줘.").build();
            assertTrue(com.example.lms.service.ChatWorkflow.isPriorWebEvidenceRequest(dto));
            assertTrue(com.example.lms.service.ChatWorkflow.hasReusablePriorWebEvidence(List.of(passage), dto));
            var direct = dto.toBuilder().useWebSearch(false).build();
            var disabled = direct.toBuilder().searchMode(SearchMode.OFF).build();
            var newTopic = direct.toBuilder().message("What is an array?").build();
            assertSame(direct, ChatApiController.priorEvidenceRequest(direct, List.of(), true));
            assertSame(disabled, ChatApiController.priorEvidenceRequest(disabled, List.of(passage), true));
            assertSame(newTopic, ChatApiController.priorEvidenceRequest(newTopic, List.of(passage), true));
            assertSame(direct, ChatApiController.priorEvidenceRequest(direct, List.of(passage), false));
        }
        var http = new MockHttpServletRequest("POST", sync ? "/api/chat/sync" : "/api/chat/stream");
        http.addHeader("X-Awx-Chat-Surface", "chat");

        try {
            if (sync) {
                var body = controller.chatSync(dto, null, http).getBody();
                verify(chat).continueChat(any(ChatRequestDto.class), any());
                if (recap) assertRecapOnly(retained.get());
                assertEquals("incomplete", body.getGenerationTermination().status());
                assertEquals("max_output_tokens", body.getGenerationTermination().incompleteReason());
                assertEquals(visible ? "unfinished fixture" : "", body.getContent());
                assertEquals(visible, body.getGenerationTermination().hasText());
                assertEquals(visible, body.getGenerationTermination().partial());
                verify(history, never()).appendMessageReturningId(anyLong(), eq("assistant"), any());
                return;
            }
            var stream = controller.chatStream(dto, false, false, null, http);
            if (detach) {
                var subscription = stream.subscribe();
                try {
                    entered.orTimeout(10, TimeUnit.SECONDS).join();
                } finally {
                    subscription.dispose();
                    detached.complete(null);
                }
                var sameRun = runs.currentRunToken(SESSION).orElseThrow();
                assertContract(runs.attachExact(SESSION, sameRun).orElseThrow()
                        .collectList().block(Duration.ofSeconds(10)));
                verify(chat).continueChat(any(ChatRequestDto.class), any());
                verify(history, never()).appendMessageReturningId(anyLong(), eq("assistant"), any());
                return;
            }
            var live = stream.collectList().block(Duration.ofSeconds(10));
            verify(chat).continueChat(any(ChatRequestDto.class), any());
            if (recap) assertRecapOnly(retained.get());
            var token = runs.currentRunToken(SESSION).orElseThrow();
            var replay = runs.attachExact(SESSION, token).orElseThrow()
                    .collectList().block(Duration.ofSeconds(10));
            if (searchStages != null) {
                assertSearchPair(live);
                assertSearchPair(replay);
            }
            if (failure == null) {
                assertAll(() -> assertSuccess(live), () -> assertSuccess(replay));
                verify(history).appendMessageReturningId(eq(SESSION), eq("assistant"), eq(SUCCESS_ANSWER));
            } else if (failure instanceof com.example.lms.llm.gateway.LlmResponseTerminalException) {
                for (var events : List.of(live, replay)) {
                    var terminals = terminalEvents(events);
                    assertEquals(List.of("error", "final"), terminals.stream().map(ChatStreamEvent::type).toList());
                    var end = terminals.get(1);
                    assertEquals("incomplete", end.generationTermination().status());
                    assertEquals("max_output_tokens", end.generationTermination().incompleteReason());
                    assertEquals(visible ? "unfinished fixture" : "", end.data());
                    assertEquals(visible, end.generationTermination().hasText());
                    assertEquals(visible, end.generationTermination().partial());
                    if (!visible) assertTrue(events.stream().noneMatch(e -> e.toString().contains("unfinished fixture")));
                }
            } else if (cancelBeforeFailure) {
                assertEquals(ChatRunRegistry.Status.CANCELLED, runs.describeExact(SESSION, token).orElseThrow().status());
                assertAll(() -> assertNoAnswerOrError(live), () -> assertNoAnswerOrError(replay));
            } else if (failure instanceof LinkageError) {
                assertAll(() -> assertNoAnswerOrError(live), () -> assertNoAnswerOrError(replay));
            } else {
                assertAll(() -> assertContract(live), () -> assertContract(replay));
            }
            if (failure != null) {
                verify(history, never()).appendMessageReturningId(anyLong(), eq("assistant"), any());
            }
        } finally {
            ReflectionTestUtils.invokeMethod(runs, "shutdown");
        }
    }

    private static void assertSearchPair(List<ServerSentEvent<ChatStreamEvent>> frames) {
        var events = frames.stream().map(ServerSentEvent::data).filter(Objects::nonNull)
                .map(ChatStreamEvent::executionEvent).filter(Objects::nonNull)
                .filter(event -> "retrieval:rag".equals(event.actorId())).toList();
        assertEquals(List.of("SEARCH_STARTED", "SEARCH_COMPLETED"),
                events.stream().map(ChatStreamEvent.ExecutionEventSignal::eventType).toList());
        var start = events.get(0);
        var end = events.get(1);
        assertEquals("PARTIAL", end.lifecycleState());
        assertNotNull(start.taskIdHash());
        assertNotNull(start.operationIdHash());
        assertEquals(start.taskIdHash(), end.taskIdHash());
        assertEquals(start.operationIdHash(), end.operationIdHash());
        assertTrue(start.seq() < end.seq());
    }

    private static void assertRecapOnly(com.example.lms.service.ChatWorkflow.WebEvidenceSupplier supplier) {
        assertNotNull(supplier);
        assertTrue(supplier.priorTurnEvidence());
        // At a second, exact-run check the retained evidence may already have expired.
        var closed = assertInstanceOf(com.example.lms.service.ChatWorkflow.WebEvidenceSupplier.class,
                supplier.freshSearchFallback(), "An unowned null supplier would allow ordinary retrieval to reopen");
        assertFalse(closed.priorTurnEvidence());
        var denied = assertThrows(IllegalStateException.class, () -> closed.evidence("expired recap"));
        assertEquals("prior_evidence_unavailable", denied.getMessage());
    }

    private static void assertSuccess(List<ServerSentEvent<ChatStreamEvent>> events) {
        var terminals = terminalEvents(events);
        assertEquals(List.of("final"), terminals.stream().map(ChatStreamEvent::type).toList());
        assertEquals(SUCCESS_ANSWER, terminals.get(0).data());
    }

    private static void assertNoAnswerOrError(List<ServerSentEvent<ChatStreamEvent>> events) {
        assertNotNull(events);
        assertTrue(events.stream().map(ServerSentEvent::data).filter(Objects::nonNull)
                .noneMatch(event -> "error".equals(event.type()) || "final".equals(event.type())));
    }

    private static void assertContract(List<ServerSentEvent<ChatStreamEvent>> events) {
        var terminal = terminalEvents(events);
        assertEquals(List.of("error", "final"), terminal.stream().map(ChatStreamEvent::type).toList());
        assertEquals("stream_failed", terminal.get(0).data());
        assertFalse(terminal.stream().anyMatch(event -> String.valueOf(event.data()).contains(PRIVATE_FIXTURE)));
    }

    private static List<ChatStreamEvent> terminalEvents(List<ServerSentEvent<ChatStreamEvent>> events) {
        assertNotNull(events);
        return events.stream().map(ServerSentEvent::data).filter(Objects::nonNull)
                .filter(event -> "error".equals(event.type()) || "final".equals(event.type())).toList();
    }
}
