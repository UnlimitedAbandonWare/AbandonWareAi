package com.example.lms.api;

import com.example.lms.domain.ChatSession;
import com.example.lms.dto.ChatRequestDto;
import com.example.lms.search.TraceStore;
import com.example.lms.service.ChatHistoryService;
import com.example.lms.service.ChatResult;
import com.example.lms.service.ChatService;
import com.example.lms.service.SettingsService;
import com.example.lms.service.chat.ChatRunRegistry;
import com.example.lms.web.ClientOwnerKeyResolver;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.http.HttpStatus;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.test.util.ReflectionTestUtils;

import java.util.Map;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

/**
 * Failure-correlation contract for the sync /chat surfaces:
 * 409/422/500 responses must echo the correlation headers the caller can use
 * to tie a failed run back to its session and requested model
 * (X-Session-Id when the request targeted a session, X-Model-Used when an
 * explicit model was requested). Success-path headers, response bodies,
 * status codes, and the persisted "system MODEL_META" line stay
 * byte-identical in behavior — pinned here so failure-only correlation
 * cannot silently change them.
 */
class ChatApiSyncFailureCorrelationTest {
    @AfterEach
    void clearRequestTrace() {
        TraceStore.clear();
        org.slf4j.MDC.clear();
    }

    @Test
    void syncConflictEchoesSessionIdAndRequestedModel() {
        try (Fixture f = new Fixture()) {
            f.registry.beginOrJoin(42L); // occupy the session run -> run_active
            var req = f.requestDto("second turn").toBuilder().model("req-model").build();
            var response = f.controller.chatSync(req, null, new MockHttpServletRequest());
            assertEquals(HttpStatus.CONFLICT, response.getStatusCode());
            assertEquals("42", response.getHeaders().getFirst("X-Session-Id"),
                    "409 must echo the targeted session so the caller can correlate the failed run");
            assertEquals("req-model", response.getHeaders().getFirst("X-Model-Used"),
                    "409 must echo the explicitly requested model of the failed run");
        }
    }

    @Test
    void syncConflictOmitsModelHeaderWhenNoneRequested() {
        try (Fixture f = new Fixture()) {
            f.registry.beginOrJoin(42L);
            var response = f.controller.chatSync(f.requestDto("second turn"), null,
                    new MockHttpServletRequest());
            assertEquals(HttpStatus.CONFLICT, response.getStatusCode());
            assertEquals("42", response.getHeaders().getFirst("X-Session-Id"));
            assertNull(response.getHeaders().getFirst("X-Model-Used"),
                    "no requested model -> no fabricated model label");
        }
    }

    @Test
    void reactiveChatSelectionFailureEchoesCorrelationHeaders() {
        try (Fixture f = new Fixture()) {
            when(f.chat.continueChat(any(ChatRequestDto.class), any()))
                    .thenThrow(new com.example.lms.llm.ModelSelectionException("model_unavailable"));
            var req = f.requestDto("ordinary question").toBuilder().model("req-model").build();
            var response = f.controller.chat(req, null, new MockHttpServletRequest()).block();
            assertNotNull(response);
            assertEquals(HttpStatus.UNPROCESSABLE_ENTITY, response.getStatusCode());
            assertEquals("42", response.getHeaders().getFirst("X-Session-Id"));
            assertEquals("req-model", response.getHeaders().getFirst("X-Model-Used"));
        }
    }

    @Test
    void reactiveChatGenericFailureEchoesSessionHeader() {
        try (Fixture f = new Fixture()) {
            when(f.chat.continueChat(any(ChatRequestDto.class), any()))
                    .thenThrow(new IllegalStateException("synthetic-boom"));
            var response = f.controller.chat(f.requestDto("ordinary question"), null,
                    new MockHttpServletRequest()).block();
            assertNotNull(response);
            assertEquals(HttpStatus.INTERNAL_SERVER_ERROR, response.getStatusCode());
            assertEquals("42", response.getHeaders().getFirst("X-Session-Id"));
        }
    }

    @Test
    void reactiveChatConflictEchoesSessionHeader() {
        try (Fixture f = new Fixture()) {
            f.registry.beginOrJoin(42L);
            var response = f.controller.chat(f.requestDto("second turn"), null,
                    new MockHttpServletRequest()).block();
            assertNotNull(response);
            assertEquals(HttpStatus.CONFLICT, response.getStatusCode());
            assertEquals("42", response.getHeaders().getFirst("X-Session-Id"));
        }
    }

    @Test
    void syncSuccessKeepsBodyModelHeaderSessionAndMeta() {
        try (Fixture f = new Fixture()) {
            var response = f.controller.chatSync(f.requestDto("ordinary question"), null,
                    new MockHttpServletRequest());
            assertEquals(HttpStatus.OK, response.getStatusCode());
            assertEquals("mock-model", response.getHeaders().getFirst("X-Model-Used"),
                    "success X-Model-Used must keep coming from the response body");
            assertEquals("42", response.getHeaders().getFirst("X-Session-Id"));
            assertNotNull(response.getBody());
            assertEquals("mock-model", response.getBody().getModelUsed());
            verify(f.history, atLeastOnce())
                    .appendMessage(eq(42L), eq("system"), contains("MODEL"));
        }
    }

    @Test
    void syncSuccessFallsBackToConfiguredDefaultModelHeader() {
        try (Fixture f = new Fixture()) {
            when(f.chat.continueChat(any(ChatRequestDto.class), any()))
                    .thenReturn(ChatResult.of("generated answer", null, false));
            var response = f.controller.chatSync(f.requestDto("ordinary question"), null,
                    new MockHttpServletRequest());
            assertEquals(HttpStatus.OK, response.getStatusCode());
            assertEquals(com.example.lms.llm.ModelCapabilities.DEFAULT_LOCAL_CHAT_MODEL,
                    response.getHeaders().getFirst("X-Model-Used"),
                    "a non-held answer with no body modelUsed must still fall back to the configured default model");
        }
    }

    private static final class Fixture implements AutoCloseable {
        final ChatHistoryService history = mock(ChatHistoryService.class);
        final ChatService chat = mock(ChatService.class);
        final ChatRunRegistry registry;
        final ClientOwnerKeyResolver owners = mock(ClientOwnerKeyResolver.class);
        final ChatApiController controller;

        Fixture() {
            registry = spy(new ChatRunRegistry());
            ReflectionTestUtils.setField(registry, "replayCapacity", 32);
            ReflectionTestUtils.setField(registry, "ttlSeconds", 60);
            SettingsService settings = mock(SettingsService.class);
            when(settings.getAllSettings()).thenReturn(Map.of());
            when(owners.ownerKey()).thenReturn("owner-a");
            when(owners.clientIpHash(any())).thenReturn("f".repeat(64));
            controller = new ChatApiController(history, chat, null, settings, null,
                    null, null, null, null, null, null, null, null, null, null, null,
                    new com.fasterxml.jackson.databind.ObjectMapper(), null, registry, owners);
            ChatSession session = new ChatSession("lifecycle", "owner-a", "ANON");
            session.setId(42L);
            when(history.getSessionWithMessages(42L)).thenReturn(session);
            when(history.getSessionForRequest(42L)).thenReturn(session);
            when(history.getSessionWithMessages(42L, 1)).thenReturn(session);
            when(history.appendMessageReturningId(eq(42L), eq("assistant"), any())).thenReturn(421L);
            when(history.appendMessageReturningId(eq(42L), eq("user"), any())).thenReturn(420L);
            when(chat.continueChat(any(ChatRequestDto.class), any()))
                    .thenReturn(ChatResult.of("generated answer", "mock-model", false));
        }

        ChatRequestDto requestDto(String message) {
            return ChatRequestDto.builder().message(message).sessionId(42L)
                    .useRag(false).useWebSearch(false).build();
        }

        @Override public void close() {
            ReflectionTestUtils.invokeMethod(registry, "shutdown");
        }
    }
}
