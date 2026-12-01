package com.example.lms.api;

import com.example.lms.domain.ChatSession;
import com.example.lms.dto.ChatRequestDto;
import com.example.lms.dto.ChatStreamEvent;
import com.example.lms.search.TraceStore;
import com.example.lms.service.ChatHistoryService;
import com.example.lms.service.ChatResult;
import com.example.lms.service.ChatService;
import com.example.lms.service.SettingsService;
import com.example.lms.service.chat.ChatRunRegistry;
import com.example.lms.web.ClientOwnerKeyResolver;
import org.junit.jupiter.api.Test;
import org.mockito.stubbing.Answer;
import org.springframework.http.codec.ServerSentEvent;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.test.util.ReflectionTestUtils;

import java.time.Duration;
import java.util.List;
import java.util.Map;
import java.util.Objects;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

/**
 * TOP5 #5 contract: on the generic (non-terminal) stream failure path the
 * `error` SSE must be emitted BEFORE `final` (same order as the WW
 * blank-partial terminal path), exactly once each, `final` payload unchanged.
 * chat.js sets terminalEventSeen on `final` and drops the rest, so an error
 * emitted after `final` never reaches the renderer.
 */
class ChatApiControllerStreamErrorOrderTest {

    @Test
    void genericStreamFailureEmitsErrorBeforeFinal() {
        try (Fixture f = new Fixture(42L)) {
            f.stubChat(inv -> {
                throw new RuntimeException("fixture generic failure");
            });
            List<ServerSentEvent<ChatStreamEvent>> events = f.stream();
            List<ChatStreamEvent> data = events.stream().map(ServerSentEvent::data)
                    .filter(Objects::nonNull).toList();
            int errorIdx = -1;
            int finalIdx = -1;
            int errorCount = 0;
            int finalCount = 0;
            for (int i = 0; i < data.size(); i++) {
                String type = data.get(i).type();
                if ("error".equals(type)) {
                    errorCount++;
                    if (errorIdx < 0) errorIdx = i;
                }
                if ("final".equals(type)) {
                    finalCount++;
                    if (finalIdx < 0) finalIdx = i;
                }
            }
            assertEquals(1, errorCount, "exactly one error event expected");
            assertEquals(1, finalCount, "exactly one final event expected");
            assertTrue(errorIdx >= 0 && finalIdx >= 0);
            assertTrue(errorIdx < finalIdx,
                    "error must precede final so the reader classifies the failure "
                            + "(reader drops events after final)");
        }
    }

    private static final class Fixture implements AutoCloseable {
        final ChatHistoryService history = mock(ChatHistoryService.class);
        final ChatService chat = mock(ChatService.class);
        final ChatRunRegistry registry;
        final ClientOwnerKeyResolver owners = mock(ClientOwnerKeyResolver.class);
        final ChatApiController controller;

        Fixture(Long sessionId) {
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
            if (sessionId != null) {
                session.setId(sessionId);
            }
            when(history.getSessionWithMessages(42L)).thenReturn(session);
            when(history.getSessionForRequest(42L)).thenReturn(session);
            when(history.getSessionWithMessages(42L, 1)).thenReturn(session);
        }

        void stubChat(Answer<ChatResult> answer) {
            when(chat.continueChat(any(ChatRequestDto.class), any())).thenAnswer(answer);
        }

        List<ServerSentEvent<ChatStreamEvent>> stream() {
            var req = ChatRequestDto.builder().message("ordinary question").sessionId(42L)
                    .useRag(false).useWebSearch(false).build();
            return controller.chatStream(req, false, false, null, new MockHttpServletRequest())
                    .collectList().block(Duration.ofSeconds(5));
        }

        @Override public void close() {
            ReflectionTestUtils.invokeMethod(registry, "shutdown");
            TraceStore.clear();
        }
    }
}
