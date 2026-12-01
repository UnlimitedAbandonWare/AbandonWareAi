package com.example.lms.api;

import com.example.lms.domain.ChatSession;
import com.example.lms.dto.ChatRequestDto;
import com.example.lms.dto.ChatStreamEvent;
import com.example.lms.llm.gateway.LlmFailureClass;
import com.example.lms.llm.gateway.LlmResponseTerminalException;
import com.example.lms.service.ChatHistoryService;
import com.example.lms.service.ChatResult;
import com.example.lms.service.ChatService;
import com.example.lms.service.SettingsService;
import com.example.lms.service.chat.ChatRunRegistry;
import com.example.lms.web.ClientOwnerKeyResolver;
import org.junit.jupiter.api.Test;
import org.springframework.http.codec.ServerSentEvent;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.test.util.ReflectionTestUtils;

import java.time.Duration;
import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

/**
 * Terminal-failure stream contract: a LlmResponseTerminalException whose partialText is
 * blank produces a `final` event with empty data (locked: no invented answer text, see
 * ChatApiControllerSyncLifecycleTest#blockedStreamEmitsTerminalMetadataWithoutInventingAnswer).
 * Without an `error` event the turn renders as a silent empty bubble, so the stream must
 * also emit an `error` event carrying the terminal reason code.
 */
class ChatApiControllerTerminalStreamContractTest {

    private static LlmResponseTerminalException terminal(String reason, String partialText) {
        var metadata = dev.langchain4j.model.chat.response.ChatResponseMetadata.builder()
                .modelName("fixture-model").build();
        return new LlmResponseTerminalException(reason, LlmFailureClass.NONE, partialText, metadata,
                "failed", null, null);
    }

    @Test
    void blankPartialTerminalEmitsErrorEventAlongsideEmptyFinal() {
        try (Fixture f = new Fixture(terminal("content_filter", null))) {
            List<ServerSentEvent<ChatStreamEvent>> events = f.stream();
            List<ChatStreamEvent> errorEvents = events.stream().map(ServerSentEvent::data)
                    .filter(e -> e != null && "error".equals(e.type())).toList();
            assertFalse(errorEvents.isEmpty(),
                    "terminal failure with blank partialText must emit an error event, not a silent empty final");
            assertEquals("content_filter", errorEvents.get(0).data());
            ChatStreamEvent finalEvent = events.stream().map(ServerSentEvent::data)
                    .filter(e -> e != null && "final".equals(e.type())).findFirst().orElseThrow();
            assertEquals("", finalEvent.data());
            assertEquals("content_filter", finalEvent.generationTermination().reason());
        }
    }

    @Test
    void nullPartialTerminalEmitsErrorEvent() {
        try (Fixture f = new Fixture(terminal("upstream_5xx", null))) {
            List<ServerSentEvent<ChatStreamEvent>> events = f.stream();
            assertTrue(events.stream().map(ServerSentEvent::data)
                    .anyMatch(e -> e != null && "error".equals(e.type())
                            && "upstream_5xx".equals(e.data())));
        }
    }

    @Test
    void partialTextTerminalKeepsPartialAnswer() {
        String partial = "부분 답변";
        try (Fixture f = new Fixture(terminal("chatgpt_oauth_deadline_exhausted", partial))) {
            List<ServerSentEvent<ChatStreamEvent>> events = f.stream();
            ChatStreamEvent finalEvent = events.stream().map(ServerSentEvent::data)
                    .filter(e -> e != null && "final".equals(e.type())).findFirst().orElseThrow();
            assertEquals(partial, finalEvent.data());
        }
    }

    private static final class Fixture implements AutoCloseable {
        final ChatHistoryService history = mock(ChatHistoryService.class);
        final ChatService chat = mock(ChatService.class);
        final ChatRunRegistry registry;
        final ClientOwnerKeyResolver owners = mock(ClientOwnerKeyResolver.class);
        final ChatApiController controller;

        Fixture(Throwable failure) {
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
            when(chat.continueChat(any(ChatRequestDto.class), any())).thenThrow(failure);
        }

        List<ServerSentEvent<ChatStreamEvent>> stream() {
            var req = ChatRequestDto.builder().message("ordinary question").sessionId(42L)
                    .useRag(false).useWebSearch(false).build();
            return controller.chatStream(req, false, false, null, new MockHttpServletRequest())
                    .collectList().block(Duration.ofSeconds(5));
        }

        @Override public void close() {
            ReflectionTestUtils.invokeMethod(registry, "shutdown");
        }
    }
}
