package com.example.lms.api;

import com.example.lms.config.ChatDefaultsProperties;
import com.example.lms.domain.ChatSession;
import com.example.lms.dto.ChatRequestDto;
import com.example.lms.dto.ChatResponseDto.AnswerPersistence;
import com.example.lms.service.*;
import com.example.lms.service.chat.ChatRunRegistry;
import com.example.lms.web.ClientOwnerKeyResolver;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.http.HttpStatus;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.test.util.ReflectionTestUtils;
import java.util.*;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

class ChatSettingsEntryOrderTest {
    @AfterEach void clearContext() {
        com.example.lms.search.TraceStore.clear();
        com.example.lms.trace.TraceContext.cleanupCurrentThread();
        org.springframework.security.core.context.SecurityContextHolder.clearContext();
    }

    @Test void syncBudgetAndExecutionUseOnePersonalSnapshot() {
        try (Fixture f = new Fixture()) {
            var budgets = new ArrayList<Integer>();
            var executions = new ArrayList<Integer>();
            doAnswer(call -> {
                budgets.add(((ChatRequestDto) call.getArgument(0)).getMaxTokens());
                return null;
            }).when(f.budget).validateChatEffective(any());
            when(f.chat.continueChat(any(ChatRequestDto.class), any())).thenAnswer(call -> {
                executions.add(((ChatRequestDto) call.getArgument(0)).getMaxTokens());
                return ChatResult.of("synthetic answer", "fixture-model", false);
            });
            var response = f.controller.chatSync(f.request(), null, new MockHttpServletRequest());
            assertEquals(HttpStatus.OK, response.getStatusCode());
            assertFalse(budgets.isEmpty());
            assertTrue(budgets.stream().allMatch(tokens -> tokens == 128), budgets.toString());
            assertEquals(List.of(128), executions);
            verify(f.preferences, times(1)).read(anyString());
        }
    }

    @Test void streamCapturesPersonalSettingsBeforeFirstEffectiveBudgetCheck() {
        try (Fixture f = new Fixture()) {
            var budgets = new ArrayList<Integer>();
            doAnswer(call -> {
                budgets.add(((ChatRequestDto) call.getArgument(0)).getMaxTokens());
                throw new BudgetObserved();
            }).when(f.budget).validateChatEffective(any());
            assertThrows(BudgetObserved.class, () -> f.controller.chatStream(
                    f.request(), false, false, null, new MockHttpServletRequest()));
            assertEquals(List.of(128), budgets);
            verify(f.preferences, times(1)).read(anyString());
            verifyNoInteractions(f.chat);
        }
    }

    @Test void newSessionPersistsOnlyExplicitSettings() {
        try (Fixture f = new Fixture()) {
            var session = new ChatSession("fixture", "00000000-0000-0000-0000-000000000001", "ANON");
            session.setId(42L);
            when(f.history.startNewSession(any(), any(), any(), any(), any())).thenReturn(Optional.of(session));
            when(f.chat.continueChat(any(ChatRequestDto.class), any()))
                    .thenReturn(ChatResult.of("synthetic answer", "fixture-model", false));
            var request = ChatRequestDto.builder().message("synthetic new conversation")
                    .useWebSearch(false).googleSearchRescueEnabled(false).build();
            assertEquals(HttpStatus.OK, f.controller.chatSync(request, null, new MockHttpServletRequest()).getStatusCode());
            verify(f.history).updateSessionMeta(eq(42L), argThat(meta ->
                    Boolean.FALSE.equals(meta.get("useWebSearch"))
                            && Boolean.FALSE.equals(meta.get("googleSearchRescueEnabled"))
                            && !meta.containsKey("maxTokens") && !meta.containsKey("model")));
        }
    }

    @Test void exactAttachDoesNotReadPersonalSettingsOrStartGeneration() {
        try (Fixture f = new Fixture()) {
            f.controller.chatStream(f.request(), true, false, null, new MockHttpServletRequest())
                    .collectList().block();
            verifyNoInteractions(f.preferences, f.chat);
            verify(f.budget, never()).validateChatEffective(any());
        }
    }

    @Test void missingOrFailedSyncInsertIsTypedAndDoesNotAppendAssistantMetadata() {
        for (boolean throwsFailure : List.of(false, true)) {
            try (Fixture f = new Fixture()) {
                when(f.chat.continueChat(any(ChatRequestDto.class), any()))
                        .thenReturn(ChatResult.of("synthetic answer", "fixture-model", false));
                doAnswer(call -> {
                    if (throwsFailure) throw new IllegalStateException("synthetic insert failure");
                    return null;
                }).when(f.history).appendMessageReturningId(eq(42L), eq("assistant"), anyString());
                var response = f.controller.chatSync(f.request(), null, new MockHttpServletRequest());
                assertEquals(HttpStatus.SERVICE_UNAVAILABLE, response.getStatusCode());
                assertEquals(com.example.lms.dto.ChatResponseDto.AnswerPersistence.FAILED,
                        Objects.requireNonNull(response.getBody()).getAnswerPersistence());
                verify(f.history, times(1)).appendMessageReturningId(eq(42L), eq("assistant"), anyString());
                verify(f.history, never()).appendMessage(eq(42L), eq("system"), anyString());
            }
        }
    }

    @Test void intentionalEphemeralAnswerHasExplicitOutcomeAndNoAssistantWrite() {
        try (Fixture f = new Fixture()) {
            when(f.chat.continueChat(any(ChatRequestDto.class), any()))
                    .thenReturn(ChatResult.of("synthetic temporary answer", "fixture-model", false));
            when(f.history.isEphemeralAssistant(anyString())).thenReturn(true);
            var response = f.controller.chatSync(f.request(), null, new MockHttpServletRequest());
            assertEquals(HttpStatus.OK, response.getStatusCode());
            assertEquals(com.example.lms.dto.ChatResponseDto.AnswerPersistence.EPHEMERAL,
                    Objects.requireNonNull(response.getBody()).getAnswerPersistence());
            verify(f.history, never()).appendMessageReturningId(eq(42L), eq("assistant"), anyString());
            verify(f.history, never()).appendMessage(eq(42L), eq("system"), anyString());
        }
    }

    @Test void streamCompletionHonorsTheSameReceiptMatrix() {
        for (var expected : List.of(AnswerPersistence.PERSISTED, AnswerPersistence.EPHEMERAL, AnswerPersistence.FAILED)) {
            try (Fixture f = new Fixture()) {
                boolean ephemeral = expected == AnswerPersistence.EPHEMERAL;
                boolean persisted = expected == AnswerPersistence.PERSISTED;
                when(f.chat.continueChat(any(ChatRequestDto.class), any()))
                        .thenReturn(ChatResult.of("synthetic assistant answer", "fixture-model", false));
                when(f.history.isEphemeralAssistant(anyString())).thenReturn(ephemeral);
                when(f.history.appendMessageReturningId(eq(42L), eq("assistant"), anyString()))
                        .thenReturn(persisted ? 43L : null);
                var response = f.controller.chatStream(f.request(), false, false, null,
                        new MockHttpServletRequest("POST", "/api/chat/stream"))
                        .map(org.springframework.http.codec.ServerSentEvent::data).collectList()
                        .block(java.time.Duration.ofSeconds(10));
                assertNotNull(response);
                var finalEvents = response.stream().filter(event -> "final".equals(event.type())).toList();
                var failures = response.stream().filter(event -> "error".equals(event.type())).toList();
                assertEquals(persisted || ephemeral ? 1 : 0, finalEvents.size(), () -> response.stream()
                        .map(event -> event.type() + ":" + event.answerPersistence()).toList().toString());
                if (persisted || ephemeral) assertEquals(expected, finalEvents.get(0).answerPersistence());
                else {
                    assertEquals(1, failures.size());
                    assertEquals("answer_persistence_failed", failures.get(0).data());
                    assertEquals(expected, failures.get(0).answerPersistence());
                }
                var ready = response.stream().filter(event -> "session".equals(event.type())).findFirst().orElseThrow();
                assertEquals(persisted, f.registry.acknowledgeFinalDeliveryExact(42L, ready.data()));
                verify(f.history, times(ephemeral ? 0 : 1))
                        .appendMessageReturningId(eq(42L), eq("assistant"), anyString());
            }
        }
    }

    private static final class BudgetObserved extends AssertionError {}

    private static final class Fixture implements AutoCloseable {
        final ChatHistoryService history = mock(ChatHistoryService.class);
        final ChatService chat = mock(ChatService.class);
        final ChatPreferenceService preferences = mock(ChatPreferenceService.class);
        final PublicRequestBudgetGuard budget = mock(PublicRequestBudgetGuard.class);
        final ChatRunRegistry registry = new ChatRunRegistry();
        final ChatApiController controller;
        Fixture() {
            ReflectionTestUtils.setField(registry, "replayCapacity", 32);
            ReflectionTestUtils.setField(registry, "ttlSeconds", 60);
            SettingsService settings = mock(SettingsService.class);
            ClientOwnerKeyResolver owners = mock(ClientOwnerKeyResolver.class);
            when(settings.getAllSettings()).thenReturn(Map.of());
            when(settings.getChatAdminOverrides()).thenReturn(Map.of());
            when(owners.ownerKey()).thenReturn("00000000-0000-0000-0000-000000000001");
            when(preferences.read(anyString())).thenReturn(
                    new ChatPreferenceService.State(Map.of("maxTokens", 128), 1, "a".repeat(64)),
                    new ChatPreferenceService.State(Map.of("maxTokens", 256), 2, "b".repeat(64)));
            controller = new ChatApiController(history, chat, null, settings, null,
                    null, null, null, null, null, null, null, null, null, null, null,
                    new com.fasterxml.jackson.databind.ObjectMapper(), null, registry, owners);
            var factory = new ChatDefaultsProperties();
            factory.setModel("fixture-model"); factory.setModelSelectionMode("preferred");
            factory.setTemperature(0.2); factory.setTopP(1.0);
            factory.setFrequencyPenalty(0.0); factory.setPresencePenalty(0.0);
            factory.setMaxTokens(2048); factory.setUseRag(false); factory.setUseWebSearch(false);
            factory.setSearchMode("OFF"); factory.setRagAnswerPolicy("adaptive");
            factory.setDefaultsVersion("fixture");
            ReflectionTestUtils.setField(controller, "chatDefaultsProperties", factory);
            ReflectionTestUtils.setField(controller, "chatPreferenceService", preferences);
            ReflectionTestUtils.setField(controller, "publicRequestBudgetGuard", budget);
            var session = new ChatSession("fixture", "00000000-0000-0000-0000-000000000001", "ANON");
            session.setId(42L);
            when(history.getSessionWithMessages(42L)).thenReturn(session);
            when(history.getSessionForRequest(42L)).thenReturn(session);
            when(history.getSessionWithMessages(42L, 1)).thenReturn(session);
            when(history.appendMessageReturningId(eq(42L), eq("assistant"), anyString())).thenReturn(43L);
        }
        ChatRequestDto request() {
            return ChatRequestDto.builder().message("synthetic settings budget").sessionId(42L)
                    .useRag(false).useWebSearch(false).build();
        }
        @Override public void close() { ReflectionTestUtils.invokeMethod(registry, "shutdown"); }
    }
}
