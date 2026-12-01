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

import java.nio.charset.StandardCharsets;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

/**
 * TOP3 #2/#3 contracts for the non-stream /chat sync path:
 * #2 a generic RuntimeException escaping POST /api/chat/sync must surface a
 *    classified {status,reasonCode,message} body via the advice layer, and the
 *    body must never carry raw exception text.
 * #3 X-Model-Used must name a model that actually produced the answer; a
 *    failure/terminal DTO with blank modelUsed must not fall back to the
 *    configured default model.
 */
class ChatApiSyncErrorContractTest {
    @AfterEach
    void clearRequestTrace() {
        TraceStore.clear();
        org.slf4j.MDC.clear();
    }

    @Test
    void genericSyncFailureReturnsClassifiedReasonCodeWithoutExceptionText() throws Exception {
        try (Fixture f = new Fixture()) {
            when(f.chat.continueChat(any(ChatRequestDto.class), any()))
                    .thenThrow(new IllegalStateException("synthetic-secret-marker-7f3a"));
            Object advice = newChatApiErrorAdvice();
            assertNotNull(advice, "chat api error advice must exist");
            var mvc = org.springframework.test.web.servlet.setup.MockMvcBuilders
                    .standaloneSetup(f.controller)
                    .setControllerAdvice(advice)
                    .setCustomArgumentResolvers(new org.springframework.security.web.method.annotation.AuthenticationPrincipalArgumentResolver())
                    .build();
            var result = mvc.perform(org.springframework.test.web.servlet.request.MockMvcRequestBuilders
                    .post("/api/chat/sync")
                    .contentType(org.springframework.http.MediaType.APPLICATION_JSON)
                    .content("{\"message\":\"synthetic\",\"sessionId\":42,\"useRag\":false,\"useWebSearch\":false}"))
                    .andReturn();
            assertEquals(500, result.getResponse().getStatus());
            String content = result.getResponse().getContentAsString(StandardCharsets.UTF_8);
            var body = new com.fasterxml.jackson.databind.ObjectMapper().readValue(content, Map.class);
            assertEquals(500, body.get("status"));
            assertEquals("internal_error", body.get("reasonCode"));
            assertTrue(body.get("message") instanceof String && !((String) body.get("message")).isBlank());
            assertFalse(content.contains("synthetic-secret-marker-7f3a"));
        }
    }

    private static Object newChatApiErrorAdvice() {
        try {
            return Class.forName("com.example.lms.api.ChatApiExceptionAdvice")
                    .getDeclaredConstructor().newInstance();
        } catch (ReflectiveOperationException missing) {
            return null;
        }
    }

    @Test
    void terminalSyncResponseWithoutModelOmitsModelUsedHeader() {
        try (Fixture f = new Fixture()) {
            var metadata = dev.langchain4j.model.chat.response.ChatResponseMetadata.builder()
                    .id("resp_no_model")
                    .tokenUsage(new dev.langchain4j.model.output.TokenUsage(3, 2, 5))
                    .finishReason(dev.langchain4j.model.output.FinishReason.LENGTH).build();
            when(f.chat.continueChat(any(ChatRequestDto.class), any()))
                    .thenThrow(new com.example.lms.llm.gateway.LlmResponseTerminalException(
                            "output_limit_reached", com.example.lms.llm.gateway.LlmFailureClass.NONE,
                            "partial text", metadata, "incomplete", "max_output_tokens", null));
            var response = f.controller.chatSync(f.requestDto("ordinary question"), null,
                    new MockHttpServletRequest());
            assertEquals(HttpStatus.OK, response.getStatusCode());
            assertNotNull(response.getBody());
            assertNotNull(response.getBody().getGenerationTermination());
            assertNull(response.getBody().getModelUsed());
            assertNull(response.getHeaders().getFirst("X-Model-Used"),
                    "terminal response must not advertise a model that never answered");
        }
    }

    @Test
    void terminalSyncResponseWithModelKeepsRealModelUsedHeader() {
        try (Fixture f = new Fixture()) {
            var metadata = dev.langchain4j.model.chat.response.ChatResponseMetadata.builder()
                    .id("resp_fixture").modelName("fixture-model")
                    .tokenUsage(new dev.langchain4j.model.output.TokenUsage(3, 2, 5))
                    .finishReason(dev.langchain4j.model.output.FinishReason.LENGTH).build();
            when(f.chat.continueChat(any(ChatRequestDto.class), any()))
                    .thenThrow(new com.example.lms.llm.gateway.LlmResponseTerminalException(
                            "output_limit_reached", com.example.lms.llm.gateway.LlmFailureClass.NONE,
                            "partial text", metadata, "incomplete", "max_output_tokens", null));
            var response = f.controller.chatSync(f.requestDto("ordinary question"), null,
                    new MockHttpServletRequest());
            assertEquals(HttpStatus.OK, response.getStatusCode());
            assertEquals("fixture-model", response.getHeaders().getFirst("X-Model-Used"));
        }
    }

    @Test
    void successfulSyncResponseKeepsModelUsedHeader() {
        try (Fixture f = new Fixture()) {
            var response = f.controller.chatSync(f.requestDto("ordinary question"), null,
                    new MockHttpServletRequest());
            assertEquals(HttpStatus.OK, response.getStatusCode());
            assertEquals("mock-model", response.getHeaders().getFirst("X-Model-Used"));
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
            when(history.appendMessageReturningId(42L, "assistant", "generated answer")).thenReturn(421L);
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
