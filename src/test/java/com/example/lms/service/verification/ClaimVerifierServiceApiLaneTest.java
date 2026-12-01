package com.example.lms.service.verification;

import ai.abandonware.nova.orch.aop.LlmRouterAspect;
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
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * API-first lane regression for the bounded claim-judge aux calls inside the
 * final answer verification chain: the local judgeChatModel must run only as
 * the last-resort fallback when the API lane is absent, disabled or failed.
 */
class ClaimVerifierServiceApiLaneTest {

    @Test
    void apiLaneUsedWhenRouterAvailable() {
        CountingModel judge = new CountingModel("[\"A factual claim.\"]", "[true]");
        CountingModel apiModel = new CountingModel("[\"A factual claim.\"]", "[true]");
        FakeRouter router = new FakeRouter(apiModel, false);
        ClaimVerifierService service = service(judge);
        ReflectionTestUtils.setField(service, "llmRouterAspect", router);

        ClaimVerifierService.VerificationResult result =
                service.verifyClaims("A factual claim.", "A factual claim.", "model");

        assertTrue(result.outcomeKnown());
        assertEquals(0, judge.calls.get(),
                "local judgeChatModel must not be called when the API lane succeeds");
        assertEquals(2, router.calls.get(),
                "claim extraction + judgment must both take the API lane");
    }

    @Test
    void apiFailureFallsBackToLocalJudge() {
        CountingModel judge = new CountingModel("[\"A factual claim.\"]", "[true]");
        FakeRouter router = new FakeRouter(null, true);
        ClaimVerifierService service = service(judge);
        ReflectionTestUtils.setField(service, "llmRouterAspect", router);

        ClaimVerifierService.VerificationResult result =
                service.verifyClaims("A factual claim.", "A factual claim.", "model");

        assertTrue(result.outcomeKnown());
        assertEquals(2, router.calls.get());
        assertEquals(2, judge.calls.get(), "local judge must remain the fallback after API failure");
    }

    @Test
    void apiFirstDisabledKeepsLocalOnly() {
        CountingModel judge = new CountingModel("[\"A factual claim.\"]", "[true]");
        FakeRouter router = new FakeRouter(new CountingModel("[\"A factual claim.\"]", "[true]"), false);
        ClaimVerifierService service = service(judge);
        ReflectionTestUtils.setField(service, "llmRouterAspect", router);
        ReflectionTestUtils.setField(service, "claimVerifyApiFirstEnabled", false);

        ClaimVerifierService.VerificationResult result =
                service.verifyClaims("A factual claim.", "A factual claim.", "model");

        assertTrue(result.outcomeKnown());
        assertEquals(0, router.calls.get());
        assertEquals(2, judge.calls.get());
    }

    @Test
    void routerAbsentKeepsLocalOnly() {
        CountingModel judge = new CountingModel("[\"A factual claim.\"]", "[true]");
        ClaimVerifierService service = service(judge);

        ClaimVerifierService.VerificationResult result =
                service.verifyClaims("A factual claim.", "A factual claim.", "model");

        assertTrue(result.outcomeKnown());
        assertEquals(2, judge.calls.get());
    }

    private static ClaimVerifierService service(ChatModel judge) {
        return new ClaimVerifierService(judge, null, null, null);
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
