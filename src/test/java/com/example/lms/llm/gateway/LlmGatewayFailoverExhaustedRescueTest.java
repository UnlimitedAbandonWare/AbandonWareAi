package com.example.lms.llm.gateway;

import org.junit.jupiter.api.Test;
import org.springframework.http.HttpHeaders;
import org.springframework.web.reactive.function.client.WebClientResponseException;

import java.nio.charset.StandardCharsets;

import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * gemcue-rescue-0715: a bounded failover chain that produced no answer
 * (failover_exhausted) must not veto the degraded-answer rescue unless a
 * harder non-replayable marker is also present. This is the predicate behind
 * the ChatWorkflow draft catch gate.
 */
class LlmGatewayFailoverExhaustedRescueTest {

    private static LlmGatewayException prewireDenial() {
        return new LlmGatewayException(
                "Route is waiting for Retry-After",
                LlmFailureClass.RATE_LIMIT_COOLDOWN,
                "retry_after_cooldown");
    }

    private static LlmGatewayException exhausted(Throwable cause) {
        LlmGatewayException wrapped = new LlmGatewayException(
                "Bounded inference routes exhausted",
                LlmFailureClass.RATE_LIMIT_COOLDOWN,
                "failover_exhausted");
        wrapped.initCause(cause);
        return wrapped;
    }

    @Test
    void prewireDenialExhaustionStaysNonReplayableButRescuable() {
        Throwable chain = exhausted(prewireDenial());
        // The exhaustion marker itself remains non-replayable: callers must not
        // replay the same bounded chain. Regression guard for classifier:68.
        assertTrue(LlmGatewayFailureClassifier.hasNonReplayableReason(chain));
        // ...but it is the ONLY non-replayable marker, so the degraded-answer
        // rescue (local-lite/evidence) may still run.
        assertTrue(LlmGatewayFailureClassifier.isFailoverExhaustedOnly(chain));
        // The ChatWorkflow gate predicate: non-replayable AND NOT
        // failover-exhausted-only -> must evaluate false for a pure breaker-skip.
        assertFalse(LlmGatewayFailureClassifier.hasNonReplayableReason(chain)
                && !LlmGatewayFailureClassifier.isFailoverExhaustedOnly(chain));
    }

    @Test
    void exhaustionWithQuotaCauseStaysHardTerminal() {
        String quota = "{\"error\":{\"code\":\"insufficient_quota\"}}";
        Throwable http = new dev.langchain4j.exception.HttpException(429, quota);
        Throwable chain = exhausted(http);
        assertTrue(LlmGatewayFailureClassifier.hasNonReplayableReason(chain));
        assertFalse(LlmGatewayFailureClassifier.isFailoverExhaustedOnly(chain));
        assertTrue(LlmGatewayFailureClassifier.hasNonReplayableReason(chain)
                && !LlmGatewayFailureClassifier.isFailoverExhaustedOnly(chain));
    }

    @Test
    void exhaustionWithWebQuotaCauseStaysHardTerminal() {
        String quota = "{\"error\":{\"code\":\"insufficient_quota\"}}";
        Throwable web = WebClientResponseException.create(429, "Too Many Requests",
                HttpHeaders.EMPTY, quota.getBytes(StandardCharsets.UTF_8), StandardCharsets.UTF_8);
        Throwable chain = exhausted(web);
        assertTrue(LlmGatewayFailureClassifier.hasNonReplayableReason(chain));
        assertFalse(LlmGatewayFailureClassifier.isFailoverExhaustedOnly(chain));
    }

    @Test
    void exhaustionWithUncertainExecutionStaysHardTerminal() {
        Throwable uncertain = new LlmGatewayException(
                "Provider execution is unconfirmed",
                LlmFailureClass.PROVIDER_ERROR,
                "provider_execution_uncertain");
        Throwable chain = exhausted(uncertain);
        assertTrue(LlmGatewayFailureClassifier.hasNonReplayableReason(chain));
        assertFalse(LlmGatewayFailureClassifier.isFailoverExhaustedOnly(chain));
    }

    @Test
    void exhaustionWithTerminalResponseStaysHardTerminal() {
        Throwable terminal = new LlmResponseTerminalException(
                "incomplete", LlmFailureClass.STREAM_ERROR,
                "partial", null, "incomplete", "output_truncated", "provider");
        Throwable chain = exhausted(terminal);
        assertTrue(LlmGatewayFailureClassifier.hasNonReplayableReason(chain));
        assertFalse(LlmGatewayFailureClassifier.isFailoverExhaustedOnly(chain));
    }

    @Test
    void plainProviderErrorWithoutExhaustionMarkerIsNotExempt() {
        Throwable raw = new dev.langchain4j.exception.HttpException(500, "synthetic upstream");
        assertFalse(LlmGatewayFailureClassifier.hasNonReplayableReason(raw));
        assertFalse(LlmGatewayFailureClassifier.isFailoverExhaustedOnly(raw));
    }

    @Test
    void nestedExhaustionBelowWrappersStillCounts() {
        Throwable chain = new IllegalStateException("outer",
                exhausted(new IllegalStateException("mid", prewireDenial())));
        assertTrue(LlmGatewayFailureClassifier.hasNonReplayableReason(chain));
        assertTrue(LlmGatewayFailureClassifier.isFailoverExhaustedOnly(chain));
    }
}
