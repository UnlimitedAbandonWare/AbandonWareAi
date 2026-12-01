package com.example.lms.api;

import com.example.lms.domain.ChatSession;
import com.example.lms.dto.ChatRequestDto;
import com.example.lms.dto.ChatStreamEvent;
import com.example.lms.service.ChatHistoryService;
import com.example.lms.service.ChatResult;
import com.example.lms.service.ChatService;
import com.example.lms.service.SettingsService;
import com.example.lms.service.chat.ChatRunRegistry;
import com.example.lms.web.ClientOwnerKeyResolver;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.test.util.ReflectionTestUtils;

import java.time.Duration;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.atomic.AtomicBoolean;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

/**
 * Pre-sink early returns of POST /api/chat/stream (bad request, malformed
 * attach, session_forbidden, attach failures) must emit the same terminal
 * pair (error -> final, final data stays "") that BB established for every
 * non-cancelled exit path.
 */
class ChatApiControllerStreamAuthTerminalPairTest {

    private static List<ChatStreamEvent> streamEvents(Fixture f, ChatRequestDto req,
            boolean attach, MockHttpServletRequest http) {
        var sseEvents = f.controller.chatStream(req, attach, false, null, http)
                .collectList().block(Duration.ofSeconds(5));
        return sseEvents.stream().map(org.springframework.http.codec.ServerSentEvent::data)
                .filter(Objects::nonNull).toList();
    }

    private static void assertExactlyOneTerminalPair(List<ChatStreamEvent> events) {
        var types = events.stream().map(ChatStreamEvent::type).toList();
        long errors = events.stream().filter(e -> "error".equals(e.type())).count();
        long finals = events.stream().filter(e -> "final".equals(e.type())).count();
        assertEquals(1, errors, () -> "expected exactly one error event, got " + types);
        assertEquals(1, finals, () -> "expected exactly one final event, got " + types);
        int firstError = -1;
        int firstFinal = -1;
        for (int i = 0; i < events.size(); i++) {
            String type = events.get(i).type();
            if ("error".equals(type) && firstError < 0) firstError = i;
            if ("final".equals(type) && firstFinal < 0) firstFinal = i;
        }
        assertTrue(firstError >= 0 && firstError < firstFinal,
                "error must precede final, order=" + types);
        assertEquals("", events.get(firstFinal).data(),
                "final data must stay empty (no invented answer)");
    }

    private static ChatRequestDto req(Long sessionId) {
        return ChatRequestDto.builder().message("ordinary question").sessionId(sessionId)
                .useRag(false).useWebSearch(false).build();
    }

    @org.junit.jupiter.api.Test
    void nullBodyEmitsTerminalPair() {
        try (Fixture f = new Fixture()) {
            assertExactlyOneTerminalPair(
                    streamEvents(f, null, false, new MockHttpServletRequest()));
        }
    }

    @org.junit.jupiter.api.Test
    void sessionForbiddenEmitsTerminalPair() {
        try (Fixture f = new Fixture()) {
            f.foreignSession.set(true);
            assertExactlyOneTerminalPair(
                    streamEvents(f, req(f.sessionId), false, new MockHttpServletRequest()));
        }
    }

    @org.junit.jupiter.api.Test
    void malformedAttachEmitsTerminalPair() {
        try (Fixture f = new Fixture()) {
            // attach=true without X-Chat-Run-Token is rejected before authorization.
            assertExactlyOneTerminalPair(
                    streamEvents(f, req(f.sessionId), true, new MockHttpServletRequest()));
        }
    }

    @org.junit.jupiter.api.Test
    void forbiddenAttachEmitsTerminalPair() {
        try (Fixture f = new Fixture()) {
            f.foreignSession.set(true);
            MockHttpServletRequest http = new MockHttpServletRequest();
            http.addHeader("X-Chat-Run-Token", "tok");
            assertExactlyOneTerminalPair(
                    streamEvents(f, req(f.sessionId), true, http));
        }
    }

    @org.junit.jupiter.api.Test
    void attachUnknownRunEmitsTerminalPair() {
        try (Fixture f = new Fixture()) {
            MockHttpServletRequest http = new MockHttpServletRequest();
            http.addHeader("X-Chat-Run-Token", "tok-no-such-run");
            assertExactlyOneTerminalPair(
                    streamEvents(f, req(f.sessionId), true, http));
        }
    }

    @org.junit.jupiter.api.Test
    void attachRegistryUnavailableEmitsTerminalPair() {
        try (Fixture f = new Fixture(false)) {
            MockHttpServletRequest http = new MockHttpServletRequest();
            http.addHeader("X-Chat-Run-Token", "tok");
            assertExactlyOneTerminalPair(
                    streamEvents(f, req(f.sessionId), true, http));
        }
    }

    private static final class Fixture implements AutoCloseable {
        final ChatHistoryService history = mock(ChatHistoryService.class);
        final ChatService chat = mock(ChatService.class);
        final ChatRunRegistry registry;
        final ClientOwnerKeyResolver owners = mock(ClientOwnerKeyResolver.class);
        final long sessionId;
        final ExecutorService executor = Executors.newFixedThreadPool(2);
        final AtomicBoolean foreignSession = new AtomicBoolean();
        final ChatApiController controller;

        Fixture() {
            this(true);
        }

        Fixture(boolean withRegistry) {
            this.sessionId = 42L;
            registry = withRegistry ? spy(new ChatRunRegistry()) : null;
            if (registry != null) {
                ReflectionTestUtils.setField(registry, "replayCapacity", 32);
                ReflectionTestUtils.setField(registry, "ttlSeconds", 60);
            }
            SettingsService settings = mock(SettingsService.class);
            when(settings.getAllSettings()).thenReturn(Map.of());
            when(owners.ownerKey()).thenReturn("owner-a");
            when(owners.clientIpHash(any())).thenReturn("f".repeat(64));
            controller = new ChatApiController(history, chat, null, settings, null,
                    null, null, null, null, null, null, null, null, null, null, null,
                    new com.fasterxml.jackson.databind.ObjectMapper(), null, registry, owners);
            when(history.getSessionWithMessages(sessionId)).thenAnswer(inv -> session());
            when(history.getSessionForRequest(sessionId)).thenAnswer(inv -> session());
            when(history.getSessionWithMessages(sessionId, 1)).thenAnswer(inv -> session());
            when(history.appendMessageReturningId(sessionId, "assistant", "generated answer"))
                    .thenAnswer(inv -> sessionId * 10 + 1);
            when(chat.continueChat(any(ChatRequestDto.class), any()))
                    .thenReturn(ChatResult.of("generated answer", "mock-model", false));
        }

        private ChatSession session() {
            ChatSession session = new ChatSession("lifecycle",
                    foreignSession.get() ? "other-owner" : "owner-a", "ANON");
            session.setId(sessionId);
            return session;
        }

        @Override public void close() {
            executor.shutdownNow();
            if (registry != null) ReflectionTestUtils.invokeMethod(registry, "shutdown");
        }
    }
}
