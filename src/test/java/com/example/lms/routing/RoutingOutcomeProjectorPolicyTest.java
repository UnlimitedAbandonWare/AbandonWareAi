package com.example.lms.routing;

import com.example.lms.llm.ModelSelectionException;
import com.example.lms.llm.gateway.LlmFailureClass;
import com.example.lms.llm.gateway.LlmGatewayException;
import org.junit.jupiter.api.Test;

import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

class RoutingOutcomeProjectorPolicyTest {
    private static final RoutingProfile.Role ROLE = RoutingProfile.Role.MAIN_DEFAULT;
    private static final RunRoutingSnapshot SNAPSHOT =
            new RunRoutingSnapshot(1, 7L, "a".repeat(64), true, true, Map.of(), "configured");

    @Test
    void preservesBoundedReasonsOnTheObservedRole() {
        for (String code : List.of("chat_oauth_required", "chat_oauth_only_transport_rejected",
                "rate_limited", "quota_exceeded", "provider_unauthorized", "provider_not_configured",
                "backend_timeout", "fallback_applied", "generation_failed", "not_observed")) {
            var outcome = projectedRole(List.of(observation(code)));
            assertEquals(code, outcome.reasonCode());
            assertEquals(Integer.valueOf(1), outcome.attemptCount());
            assertEquals(Integer.valueOf(0), outcome.extraFallbackCallCount());
        }
    }

    @Test
    void suppressesUnexpectedAndMissingReasons() {
        assertEquals("not_observed", projectedRole(List.of(observation("unclassified_reason"))).reasonCode());
        assertEquals("not_observed", projectedRole(List.of(observation(null))).reasonCode());
        assertEquals("not_observed", projectedRole(List.of()).reasonCode());
    }

    @Test
    void reportsOAuthPolicyRejectionsAsConnectionRequirements() {
        for (String code : List.of("chat_oauth_required", "chat_oauth_only_transport_rejected")) {
            var cause = new LlmGatewayException("test rejection", LlmFailureClass.AUTH_MISSING, code);
            var wrapped = new IllegalStateException(cause);
            var failure = ModelSelectionException.failure(wrapped);
            assertEquals(code, failure.code());
            assertEquals(code, ModelSelectionException.streamFailureCode(wrapped));
            assertTrue(failure.userMessage().contains("ChatGPT OAuth 연결이 필요합니다"));
            assertFalse(failure.userMessage().contains("API"));
        }
    }

    private static RoutingInvocation.Observation observation(String reason) {
        return new RoutingInvocation.Observation(ROLE, 1, 0, null, null, reason, false);
    }

    private static RoutingOutcomeProjector.RoleOutcome projectedRole(List<RoutingInvocation.Observation> observations) {
        return RoutingOutcomeProjector.project(SNAPSHOT, observations, null).roles().stream()
                .filter(outcome -> outcome.role() == ROLE)
                .findFirst()
                .orElseThrow();
    }
}
