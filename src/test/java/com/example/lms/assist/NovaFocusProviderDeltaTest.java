package com.example.lms.assist;

import ai.abandonware.nova.orch.llm.OpenAiResponsesChatModel;
import com.example.lms.api.PublicRequestBudgetGuard;
import com.example.lms.dto.ChatRequestDto;
import com.example.lms.llm.TimedChatModelCaller;
import com.example.lms.service.ChatResult;
import com.example.lms.service.ChatService;
import com.example.lms.service.chat.ChatRunExecutionContext;
import com.example.lms.service.chat.ChatRunRegistry;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.sun.net.httpserver.HttpServer;
import dev.langchain4j.data.message.UserMessage;
import java.io.OutputStream;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.List;
import java.util.Map;
import java.util.concurrent.*;
import java.util.concurrent.atomic.*;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.test.util.ReflectionTestUtils;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

/** Local HTTP SSE -> real Nova adapter -> real public projection. No credentials or paid calls.
 * ChatService dispatch and ChatWorkflow finalization are mocked: publication is explicitly admitted.
 * View construction is synthetic; production state transitions and JSON have separate tests.
 */
class NovaFocusProviderDeltaTest {
    private static final String ROUTE = "chatgpt-oauth:gpt-5.6-luna";
    private static final String CORE = "A useful first sentence.";
    private static final String FULL = CORE + " Additional explanation preserves the complete final answer.";
    private static final ObjectMapper JSON = new ObjectMapper();

    private static NovaFocusState.View view(String text, boolean complete) {
        return new NovaFocusState.View("fixture", "activation", "turn", 1, 1, true,
                complete ? "ANSWER_READY" : "THINKING", "", "fixture question", text, "fold",
                complete ? "receipt" : "", 0, "", NovaFocusSettings.defaults().effectivePresentation(),
                false, false, 400, null, complete);
    }

    private static void event(OutputStream out, Map<String, Object> data) throws Exception {
        out.write(("data: " + JSON.writeValueAsString(data) + "\n\n").getBytes(StandardCharsets.UTF_8));
        out.flush();
    }

    @ParameterizedTest
    @ValueSource(strings = {"completed", "contaminated", "failed", "interrupted", "changed", "cancelled"})
    void realProviderDeltaReachesPublicNovaBeforeTerminalAndNeverReplays(String outcome) throws Exception {
        var firstPublic = new CountDownLatch(1);
        var releaseTerminal = new CountDownLatch(1);
        var requests = new AtomicInteger();
        var terminalSent = new AtomicBoolean();
        var wireModel = new AtomicReference<String>();
        var serverError = new AtomicReference<Throwable>();
        var seen = new CopyOnWriteArrayList<NovaFocusState.View>();
        var timings = new AtomicReference<Map<String, Object>>();
        String raw = outcome.equals("contaminated")
                ? CORE + " See https://example.invalid/source. TRACE_JSON:{\"detail\":\"SYNTHETIC_PRIVATE\"}. Hidden tail."
                : FULL;
        var server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        server.createContext("/v1/responses", exchange -> {
            requests.incrementAndGet();
            try {
                wireModel.set(JSON.readTree(exchange.getRequestBody()).path("model").asText());
                exchange.getResponseHeaders().set("Content-Type", "text/event-stream");
                exchange.sendResponseHeaders(200, 0);
                try (var out = exchange.getResponseBody()) {
                    event(out, Map.of("type", "response.reasoning_text.delta", "sequence_number", 1,
                            "delta", "SYNTHETIC_HIDDEN_REASONING"));
                    // One-character provider chunks exercise URL/diagnostic boundaries and duplicate sequence suppression.
                    for (int i = 0; i < raw.length(); i++) {
                        var delta = Map.<String, Object>of("type", "response.output_text.delta",
                                "sequence_number", i + 2, "delta", raw.substring(i, i + 1));
                        event(out, delta);
                        if (i == 4) event(out, delta);
                    }
                    if (!releaseTerminal.await(10, TimeUnit.SECONDS)) throw new IllegalStateException("fixture release missing");
                    if (outcome.equals("interrupted") || outcome.equals("cancelled")) return;
                    terminalSent.set(true);
                    String terminal = outcome.equals("failed") ? "failed" : "completed";
                    var response = terminal.equals("failed")
                            ? Map.<String, Object>of("status", terminal, "error", Map.of("code", "server_error"))
                            : Map.<String, Object>of("status", terminal, "model", "gpt-5.6-luna", "output_text",
                                    outcome.equals("changed") ? "A different final answer." : raw);
                    event(out, Map.of("type", "response." + terminal, "response", response));
                }
            } catch (Throwable failure) {
                if (!outcome.equals("cancelled")) serverError.set(failure);
            } finally { exchange.close(); }
        });
        server.start();
        var registry = new ChatRunRegistry();
        ReflectionTestUtils.setField(registry, "replayCapacity", 32);
        ReflectionTestUtils.setField(registry, "ttlSeconds", 60);
        var chat = mock(ChatService.class);
        var adapter = new NovaFocusAnswerService(chat, mock(PublicRequestBudgetGuard.class), registry);
        var model = new OpenAiResponsesChatModel("http://127.0.0.1:" + server.getAddress().getPort() + "/v1",
                "gpt-5.6-luna", 8_000L, () -> "synthetic-oauth-bearer");
        when(chat.continueChat(any(), isNull(), any())).thenAnswer(call -> {
            ChatRequestDto request = call.getArgument(0);
            assertEquals(ROUTE, request.getModel());
            assertTrue(request.isStrictModelSelection());
            assertFalse(request.isUseWebSearch());
            assertFalse(request.isUseRag());
            assertEquals("FACT", request.getMode());
            var run = ChatRunExecutionContext.current();
            assertTrue(run.foldStreamingRequested());
            try (var permit = run.permitFoldStreaming(true)) {
                var answer = TimedChatModelCaller.chatResponse(model, List.of(UserMessage.from(request.getMessage())),
                        Duration.ofSeconds(8), "chat_draft", ROUTE, null, null);
                return ChatResult.of(answer.aiMessage().text(), answer.modelName(), false);
            }
        });
        var memory = new NovaFocusHistoryService.Context(List.of(), "", List.of(), List.of(),
                new NovaFocusSettings.AnswerSelection(NovaFocusSettings.AnswerSelection.Mode.FIXED, ROUTE),
                0, 400, false, false);
        var pool = Executors.newSingleThreadExecutor();
        try {
            var future = pool.submit(() -> {
                try {
                    return adapter.answerResult(19801L, "Explain a simple general idea", null, null,
                            memory, null, () -> true, text -> {
                                for (String surface : List.of("fold", "lens")) {
                                    var publicView = view(text, false).forTarget(surface);
                                    if (!publicView.answerText().isBlank()) seen.add(publicView);
                                }
                                if (!seen.isEmpty()) firstPublic.countDown();
                            });
                } finally { timings.set(NovaFocusAnswerService.diagnosticTrace()); }
            });
            assertTrue(firstPublic.await(6, TimeUnit.SECONDS), "useful public prefix must arrive from provider deltas");
            assertFalse(terminalSent.get(), "fixture has withheld the provider terminal event");
            assertFalse(future.isDone(), "Nova must still be generating when public text appears");
            for (var shown : seen) {
                assertFalse(shown.answerComplete());
                assertTrue(shown.answerPrefixStable());
                assertTrue(shown.renderReceiptTicket() == null || shown.renderReceiptTicket().isEmpty());
            }
            if (outcome.equals("cancelled")) {
                adapter.cancel(19801L);
                // Keep the HTTP stream open: missing-terminal EOF must not make a no-op cancel pass.
                var failure = assertThrows(ExecutionException.class, () -> future.get(6, TimeUnit.SECONDS));
                Throwable cause = failure;
                while (cause != null && !(cause instanceof CancellationException)) cause = cause.getCause();
                assertNotNull(cause, "the exact run must complete through cancellation, not stream interruption");
                assertFalse(terminalSent.get());
            } else releaseTerminal.countDown();
            if (outcome.equals("completed") || outcome.equals("contaminated")) {
                var result = future.get(6, TimeUnit.SECONDS);
                assertEquals(raw, result.text(), "internal final answer stays complete and exact");
                assertEquals(ROUTE, result.modelOutcome().requestedModel());
                assertEquals("gpt-5.6-luna", result.modelOutcome().effectiveModel());
                assertFalse(result.modelOutcome().isFallback());
                for (String surface : List.of("fold", "lens")) {
                    String finalText = view(result.text(), true).forTarget(surface).answerText();
                    if (outcome.equals("completed")) assertEquals(FULL, finalText);
                    for (var prefix : seen) assertTrue(finalText.startsWith(prefix.answerText()));
                    assertPublic(finalText);
                }
                assertTrue(timings.get().containsKey("focus.stream.finalValidatedMs"));
            } else if (!outcome.equals("cancelled")) {
                assertThrows(ExecutionException.class, () -> future.get(6, TimeUnit.SECONDS));
            }
            for (var shown : seen) assertPublic(shown.answerText());
            assertEquals("gpt-5.6-luna", wireModel.get());
            assertEquals(1, requests.get(), "no retry or model fallback after published text");
            verify(chat, times(1)).continueChat(any(), isNull(), any());
            assertNotNull(timings.get());
            assertTrue(timings.get().containsKey("focus.stream.firstProviderDeltaMs"));
            assertTrue(timings.get().containsKey("focus.stream.firstUsefulPublishedMs"));
            assertNull(serverError.get(), "local SSE fixture completed its protocol");
        } finally {
            releaseTerminal.countDown();
            pool.shutdownNow();
            ReflectionTestUtils.invokeMethod(registry, "shutdown");
            server.stop(0);
        }
    }

    private static void assertPublic(String text) {
        assertTrue(text.startsWith(CORE));
        for (String forbidden : List.of("https", "example.invalid", "TRACE_", "SYNTHETIC_"))
            assertFalse(text.contains(forbidden), forbidden);
    }
}
