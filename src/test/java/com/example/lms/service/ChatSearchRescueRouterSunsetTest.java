package com.example.lms.service;

import com.example.lms.agent.search.GrokCliSunsetPolicy;
import com.example.lms.service.ChatSearchRescueRouter.Outcome;
import com.example.lms.service.ChatSearchRescueRouter.Provider;
import com.example.lms.service.ChatSearchRescueRouter.Reply;
import org.junit.jupiter.api.Test;
import org.springframework.mock.env.MockEnvironment;

import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.time.ZoneId;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;

import static org.junit.jupiter.api.Assertions.*;

class ChatSearchRescueRouterSunsetTest {

    private static final Instant PRE_KST = Instant.parse("2026-12-12T14:59:59Z");
    private static final Instant AT_KST = Instant.parse("2026-12-12T15:00:00Z");

    @Test
    void grokAvailablePreCutoffUnavailableAndPostCutoffExcluded() {
        var grokCalls = new AtomicInteger();

        // 1. Pre-cutoff: Gemini fails with quota, Grok available -> succeeds via GROK_CLI
        var preRouter = new ChatSearchRescueRouter(Clock.fixed(PRE_KST, ZoneId.of("Asia/Seoul")), new MockEnvironment());
        var preDecision = preRouter.search(true, () -> 5_000L,
                rem -> Reply.failure(Outcome.QUOTA_EXCEEDED),
                rem -> {
                    grokCalls.incrementAndGet();
                    return new Reply(Outcome.ACCEPTED, null, true, 2);
                });
        assertEquals(Provider.GROK_CLI, preDecision.selected());
        assertEquals(1, grokCalls.get());

        // 2. Pre-cutoff unavailable: Gemini fails with quota, Grok unavailable (RATE_LIMITED) -> no infinite retry, records attempt
        var unavailableCalls = new AtomicInteger();
        var unavailableDecision = preRouter.search(true, () -> 5_000L,
                rem -> Reply.failure(Outcome.QUOTA_EXCEEDED),
                rem -> {
                    unavailableCalls.incrementAndGet();
                    return Reply.failure(Outcome.RATE_LIMITED);
                });
        assertNull(unavailableDecision.selected());
        assertEquals(1, unavailableCalls.get());
        assertTrue(unavailableDecision.attempts().stream()
                .anyMatch(a -> a.provider() == Provider.GROK_CLI && a.outcome() == Outcome.RATE_LIMITED && a.backendInvoked()));

        // 3. Post-cutoff (2026-12-13 00:00 KST): Grok auto-disabled, Gemini Flash handles cleanly
        var postRouter = new ChatSearchRescueRouter(Clock.fixed(AT_KST, ZoneId.of("Asia/Seoul")), new MockEnvironment());
        assertTrue(postRouter.grokSunsetEvaluation().autoDisabled());
        var postGrokCalls = new AtomicInteger();
        var postDecision = postRouter.search(true, () -> 5_000L,
                rem -> Reply.failure(Outcome.QUOTA_EXCEEDED),
                rem -> {
                    postGrokCalls.incrementAndGet();
                    return new Reply(Outcome.ACCEPTED, null, true, 2);
                });
        assertNull(postDecision.selected());
        assertEquals(0, postGrokCalls.get());
        assertTrue(postDecision.attempts().stream()
                .anyMatch(a -> a.provider() == Provider.GROK_CLI && a.outcome() == Outcome.SUNSET_DISABLED && !a.backendInvoked()));

        // Gemini Flash succeeds when healthy post-cutoff
        var flashDecision = postRouter.search(true, () -> 5_000L,
                rem -> new Reply(Outcome.ACCEPTED, null, true, 3),
                rem -> {
                    postGrokCalls.incrementAndGet();
                    return new Reply(Outcome.ACCEPTED, null, true, 1);
                });
        assertEquals(Provider.GEMINI_FLASH, flashDecision.selected());
        assertEquals(0, postGrokCalls.get());
    }

    @Test
    void inFlightGrokCompletesAcrossCutoffWhileOverrideReenables() throws Exception {
        var mutableClock = new MutableClock(PRE_KST);
        var router = new ChatSearchRescueRouter(mutableClock, new MockEnvironment());
        var started = new CountDownLatch(1);
        var proceed = new CountDownLatch(1);
        var pool = Executors.newSingleThreadExecutor();
        try {
            var future = pool.submit(() -> router.search(true, () -> 5_000L,
                    rem -> Reply.failure(Outcome.QUOTA_EXCEEDED),
                    rem -> {
                        started.countDown();
                        assertTrue(proceed.await(5, TimeUnit.SECONDS));
                        return new Reply(Outcome.ACCEPTED, null, true, 2);
                    }));
            assertTrue(started.await(5, TimeUnit.SECONDS));
            // Advance clock past 2026-12-13 00:00 KST while Grok is in-flight
            mutableClock.set(AT_KST);
            proceed.countDown();
            var decision = future.get(5, TimeUnit.SECONDS);
            assertEquals(Provider.GROK_CLI, decision.selected());

            // Subsequent new request after cutoff is excluded from Grok
            var nextCalls = new AtomicInteger();
            var after = router.search(true, () -> 5_000L,
                    rem -> Reply.failure(Outcome.QUOTA_EXCEEDED),
                    rem -> {
                        nextCalls.incrementAndGet();
                        return new Reply(Outcome.ACCEPTED, null, true, 1);
                    });
            assertNull(after.selected());
            assertEquals(0, nextCalls.get());
        } finally {
            pool.shutdownNow();
        }

        // Override flag restores Grok routing without deleting anything
        var overrideEnv = new MockEnvironment().withProperty(GrokCliSunsetPolicy.PROP_OVERRIDE_ENABLED, "true");
        var overrideRouter = new ChatSearchRescueRouter(Clock.fixed(AT_KST, ZoneId.of("Asia/Seoul")), overrideEnv);
        var restored = overrideRouter.search(true, () -> 5_000L,
                rem -> Reply.failure(Outcome.QUOTA_EXCEEDED),
                rem -> new Reply(Outcome.ACCEPTED, null, true, 2));
        assertEquals(Provider.GROK_CLI, restored.selected());
    }

    private static final class MutableClock extends Clock {
        private volatile Instant instant;
        MutableClock(Instant initial) { this.instant = initial; }
        void set(Instant next) { this.instant = next; }
        @Override public ZoneId getZone() { return ZoneId.of("Asia/Seoul"); }
        @Override public Clock withZone(ZoneId zone) { return this; }
        @Override public Instant instant() { return instant; }
    }
}
