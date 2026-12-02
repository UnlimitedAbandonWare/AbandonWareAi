package com.example.lms.service;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

import com.example.lms.service.ChatGptOAuthRecoveryOperations.Caller;
import com.example.lms.service.ChatGptOAuthRecoveryOperations.ExistingLoginFlow;
import com.example.lms.service.ChatGptOAuthRecoveryOperations.Handle;
import com.example.lms.service.ChatGptOAuthRecoveryOperations.Phase;
import com.example.lms.service.ChatGptOAuthRecoveryOperations.Progress;
import com.example.lms.service.ChatGptOAuthRecoveryOperations.Reason;
import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.time.ZoneOffset;
import java.util.concurrent.atomic.AtomicInteger;
import org.junit.jupiter.api.Test;

class ChatGptOAuthReauthSingleFlightTest {
    private static final Caller CALLER = new Caller("0".repeat(64), "1".repeat(64), true);

    @Test
    void secondStartReusesInFlightOperationWithoutStartingFlowAgain() {
        FakeExistingLoginFlow flow = new FakeExistingLoginFlow();
        ChatGptOAuthRecoveryOperations operations = new ChatGptOAuthRecoveryOperations(
                Clock.fixed(Instant.parse("2026-11-29T00:00:00Z"), ZoneOffset.UTC),
                Duration.ofMinutes(5), flow);

        var first = operations.start(CALLER);
        var second = operations.start(CALLER);

        assertEquals(1, flow.startCalls.get(), "duplicate start must not launch another login flow");
        assertNotNull(first.operationId());
        assertEquals(first.operationId(), second.operationId(), "duplicate start must reuse the in-flight operation");
        assertEquals(Phase.WAITING_FOR_USER.name(), second.phase());
        assertFalse(second.canStart(), "an in-flight operation must keep single-flight occupancy");
        assertTrue(second.canCancel(), "the reused in-flight operation must remain cancellable");
    }

    private static final class FakeExistingLoginFlow implements ExistingLoginFlow {
        private final AtomicInteger startCalls = new AtomicInteger();

        @Override
        public boolean canManage(Caller caller) {
            return true;
        }

        @Override
        public Handle start(Caller caller, String operationId) {
            startCalls.incrementAndGet();
            return new Handle() {
                @Override
                public Progress poll() {
                    return new Progress(Phase.WAITING_FOR_USER, Reason.NONE);
                }

                @Override
                public boolean cancel() {
                    return true;
                }
            };
        }
    }
}
