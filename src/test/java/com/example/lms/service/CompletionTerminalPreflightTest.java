package com.example.lms.service;

import com.example.lms.debug.ai.ChatUsageLedger;
import com.example.lms.dto.ChatRequestDto;
import com.example.lms.guard.KeyResolver;
import com.example.lms.llm.gateway.LlmResponseTerminalException;
import com.example.lms.search.TraceStore;
import dev.langchain4j.data.message.AiMessage;
import dev.langchain4j.data.message.ChatMessage;
import dev.langchain4j.data.message.UserMessage;
import dev.langchain4j.model.chat.ChatModel;
import dev.langchain4j.model.chat.response.ChatResponse;
import dev.langchain4j.model.output.FinishReason;
import java.util.List;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.function.Consumer;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;
import org.junit.jupiter.params.provider.EnumSource;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpStatus;
import org.springframework.mock.env.MockEnvironment;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.web.reactive.function.client.ClientResponse;
import org.springframework.web.reactive.function.client.WebClient;
import reactor.core.publisher.Mono;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

class CompletionTerminalPreflightTest {
    @AfterEach void cleanup() { TraceStore.clear(); }

    @ParameterizedTest
    @CsvSource({"text,length", "text,content_filter", "chat,length", "chat,content_filter",
            "text,stop", "chat,stop", "text,missing", "chat,missing"})
    void legacyCompletionReasonSurvivesActualPreflight(String shape, String reason) {
        var completionCalls = new AtomicInteger();
        var chatCalls = new AtomicInteger();
        var successes = new AtomicInteger();
        var ledger = new ChatUsageLedger();
        String bodyField = shape.equals("text") ? "\"text\":\"synthetic body\""
                : "\"message\":{\"content\":\"synthetic body\"}";
        String finish = reason.equals("missing") ? "" : ",\"finish_reason\":\"" + reason + "\"";
        String body = "{\"id\":\"synthetic-id\",\"model\":\"text-davinci-003\",\"choices\":[{" + bodyField
                + finish + "}],\"usage\":{\"prompt_tokens\":3,\"completion_tokens\":4,\"total_tokens\":7}}";
        ChatWorkflow workflow = workflow(ledger, WebClient.builder().exchangeFunction(request -> {
            assertEquals("/v1/completions", request.url().getPath());
            completionCalls.incrementAndGet();
            return Mono.just(ClientResponse.create(HttpStatus.OK).header(HttpHeaders.CONTENT_TYPE, "application/json")
                    .body(body).build());
        }).build());
        ChatModel chat = new ChatModel() {
            @Override public ChatResponse chat(List<ChatMessage> messages) {
                chatCalls.incrementAndGet();
                return ChatResponse.builder().aiMessage(AiMessage.from("unexpected chat fallback")).build();
            }
        };
        var request = ChatRequestDto.builder().message("synthetic completion probe")
                .model("text-davinci-003").maxTokens(64).build();
        if (reason.equals("length") || reason.equals("content_filter")) {
            var terminal = assertThrows(LlmResponseTerminalException.class, () -> ReflectionTestUtils.invokeMethod(
                    workflow, "callWithRetryReportingSuccess", chat, List.of(UserMessage.from(request.getMessage())),
                    request, (Consumer<Object>) ignored -> successes.incrementAndGet(), false));
            assertEquals(reason.equals("length") ? "output_limit_reached" : "content_filter", terminal.reasonCode());
            assertEquals(reason.equals("length") ? FinishReason.LENGTH : FinishReason.CONTENT_FILTER,
                    terminal.metadata().finishReason());
            assertEquals(7, terminal.metadata().tokenUsage().totalTokenCount());
            if (reason.equals("content_filter")) assertNull(terminal.partialText());
            else assertEquals("synthetic body", terminal.partialText());
            assertEquals(0, successes.get());
        } else {
            String answer = ReflectionTestUtils.invokeMethod(workflow, "callWithRetryReportingSuccess", chat,
                    List.of(UserMessage.from(request.getMessage())), request,
                    (Consumer<Object>) ignored -> successes.incrementAndGet(), false);
            assertEquals("synthetic body", answer);
            assertEquals(1, successes.get());
        }
        assertEquals(1, completionCalls.get());
        assertEquals(0, chatCalls.get(), "typed terminal must survive preflight catch without entering chat");
        var modelUsage = (java.util.Map<?, ?>) ledger.snapshot().get("modelInvocations");
        assertEquals(1L, modelUsage.get("responseReceived"));
        assertEquals(7L, modelUsage.get("providerTotalTokens"));
        if (reason.equals("length") || reason.equals("content_filter"))
            assertNull(modelUsage.get("lastSuccessfulConfiguredCap"));
        else assertEquals(64, modelUsage.get("lastSuccessfulConfiguredCap"));
    }

    private static ChatWorkflow workflow(ChatUsageLedger ledger, WebClient client) {
        ChatWorkflow workflow = mock(ChatWorkflow.class, CALLS_REAL_METHODS);
        ReflectionTestUtils.setField(workflow, "llmProvider", "openai");
        ReflectionTestUtils.setField(workflow, "defaultModel", "text-davinci-003");
        ReflectionTestUtils.setField(workflow, "llmTimeoutSeconds", 2);
        ReflectionTestUtils.setField(workflow, "requestedModelTimeoutSeconds", 2);
        ReflectionTestUtils.setField(workflow, "llmMaxAttempts", 3);
        ReflectionTestUtils.setField(workflow, "llmBackoffMs", 0L);
        ReflectionTestUtils.setField(workflow, "llmRetryMaxTotalMs", 5000L);
        ReflectionTestUtils.setField(workflow, "openAiFallbackToCompletions", true);
        ReflectionTestUtils.setField(workflow, "openAiFallbackToResponses", true);
        ReflectionTestUtils.setField(workflow, "env", new MockEnvironment()
                .withProperty("llm.base-url-openai", "http://synthetic.invalid/v1"));
        KeyResolver resolver = mock(KeyResolver.class);
        when(resolver.resolveOpenAiApiKeyStrict()).thenReturn("synthetic-placeholder");
        ReflectionTestUtils.setField(workflow, "keyResolver", resolver);
        ReflectionTestUtils.setField(workflow, "openaiWebClient", client);
        ReflectionTestUtils.setField(workflow, "chatUsageLedger", ledger);
        return workflow;
    }

    @ParameterizedTest @EnumSource(value = FinishReason.class, names = {"LENGTH", "CONTENT_FILTER"})
    void mainProviderTerminalCannotBecomeAnEndpointRetry(FinishReason reason) {
        var completionCalls = new AtomicInteger();
        var primaryCalls = new AtomicInteger();
        var successes = new AtomicInteger();
        ChatWorkflow workflow = workflow(new ChatUsageLedger(), WebClient.builder().exchangeFunction(request -> {
            completionCalls.incrementAndGet();
            return Mono.just(ClientResponse.create(HttpStatus.OK).header(HttpHeaders.CONTENT_TYPE, "application/json")
                    .body("{\"choices\":[{\"text\":\"unexpected endpoint fallback\"}]}").build());
        }).build());
        ChatModel primary = new ChatModel() {
            @Override public ChatResponse chat(List<ChatMessage> messages) {
                primaryCalls.incrementAndGet();
                return ChatResponse.builder().aiMessage(AiMessage.from("synthetic primary partial"))
                        .finishReason(reason).build();
            }
        };
        var request = ChatRequestDto.builder().message("synthetic workflow terminal probe")
                .model("gemini-synthetic").maxTokens(64).build();
        var terminal = assertThrows(LlmResponseTerminalException.class, () -> ReflectionTestUtils.invokeMethod(
                workflow, "callWithRetryReportingSuccess", primary, List.of(UserMessage.from(request.getMessage())),
                request, (Consumer<Object>) ignored -> successes.incrementAndGet(), false));
        assertEquals(reason, terminal.metadata().finishReason());
        assertEquals(1, primaryCalls.get());
        assertEquals(0, completionCalls.get());
        assertEquals(0, successes.get());
    }
}
