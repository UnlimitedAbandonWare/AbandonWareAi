package com.example.lms.api;

import com.example.lms.domain.ChatSession;
import com.example.lms.dto.ChatRequestDto;
import com.example.lms.dto.ChatStreamEvent;
import com.example.lms.llm.gateway.LlmFailureClass;
import com.example.lms.llm.gateway.LlmResponseTerminalException;
import com.example.lms.search.TraceStore;
import com.example.lms.service.ChatHistoryService;
import com.example.lms.service.ChatResult;
import com.example.lms.service.ChatService;
import com.example.lms.service.SettingsService;
import com.example.lms.service.chat.ChatRunExecutionContext;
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
import java.util.concurrent.atomic.AtomicReference;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

/**
 * TOP5 #4 + #3 contracts:
 *  - #4: an API->fallback provider switch during a /chat turn must surface exactly one
 *    user-visible `status` SSE (statusSignal.code="model_fallback") naming from->to route
 *    and the reason code. Routing order and `final` payload are unchanged.
 *  - #3: a terminal failure when run==null (before runContextRef.set) or when
 *    run.admitCall rejects must still emit exactly one terminal (`final`) event.
 */
class ChatApiControllerFallbackVisibilityTest {

    private static LlmResponseTerminalException terminal(String reason, String partialText) {
        var metadata = dev.langchain4j.model.chat.response.ChatResponseMetadata.builder()
                .modelName("fixture-model").build();
        return new LlmResponseTerminalException(reason, LlmFailureClass.NONE, partialText, metadata,
                "failed", null, null);
    }

    @Test
    void fallbackSwitchEmitsOneUserVisibleStatusEvent() {
        try (Fixture f = new Fixture(42L)) {
            f.stubChat(inv -> {
                TraceStore.put("llm.gateway.fallback.started", true);
                TraceStore.put("llm.gateway.fallback.count", 1);
                TraceStore.put("llm.gateway.fallback.succeeded", true);
                TraceStore.put("llm.gateway.fallback.fromRoute", "cloud-primary");
                TraceStore.put("llm.gateway.fallback.selectedRoute", "cloud-fallback");
                TraceStore.put("llm.gateway.fallbackReason", "provider_quota_exhausted");
                return ChatResult.of("answer text", "cloud-fallback", false);
            });
            List<ServerSentEvent<ChatStreamEvent>> events = f.stream();
            List<ChatStreamEvent> notices = events.stream().map(ServerSentEvent::data)
                    .filter(e -> e != null && "status".equals(e.type()) && e.statusSignal() != null
                            && "model_fallback".equals(e.statusSignal().code()))
                    .toList();
            assertEquals(1, notices.size(), "exactly one user-visible fallback-switch status expected");
            String msg = notices.get(0).statusSignal().message();
            assertNotNull(msg);
            assertTrue(msg.contains("cloud-primary"), "from route named: " + msg);
            assertTrue(msg.contains("cloud-fallback"), "to route named: " + msg);
            assertTrue(msg.contains("provider_quota_exhausted"), "reason named: " + msg);
        }
    }

    @Test
    void plainAnswerEmitsNoFallbackStatus() {
        try (Fixture f = new Fixture(42L)) {
            f.stubChat(inv -> ChatResult.of("answer text", "model-a", false));
            List<ServerSentEvent<ChatStreamEvent>> events = f.stream();
            assertTrue(events.stream().map(ServerSentEvent::data)
                    .noneMatch(e -> e != null && e.statusSignal() != null
                            && "model_fallback".equals(e.statusSignal().code())));
        }
    }

    @Test
    void rejectedAdmissionStillEmitsExactlyOneTerminalEvent() {
        try (Fixture f = new Fixture(42L)) {
            f.failChatAfterRunDone(terminal("upstream_5xx", null));
            List<ServerSentEvent<ChatStreamEvent>> events = f.stream();
            List<ChatStreamEvent> finals = events.stream().map(ServerSentEvent::data)
                    .filter(e -> e != null && "final".equals(e.type())).toList();
            assertEquals(1, finals.size(),
                    "admission-rejected terminal failure must still emit exactly one final event");
            assertNotNull(finals.get(0).generationTermination());
            assertEquals("upstream_5xx", finals.get(0).generationTermination().reason());
            assertEquals(1, events.stream().map(ServerSentEvent::data)
                    .filter(e -> e != null && "error".equals(e.type())).count(),
                    "exactly one error event, no double emit");
        }
    }

    @Test
    void preRunTerminalFailureEmitsTerminalEvent() {
        try (Fixture f = new Fixture(null)) {
            f.stubChat(inv -> {
                throw terminal("upstream_5xx", null);
            });
            List<ServerSentEvent<ChatStreamEvent>> events = f.stream();
            List<ChatStreamEvent> finals = events.stream().map(ServerSentEvent::data)
                    .filter(e -> e != null && "final".equals(e.type())).toList();
            assertEquals(1, finals.size(),
                    "terminal failure before runContextRef.set must still emit exactly one final event");
            assertNotNull(finals.get(0).generationTermination());
            assertEquals("upstream_5xx", finals.get(0).generationTermination().reason());
        }
    }

    private static final class Fixture implements AutoCloseable {
        final ChatHistoryService history = mock(ChatHistoryService.class);
        final ChatService chat = mock(ChatService.class);
        final ChatRunRegistry registry;
        final ClientOwnerKeyResolver owners = mock(ClientOwnerKeyResolver.class);
        final ChatApiController controller;
        final AtomicReference<ChatRunExecutionContext> capturedRun = new AtomicReference<>();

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

        /** Begin the run normally, then complete it inside the chat call so admitCall rejects. */
        void failChatAfterRunDone(Throwable failure) {
            doAnswer(inv -> {
                ChatRunRegistry.BeginResult result = (ChatRunRegistry.BeginResult) inv.callRealMethod();
                capturedRun.compareAndSet(null, result.context());
                return result;
            }).when(registry).beginOrJoin(anyLong());
            when(chat.continueChat(any(ChatRequestDto.class), any())).thenAnswer(inv -> {
                ChatRunExecutionContext ctx = capturedRun.get();
                if (ctx != null) {
                    registry.markDone(ctx);
                }
                throw failure;
            });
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
