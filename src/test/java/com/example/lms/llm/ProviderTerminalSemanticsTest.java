package com.example.lms.llm;

import com.example.lms.debug.ai.ChatUsageLedger;
import com.example.lms.llm.gateway.LlmResponseTerminalException;
import com.example.lms.search.TraceStore;
import dev.langchain4j.data.message.AiMessage;
import dev.langchain4j.data.message.UserMessage;
import dev.langchain4j.model.chat.ChatModel;
import dev.langchain4j.model.chat.request.ChatRequest;
import dev.langchain4j.model.chat.response.ChatResponse;
import dev.langchain4j.model.output.FinishReason;
import dev.langchain4j.model.output.TokenUsage;
import java.time.Duration;
import java.util.List;
import java.util.concurrent.atomic.AtomicInteger;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;
import org.junit.jupiter.params.provider.EnumSource;
import static org.junit.jupiter.api.Assertions.*;

class ProviderTerminalSemanticsTest {
    @AfterEach void cleanup() {
        TraceStore.clear();
        assertTrue(TimedChatModelCaller.shutdownSharedExecutorForTest(1000));
    }

    @ParameterizedTest
    @CsvSource({"gpt-5.6-sol,CONTENT_FILTER", "gemini-synthetic,CONTENT_FILTER", "gemini-synthetic,LENGTH"})
    void mainAnswerTerminalIsNotACompletedSuccess(String modelId, FinishReason reason) {
        var calls = new AtomicInteger();
        var usage = new ChatUsageLedger();
        var attempt = usage.beginModelInvocation(ChatUsageLedger.ModelPurpose.PRIMARY,
                ChatUsageLedger.ConfiguredCap.explicit(null, 64, 64,
                        ChatUsageLedger.ParameterKind.MAX_TOKENS, ChatUsageLedger.CapSource.COMPLETIONS_FALLBACK));
        ChatModel model = counted(calls, reason);
        var terminal = assertThrows(LlmResponseTerminalException.class,
                () -> TimedChatModelCaller.chatResponse(model, List.of(UserMessage.from("synthetic terminal probe")),
                        Duration.ofSeconds(2), "chat_draft", modelId, attempt, null));
        assertEquals(1, calls.get(), "terminal must not trigger another provider entry");
        assertEquals(reason, terminal.metadata().finishReason());
        assertEquals(7, terminal.metadata().tokenUsage().totalTokenCount());
        assertEquals(reason == FinishReason.LENGTH ? "output_limit_reached" : "content_filter", terminal.reasonCode());
        if (reason == FinishReason.CONTENT_FILTER) assertNull(terminal.partialText());
        else assertEquals("synthetic response", terminal.partialText());
        var ledger = (java.util.Map<?, ?>) usage.snapshot().get("modelInvocations");
        assertEquals(1L, ledger.get("responseReceived"));
        assertEquals(7L, ledger.get("providerTotalTokens"));
        assertNull(ledger.get("lastSuccessfulConfiguredCap"));
        assertNull(TraceStore.get("llm.call.responseModel"));
    }

    @ParameterizedTest @EnumSource(value = FinishReason.class, names = {"STOP", "LENGTH", "CONTENT_FILTER"})
    void judgeReceiptRemainsAvailableWithoutAnswerContinuation(FinishReason reason) throws Exception {
        var calls = new AtomicInteger();
        var observation = JudgeCallObservation.start("claim_judgment");
        var response = TimedChatModelCaller.chatResponse(counted(calls, reason),
                List.of(UserMessage.from("synthetic judge probe")), Duration.ofSeconds(2),
                "judge", "gpt-5.6-sol", observation);
        assertEquals(reason, response.finishReason());
        assertEquals(1, calls.get());
    }

    @ParameterizedTest @CsvSource({"gpt-5.6-sol", "gemini-synthetic"})
    void stopRemainsOneSuccessfulCall(String modelId) throws Exception {
        var calls = new AtomicInteger();
        var response = TimedChatModelCaller.chatResponse(counted(calls, FinishReason.STOP),
                List.of(UserMessage.from("synthetic stop probe")), Duration.ofSeconds(2),
                "chat_draft", modelId, null, null);
        assertEquals("synthetic response", response.aiMessage().text());
        assertEquals(FinishReason.STOP, response.finishReason());
        assertEquals(1, calls.get());
    }

    private static ChatModel counted(AtomicInteger calls, FinishReason reason) {
        return new ChatModel() {
            @Override public ChatResponse doChat(ChatRequest request) {
                calls.incrementAndGet();
                return ChatResponse.builder().aiMessage(AiMessage.from("synthetic response"))
                        .modelName("synthetic-model").finishReason(reason).tokenUsage(new TokenUsage(3, 4)).build();
            }
        };
    }

    @Test void eligibleLengthThenStopRemainsSuccessfulWithCombinedUsage() throws Exception {
        var calls = new AtomicInteger();
        var usage = new ChatUsageLedger();
        var attempt = usage.beginModelInvocation(ChatUsageLedger.ModelPurpose.PRIMARY,
                ChatUsageLedger.ConfiguredCap.explicit(null, 64, 64,
                        ChatUsageLedger.ParameterKind.MAX_TOKENS, ChatUsageLedger.CapSource.COMPLETIONS_FALLBACK));
        ChatModel model = new ChatModel() {
            @Override public ChatResponse doChat(ChatRequest request) {
                int number = calls.incrementAndGet();
                if (number == 2) assertEquals(4096, request.parameters().maxOutputTokens());
                return ChatResponse.builder().aiMessage(AiMessage.from(number == 1 ? "prefix " : "tail"))
                        .modelName("synthetic-model").finishReason(number == 1 ? FinishReason.LENGTH : FinishReason.STOP)
                        .tokenUsage(new TokenUsage(3, 4)).build();
            }
        };
        var response = TimedChatModelCaller.chatResponse(model, List.of(UserMessage.from("synthetic continuation probe")),
                Duration.ofSeconds(2), "chat_draft", "gpt-5.6-sol", attempt, null);
        assertEquals(2, calls.get());
        assertEquals("prefix tail", response.aiMessage().text());
        assertEquals(FinishReason.STOP, response.finishReason());
        assertEquals(14, response.tokenUsage().totalTokenCount());
        var modelUsage = (java.util.Map<?, ?>) usage.snapshot().get("modelInvocations");
        assertEquals(14L, modelUsage.get("providerTotalTokens"));
        assertEquals(64, modelUsage.get("lastSuccessfulConfiguredCap"));
    }

    @Test void ineligibleLengthWithToolRequestsRetainsTheToolReceipt() throws Exception {
        var calls = new AtomicInteger();
        var toolMessage = AiMessage.from("tool prefix", List.of(dev.langchain4j.agent.tool.ToolExecutionRequest.builder()
                .id("synthetic-tool").name("lookup").arguments("{}").build()));
        ChatModel model = new ChatModel() {
            @Override public ChatResponse doChat(ChatRequest request) {
                calls.incrementAndGet();
                return ChatResponse.builder().aiMessage(toolMessage).finishReason(FinishReason.LENGTH).build();
            }
        };
        var response = TimedChatModelCaller.chatResponse(model, List.of(UserMessage.from("synthetic tool probe")),
                Duration.ofSeconds(2), "chat_draft", "gemini-synthetic", null, null);
        assertSame(toolMessage, response.aiMessage());
        assertEquals(1, calls.get());
    }
}
