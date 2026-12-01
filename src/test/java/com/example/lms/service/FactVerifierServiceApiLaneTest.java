package com.example.lms.service;

import ai.abandonware.nova.orch.aop.LlmRouterAspect;
import com.example.lms.prompt.PromptBuilder;
import com.example.lms.service.rag.guard.EvidenceGate;
import com.example.lms.service.verification.ClaimVerifierService;
import com.example.lms.service.verification.FactStatusClassifier;
import com.example.lms.service.verification.SourceAnalyzerService;
import dev.langchain4j.data.message.AiMessage;
import dev.langchain4j.data.message.ChatMessage;
import dev.langchain4j.model.chat.ChatModel;
import dev.langchain4j.model.chat.response.ChatResponse;
import org.junit.jupiter.api.Test;
import org.springframework.core.env.StandardEnvironment;
import org.springframework.test.util.ReflectionTestUtils;

import java.util.List;
import java.util.concurrent.atomic.AtomicInteger;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.mockito.Mockito.mock;

/**
 * API-first lane regression for the bounded meta-verify/correction calls inside
 * the final answer verification chain: the local highModel must run only as the
 * last-resort fallback when the API lane is absent, disabled or failed.
 */
class FactVerifierServiceApiLaneTest {

    @Test
    void apiLaneUsedWhenRouterAvailable() {
        CountingModel local = new CountingModel("CONSISTENT");
        CountingModel api = new CountingModel("CONSISTENT");
        FakeRouter router = new FakeRouter(api, false);
        FactVerifierService service = service(local);
        ReflectionTestUtils.setField(service, "llmRouterAspect", router);

        String out = ReflectionTestUtils.invokeMethod(service, "callChatModel", "prompt");

        assertEquals("CONSISTENT", out);
        assertEquals(1, router.calls.get());
        assertEquals(0, local.calls.get(),
                "local highModel must not be called when the API lane succeeds");
    }

    @Test
    void apiFailureFallsBackToLocalJudge() {
        CountingModel local = new CountingModel("CONSISTENT");
        FakeRouter router = new FakeRouter(null, true);
        FactVerifierService service = service(local);
        ReflectionTestUtils.setField(service, "llmRouterAspect", router);

        String out = ReflectionTestUtils.invokeMethod(service, "callChatModel", "prompt");

        assertEquals("CONSISTENT", out);
        assertEquals(1, router.calls.get());
        assertEquals(1, local.calls.get(),
                "local highModel must remain the fallback after API failure");
    }

    @Test
    void apiFirstDisabledKeepsLocalOnly() {
        CountingModel local = new CountingModel("CONSISTENT");
        FakeRouter router = new FakeRouter(new CountingModel("CONSISTENT"), false);
        FactVerifierService service = service(local);
        ReflectionTestUtils.setField(service, "llmRouterAspect", router);
        ReflectionTestUtils.setField(service, "factVerifyApiFirstEnabled", false);

        String out = ReflectionTestUtils.invokeMethod(service, "callChatModel", "prompt");

        assertEquals("CONSISTENT", out);
        assertEquals(0, router.calls.get());
        assertEquals(1, local.calls.get());
    }

    @Test
    void routerAbsentKeepsLocalOnly() {
        CountingModel local = new CountingModel("CONSISTENT");
        FactVerifierService service = service(local);

        String out = ReflectionTestUtils.invokeMethod(service, "callChatModel", "prompt");

        assertEquals("CONSISTENT", out);
        assertEquals(1, local.calls.get());
    }

    private static FactVerifierService service(ChatModel verifier) {
        return new FactVerifierService(verifier,
                mock(FactStatusClassifier.class),
                mock(SourceAnalyzerService.class),
                mock(ClaimVerifierService.class),
                mock(EvidenceGate.class),
                mock(PromptBuilder.class));
    }

    private static final class FakeRouter extends LlmRouterAspect {
        private final ChatModel model;
        private final boolean throwing;
        private final AtomicInteger calls = new AtomicInteger();

        private FakeRouter(ChatModel model, boolean throwing) {
            super(new StandardEnvironment(), null, null, null, null);
            this.model = model;
            this.throwing = throwing;
        }

        @Override
        public ChatModel apiAttempt(String routeKey, int timeoutMs, int maxTokens) {
            calls.incrementAndGet();
            if (throwing) {
                throw new IllegalStateException("api_route_unavailable");
            }
            return model;
        }
    }

    private static final class CountingModel implements ChatModel {
        private final List<String> responses;
        private final AtomicInteger calls = new AtomicInteger();

        private CountingModel(String... responses) {
            this.responses = List.of(responses);
        }

        @Override
        public ChatResponse chat(ChatMessage... messages) {
            return next();
        }

        @Override
        public ChatResponse chat(List<ChatMessage> messages) {
            return next();
        }

        private ChatResponse next() {
            int index = Math.min(calls.getAndIncrement(), responses.size() - 1);
            return ChatResponse.builder()
                    .aiMessage(AiMessage.from(responses.get(index)))
                    .build();
        }
    }
}
