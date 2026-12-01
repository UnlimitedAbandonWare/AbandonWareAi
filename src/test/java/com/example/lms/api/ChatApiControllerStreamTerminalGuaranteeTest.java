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
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicInteger;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

/**
 * TOP5 #3: every non-cancelled exit path of POST /api/chat/stream must emit
 * exactly one terminal pair (error -> final); final data stays "".
 */
class ChatApiControllerStreamTerminalGuaranteeTest {

    private static List<ChatStreamEvent> streamEvents(Fixture f) {
        var req = ChatRequestDto.builder().message("ordinary question").sessionId(f.sessionId)
                .useRag(false).useWebSearch(false).build();
        var sseEvents = f.controller.chatStream(req, false, false, null, new MockHttpServletRequest())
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

    @org.junit.jupiter.api.Test
    void nonOwnerAdmissionRejectionStillEmitsTerminalPair() {
        try (Fixture f = new Fixture()) {
            var foreign = f.registry.beginOrJoin(f.sessionId);
            assertTrue(foreign.owner());
            try {
                assertExactlyOneTerminalPair(streamEvents(f));
            } finally {
                f.registry.markDone(foreign.context());
            }
        }
    }

    @org.junit.jupiter.api.Test
    void quotaExceededStillEmitsTerminalPair() {
        try (Fixture f = new Fixture()) {
            when(f.chat.continueChat(any(ChatRequestDto.class), any()))
                    .thenThrow(new ChatHistoryService.SessionQuotaExceededException());
            assertExactlyOneTerminalPair(streamEvents(f));
        }
    }

    private static final class Fixture implements AutoCloseable {
        final ChatHistoryService history = mock(ChatHistoryService.class);
        final ChatService chat = mock(ChatService.class);
        final ChatRunRegistry registry;
        final ClientOwnerKeyResolver owners = mock(ClientOwnerKeyResolver.class);
        final long sessionId;
        final ExecutorService executor = Executors.newFixedThreadPool(2);
        final AtomicBoolean deleted = new AtomicBoolean();
        final AtomicInteger appendAfterDelete = new AtomicInteger();
        final List<String> events = new CopyOnWriteArrayList<>();
        final ChatApiController controller;

        Fixture() {
            this.sessionId = 42L;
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
            session.setId(sessionId);
            when(history.getSessionWithMessages(sessionId)).thenAnswer(inv -> deleted.get() ? null : session);
            when(history.getSessionForRequest(sessionId)).thenAnswer(inv -> deleted.get() ? null : session);
            when(history.getSessionWithMessages(sessionId, 1)).thenAnswer(inv -> deleted.get() ? null : session);
            when(history.appendMessageReturningId(sessionId, "assistant", "generated answer"))
                    .thenAnswer(inv -> sessionId * 10 + 1);
            when(chat.continueChat(any(ChatRequestDto.class), any()))
                    .thenReturn(ChatResult.of("generated answer", "mock-model", false));
        }

        @Override public void close() {
            executor.shutdownNow();
            ReflectionTestUtils.invokeMethod(registry, "shutdown");
        }
    }
}
