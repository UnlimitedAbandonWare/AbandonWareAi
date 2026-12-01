package com.example.lms.service.verification;

import ai.abandonware.nova.orch.aop.LlmRouterAspect;
import dev.langchain4j.data.message.AiMessage;
import dev.langchain4j.data.message.ChatMessage;
import dev.langchain4j.model.chat.ChatModel;
import dev.langchain4j.model.chat.response.ChatResponse;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.core.env.StandardEnvironment;
import org.springframework.test.util.ReflectionTestUtils;

import java.util.List;
import java.util.concurrent.atomic.AtomicInteger;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

/**
 * API-first lane regression for the bounded status-judge call inside the final
 * answer verification chain: the local judgeChatModel must run only as the
 * last-resort fallback when the API lane is absent, disabled or failed.
 */
class FactStatusClassifierApiLaneTest {

    private static final String QUESTION = "question text sample";
    private static final String CONTEXT =
            "question text sample appears in this evidence line. "
                    + "More supporting lines follow to exceed the eighty character minimum gate comfortably.";
    private static final String DRAFT = "draft answer text";

    @Test
    void apiLaneUsedWhenRouterAvailable() {
        CountingModel judge = new CountingModel("CORRECTED");
        CountingModel api = new CountingModel("PASS");
        FakeRouter router = new FakeRouter(api, false);
        FactStatusClassifier service = service(judge);
        ReflectionTestUtils.setField(service, "llmRouterAspect", router);

        FactVerificationStatus status = service.classify(QUESTION, CONTEXT, DRAFT, "model");

        assertEquals(FactVerificationStatus.PASS, status);
        assertEquals(1, router.calls.get());
        assertEquals(0, judge.calls.get(),
                "local judgeChatModel must not be called when the API lane succeeds");
    }

    @Test
    void apiFailureFallsBackToLocalJudge() {
        CountingModel judge = new CountingModel("CORRECTED");
        FakeRouter router = new FakeRouter(null, true);
        FactStatusClassifier service = service(judge);
        ReflectionTestUtils.setField(service, "llmRouterAspect", router);

        FactVerificationStatus status = service.classify(QUESTION, CONTEXT, DRAFT, "model");

        assertEquals(FactVerificationStatus.CORRECTED, status);
        assertEquals(1, router.calls.get());
        assertEquals(1, judge.calls.get(),
                "local judge must remain the fallback after API failure");
    }

    @Test
    void apiFirstDisabledKeepsLocalOnly() {
        CountingModel judge = new CountingModel("CORRECTED");
        FakeRouter router = new FakeRouter(new CountingModel("PASS"), false);
        FactStatusClassifier service = service(judge);
        ReflectionTestUtils.setField(service, "llmRouterAspect", router);
        ReflectionTestUtils.setField(service, "factStatusApiFirstEnabled", false);

        FactVerificationStatus status = service.classify(QUESTION, CONTEXT, DRAFT, "model");

        assertEquals(FactVerificationStatus.CORRECTED, status);
        assertEquals(0, router.calls.get());
        assertEquals(1, judge.calls.get());
    }

    @Test
    void routerAbsentKeepsLocalOnly() {
        CountingModel judge = new CountingModel("CORRECTED");
        FactStatusClassifier service = service(judge);

        FactVerificationStatus status = service.classify(QUESTION, CONTEXT, DRAFT, "model");

        assertEquals(FactVerificationStatus.CORRECTED, status);
        assertEquals(1, judge.calls.get());
    }

    @SuppressWarnings("unchecked")
    private static FactStatusClassifier service(ChatModel judge) {
        ObjectProvider<ChatModel> provider = mock(ObjectProvider.class);
        when(provider.getIfAvailable()).thenReturn(judge);
        return new FactStatusClassifier(provider);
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
