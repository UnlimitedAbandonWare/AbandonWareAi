package com.example.lms.service;

import com.example.lms.learning.gemini.GeminiGateway;
import com.example.lms.learning.gemini.GeminiGateway.SearchRescueResult;
import org.junit.jupiter.api.Test;
import reactor.core.publisher.Mono;

import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.time.ZoneId;
import java.time.ZoneOffset;
import java.util.List;
import java.util.concurrent.CancellationException;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;

import static com.example.lms.service.ChatSearchRescueRouter.Outcome.*;
import static com.example.lms.service.ChatSearchRescueRouter.Provider.*;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

class ChatSearchRescueRouterTest {
    private final MutableClock clock = new MutableClock();
    private final ChatSearchRescueRouter router = new ChatSearchRescueRouter(clock);
    private static final ChatSearchRescueRouter.Reply VERIFIED =
            new ChatSearchRescueRouter.Reply(ACCEPTED, null, true, 2);

    @Test
    void successfulPreferenceSwitchesBothWaysWithoutReplayingTheFirstProvider() {
        var hits = new AtomicInteger();
        var grokCalls = new AtomicInteger();
        var gemini = (ChatSearchRescueRouter.Backend) remaining -> {
            hits.incrementAndGet();
            return fail(QUOTA_EXCEEDED);
        };
        var grok = (ChatSearchRescueRouter.Backend) remaining -> {
            grokCalls.incrementAndGet();
            return VERIFIED;
        };
        assertEquals(GROK_CLI, route(gemini, grok).selected());
        assertEquals(GROK_CLI, route(remaining -> { throw new AssertionError(); }, grok).selected());
        assertEquals(GEMINI_FLASH, route(remaining -> VERIFIED, remaining -> fail(QUOTA_EXCEEDED)).selected());
        assertEquals(GEMINI_FLASH, route(remaining -> VERIFIED, remaining -> { throw new AssertionError(); }).selected());
        assertEquals(1, hits.get());
        assertEquals(2, grokCalls.get());
    }

    @Test
    void grokCooldownAndVerifiedRenewalDoNotPreemptAnAvailableProvider() {
        assertEquals(GROK_CLI, route(remaining -> fail(OUTAGE), remaining -> VERIFIED).selected());
        assertEquals(GEMINI_FLASH, route(remaining -> VERIFIED, remaining -> fail(SUBSCRIPTION_EXPIRED)).selected());
        var expired = route(remaining -> fail(QUOTA_EXCEEDED), remaining -> { throw new AssertionError(); });
        assertNull(expired.selected());
        assertEquals(SUBSCRIPTION_EXPIRED, expired.attempts().get(1).outcome());
        assertFalse(expired.attempts().get(1).backendInvoked());

        router.grokAuthorizationRestored();
        assertEquals(GEMINI_FLASH, route(remaining -> VERIFIED, remaining -> { throw new AssertionError(); }).selected());
        assertEquals(GROK_CLI, route(remaining -> fail(QUOTA_EXCEEDED), remaining -> VERIFIED).selected());
        var retryAt = clock.instant().plusSeconds(20);
        assertEquals(GEMINI_FLASH, route(remaining -> VERIFIED,
                remaining -> new ChatSearchRescueRouter.Reply(QUOTA_EXCEEDED, retryAt, false, 0)).selected());
        assertNull(route(remaining -> fail(OUTAGE), remaining -> { throw new AssertionError(); }).selected());
        clock.advance(Duration.ofSeconds(21));
        assertEquals(GEMINI_FLASH, route(remaining -> VERIFIED, remaining -> { throw new AssertionError(); }).selected());
        assertEquals(GROK_CLI, route(remaining -> fail(OUTAGE), remaining -> VERIFIED).selected());
    }

    @Test
    void reservesRemainingTimeAndRejectsUnverifiedOrLateEvidence() {
        var deadline = clock.instant().plusSeconds(3);
        var decision = router.search(true, () -> Duration.between(clock.instant(), deadline).toMillis(), remaining -> {
            clock.advance(Duration.ofSeconds(2));
            return new ChatSearchRescueRouter.Reply(ACCEPTED, null, false, 3);
        }, remaining -> {
            assertEquals(Duration.ofSeconds(1), remaining);
            clock.advance(Duration.ofSeconds(1));
            return VERIFIED;
        });
        assertNull(decision.selected());
        assertEquals(List.of(INVALID_RESPONSE, TIMEOUT),
                decision.attempts().stream().map(ChatSearchRescueRouter.Attempt::outcome).toList());
    }

    @Test
    void evidenceSufficientPolicyDenialAndCancellationNeverStartASecondBackend() {
        var forbidden = (ChatSearchRescueRouter.Backend) remaining -> { throw new AssertionError(); };
        assertTrue(router.search(false, () -> 3_000, forbidden, forbidden).attempts().isEmpty());
        assertEquals(1, route(remaining -> fail(POLICY_BLOCKED), forbidden).attempts().size());
        assertEquals(1, route(remaining -> fail(CANCELLED), forbidden).attempts().size());
        var absent = route(remaining -> fail(AUTH_FAILED), null);
        assertNull(absent.selected());
        assertEquals(NOT_ADMITTED, absent.attempts().get(1).outcome());
        assertFalse(absent.attempts().get(1).backendInvoked());
    }

    @Test
    void onlyOneGrokBackendRunsAndStaleCompletionCannotChangeNewerPreference() throws Exception {
        assertEquals(GROK_CLI, route(remaining -> fail(OUTAGE), remaining -> VERIFIED).selected());
        var entered = new CountDownLatch(1);
        var resume = new CountDownLatch(1);
        var pool = Executors.newSingleThreadExecutor();
        try {
            var early = pool.submit(() -> route(remaining -> fail(OUTAGE), remaining -> {
                entered.countDown();
                assertTrue(resume.await(3, TimeUnit.SECONDS));
                return VERIFIED;
            }));
            assertTrue(entered.await(3, TimeUnit.SECONDS));
            var latest = route(remaining -> VERIFIED, remaining -> { throw new AssertionError(); });
            assertEquals(GEMINI_FLASH, latest.selected());
            assertEquals(BUSY, latest.attempts().get(0).outcome());
            assertFalse(latest.attempts().get(0).backendInvoked());
            resume.countDown();
            assertEquals(GROK_CLI, early.get(3, TimeUnit.SECONDS).selected());
            assertEquals(GEMINI_FLASH, route(remaining -> VERIFIED, remaining -> { throw new AssertionError(); }).selected());
        } finally {
            resume.countDown();
            pool.shutdownNow();
        }
    }

    @Test
    void workflowEntryPreservesGatewayCooldownAndDisplayOnlyReceipt() {
        var gateway = mock(GeminiGateway.class);
        var quota = SearchRescueResult.skipped("QUOTA_COOLDOWN", "gemini-3.8-flash");
        when(gateway.searchRescue("question", "query", true, true, 8_000)).thenReturn(Mono.just(quota));
        var result = router.searchGemini(gateway, "question", "query", true, () -> 8_000);
        assertSame(quota, result);
        assertFalse(result.attempted());
        assertFalse(result.mainPromptPermission());
        assertFalse(result.memoryEligible());
        verify(gateway, times(1)).searchRescue("question", "query", true, true, 8_000);
        verifyNoMoreInteractions(gateway);
    }

    @Test
    void lateGroundingKeepsObservedCallMetadataAndDropsDisplayContent() {
        var gateway = mock(GeminiGateway.class);
        var budget = new AtomicInteger(8_000);
        var grounding = new GeminiGateway.GroundingMetadata(List.of("query"), List.of(
                new GeminiGateway.GroundingChunk(new GeminiGateway.WebSource("https://example.org/source", "Example"))),
                List.of(new GeminiGateway.GroundingSupport(new GeminiGateway.Segment(0, 0, 7, "Example"),
                        List.of(0), List.of())), new GeminiGateway.SearchEntryPoint("<div>Example</div>"));
        var answer = new GeminiGateway.GroundedAnswer("Example", "response", grounding, List.of("Example"), true);
        assertTrue(answer.exclusivePublicationReady());
        var usage = new GeminiGateway.UsageMetadata(4, 5, 9, null, 1);
        var ready = new SearchRescueResult("READY_FOR_DISPLAY", true, true, true, true, 42,
                "requested", "response", usage, answer);
        when(gateway.searchRescue("question", "query", true, true, 8_000)).thenReturn(Mono.just(ready));
        assertSame(ready, router.searchGemini(gateway, "question", "query", true, budget::get));

        assertEquals(GROK_CLI, route(remaining -> fail(OUTAGE), remaining -> VERIFIED).selected());
        when(gateway.searchRescue("question", "query", true, true, 8_000)).thenAnswer(invocation -> {
            budget.set(0);
            return Mono.just(ready);
        });
        var late = router.searchGemini(gateway, "question", "query", true, budget::get);
        assertEquals("TIMEOUT", late.reasonCode());
        assertTrue(late.allowed());
        assertTrue(late.attempted());
        assertTrue(late.searchObserved());
        assertFalse(late.attributionValid());
        assertEquals(42, late.durationMs());
        assertEquals("requested", late.requestedModel());
        assertEquals("response", late.responseModel());
        assertSame(usage, late.usage());
        assertNull(late.answer());
        assertFalse(late.mainPromptPermission());
        assertFalse(late.memoryEligible());
    }

    @Test
    void renewedAuthorizationCannotReviveACancelledOrPolicyBlockedSearch() throws Exception {
        assertEquals(GROK_CLI, route(remaining -> fail(OUTAGE), remaining -> VERIFIED).selected());
        var pool = Executors.newSingleThreadExecutor();
        try {
            for (var terminal : List.of(CANCELLED, POLICY_BLOCKED)) {
                var entered = new CountDownLatch(1);
                var resume = new CountDownLatch(1);
                var old = pool.submit(() -> route(remaining -> { throw new AssertionError(); }, remaining -> {
                    entered.countDown();
                    assertTrue(resume.await(3, TimeUnit.SECONDS));
                    if (terminal == CANCELLED) throw new CancellationException();
                    return fail(terminal);
                }));
                try {
                    assertTrue(entered.await(3, TimeUnit.SECONDS));
                    router.grokAuthorizationRestored();
                } finally {
                    resume.countDown();
                }
                var stopped = old.get(3, TimeUnit.SECONDS);
                assertNull(stopped.selected());
                assertEquals(1, stopped.attempts().size());
                assertEquals(terminal, stopped.attempts().get(0).outcome());
            }
        } finally {
            pool.shutdownNow();
        }
    }

    @Test
    void renewedAuthorizationDiscardsStaleGrokSuccessAndAuthFailure() throws Exception {
        var pool = Executors.newSingleThreadExecutor();
        try {
            for (var oldReply : List.of(VERIFIED, fail(AUTH_FAILED))) {
                var entered = new CountDownLatch(1);
                var resume = new CountDownLatch(1);
                var old = pool.submit(() -> route(remaining -> fail(OUTAGE), remaining -> {
                    entered.countDown();
                    assertTrue(resume.await(3, TimeUnit.SECONDS));
                    return oldReply;
                }));
                try {
                    assertTrue(entered.await(3, TimeUnit.SECONDS));
                    router.grokAuthorizationRestored();
                } finally {
                    resume.countDown();
                }
                var stale = old.get(3, TimeUnit.SECONDS);
                assertNull(stale.selected());
                assertEquals(NOT_ADMITTED, stale.attempts().get(1).outcome());
                assertTrue(stale.attempts().get(1).backendInvoked());
                assertEquals(GEMINI_FLASH, route(remaining -> VERIFIED, remaining -> { throw new AssertionError(); }).selected());
                assertEquals(GROK_CLI, route(remaining -> fail(OUTAGE), remaining -> VERIFIED).selected());
                assertEquals(GEMINI_FLASH, route(remaining -> VERIFIED, remaining -> fail(QUOTA_EXCEEDED)).selected());
                clock.advance(Duration.ofSeconds(61));
            }
        } finally {
            pool.shutdownNow();
        }
    }

    private ChatSearchRescueRouter.Decision route(ChatSearchRescueRouter.Backend gemini,
                                                 ChatSearchRescueRouter.Backend grok) {
        return router.search(true, () -> 3_000, gemini, grok);
    }

    private static ChatSearchRescueRouter.Reply fail(ChatSearchRescueRouter.Outcome outcome) {
        return ChatSearchRescueRouter.Reply.failure(outcome);
    }

    private static final class MutableClock extends Clock {
        private final AtomicReference<Instant> now = new AtomicReference<>(Instant.parse("2026-11-29T04:00:00Z"));
        void advance(Duration amount) { now.updateAndGet(value -> value.plus(amount)); }
        @Override public Instant instant() { return now.get(); }
        @Override public ZoneId getZone() { return ZoneOffset.UTC; }
        @Override public Clock withZone(ZoneId zone) { return Clock.fixed(instant(), zone); }
    }
}
