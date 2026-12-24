package com.example.lms.service.web;

import ai.abandonware.nova.orch.aop.ProviderRateLimitBackoffAspect;
import ai.abandonware.nova.orch.web.RateLimitBackoffCoordinator;
import com.abandonware.ai.addons.budget.TimeBudget;
import com.example.lms.dto.AnswerExecutionTrace;
import com.example.lms.search.TraceStore;
import com.example.lms.trace.SafeRedactor;
import org.aspectj.lang.ProceedingJoinPoint;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.mock.env.MockEnvironment;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.test.web.client.MockRestServiceServer;
import org.springframework.web.client.RestTemplate;

import java.io.IOException;
import java.util.List;
import java.util.Map;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.CountDownLatch;

import static java.util.concurrent.TimeUnit.SECONDS;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.client.match.MockRestRequestMatchers.header;
import static org.springframework.test.web.client.match.MockRestRequestMatchers.requestTo;
import static org.springframework.test.web.client.response.MockRestResponseCreators.withStatus;

class BraveSearchQuotaResponseTest {
    private static final String ENDPOINT = "https://search.example.invalid/res/v1/web/search";

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @Test
    void idlePollsCannotStartOrReviveASingleLaneCooldown() {
        var service = new BraveSearchService(
                new BraveSearchProperties(true, ENDPOINT, "", 1, 8, 0L, 0, 2000));
        var previousPoll = (java.util.concurrent.atomic.AtomicLong)
                ReflectionTestUtils.getField(service, "lastCooldownCheckEpochMs");
        for (long deadline : new long[]{0L, System.currentTimeMillis() - 5000L}) {
            service.cooldownUntilEpochMs().set(deadline);
            assertEquals(0L, service.cooldownRemainingMs());
            previousPoll.set(System.currentTimeMillis() - 2000L);
            assertEquals(0L, service.cooldownRemainingMs());
            assertFalse(service.isCoolingDown());
        }
        service.recordLaneCooldown("legacy", System.currentTimeMillis() + 10000L);
        assertTrue(service.cooldownRemainingMs() > 0L);
        assertTrue(service.isCoolingDown());
    }

    @Test
    void explicitMonthlyExhaustionWithoutHeadersStopsTheFreeLaneOnly() {
        var service = service();
        var wire = respondWith429(service, "QUOTA_LIMITED");

        assertEquals(BraveSearchResult.Status.HTTP_429, service.searchWithMeta("brave quota", 2).status());

        wire.verify();
        assertEquals(0, service.monthlyRemaining().get());
        assertTrue(service.isQuotaExhausted());
        assertEquals("base", service.selectedKeyLane());
        assertTrue(service.isEnabled());
    }

    @Test
    void burstLimitWithoutHeadersRefundsTheFreeReservation() {
        var service = service();
        var wire = respondWith429(service, "RATE_LIMITED");

        assertEquals(BraveSearchResult.Status.HTTP_429, service.searchWithMeta("brave quota", 2).status());

        wire.verify();
        assertEquals(8, service.monthlyRemaining().get());
        assertFalse(service.isQuotaExhausted());
    }

    @Test
    void unknown402RefundsTheFreeReservationWithoutPromotingTheBaseLane() {
        var service = service();
        var wire = respondWithError(service, HttpStatus.PAYMENT_REQUIRED, "UNKNOWN_DETAIL", null);

        var result = service.searchWithMeta("brave unknown payment error", 2);

        wire.verify();
        assertEquals(BraveSearchResult.Status.HTTP_ERROR, result.status());
        assertEquals(402, result.httpStatus());
        assertEquals(8, service.monthlyRemaining().get());
        assertFalse(service.isQuotaExhausted());
        assertEquals("free", service.selectedKeyLane());
    }

    @Test
    void unknown429KeepsLocalCooldownWithoutReportingRemoteRetryAfterOrQuotaExhaustion() {
        var service = service();
        var wire = respondWith429(service, "UNKNOWN_DETAIL");

        var result = service.searchWithMeta("brave unknown rate limit", 2);

        wire.verify();
        assertEquals(BraveSearchResult.Status.HTTP_429, result.status());
        assertEquals(429, result.httpStatus());
        assertEquals(8, service.monthlyRemaining().get());
        assertFalse(service.isQuotaExhausted());
        assertEquals(2000L, result.cooldownMs());
        assertEquals(2000L, TraceStore.get("web.brave.cooldown.hintMs"));
        assertNull(TraceStore.get("web.brave.retryAfterMs"));
        assertEquals("remote 429", result.message());
    }

    @Test
    void unavailable503KeepsLocalCooldownWithoutReportingRemoteRetryAfter() {
        var service = service();
        var wire = respondWithError(service, HttpStatus.SERVICE_UNAVAILABLE, "UNKNOWN_DETAIL", null);

        var result = service.searchWithMeta("brave unavailable without hint", 2);

        wire.verify();
        assertEquals(BraveSearchResult.Status.HTTP_503, result.status());
        assertEquals(503, result.httpStatus());
        assertEquals(2000L, result.cooldownMs());
        assertEquals(2000L, TraceStore.get("web.brave.cooldown.hintMs"));
        assertNull(TraceStore.get("web.brave.retryAfterMs"));
        assertEquals("remote 503", result.message());
    }

    @Test
    void blockedExchangeRetainsOneOwnedReceiptThroughCutoffWithoutInventingStatus() throws Exception {
        for (boolean beforeCutoff : new boolean[] {false, true}) {
            TraceStore.clear();
            TraceStore.put("requestId", SafeRedactor.hashValue("fixture request"));
            TraceStore.put("retrievalExecutionId", SafeRedactor.hashValue("fixture retrieval"));
            TraceStore.put("searchExecutionId", SafeRedactor.hashValue("fixture search"));
            var caller = TraceStore.context();
            var service = service();
            var entered = new CountDownLatch(1);
            var release = new CountDownLatch(1);
            var template = (RestTemplate) ReflectionTestUtils.getField(service, "restTemplate");
            var wire = MockRestServiceServer.bindTo(template).build();
            wire.expect(requestTo(org.hamcrest.Matchers.startsWith(ENDPOINT + "?"))).andRespond(request -> {
                entered.countDown();
                try {
                    if (!release.await(5, SECONDS)) throw new IOException("fixture response was not released");
                } catch (InterruptedException interrupted) {
                    Thread.currentThread().interrupt();
                    throw new IOException(interrupted);
                }
                return withStatus(HttpStatus.SERVICE_UNAVAILABLE).createResponse(request);
            });
            var type = Class.forName("com.example.lms.search.provider.HybridSearchExecution");
            var constructor = type.getDeclaredConstructor(TimeBudget.class);
            constructor.setAccessible(true);
            CompletableFuture<BraveSearchResult> response;
            Object attemptId;
            try (var execution = (AutoCloseable) constructor.newInstance(new TimeBudget(10_000L))) {
                var captured = TraceStore.context();
                response = CompletableFuture.supplyAsync(() -> {
                    var previous = TraceStore.context();
                    TraceStore.installContext(captured);
                    try { return service.searchWithMeta("fixture search", 2); }
                    finally { TraceStore.installContext(previous); }
                });
                assertTrue(entered.await(3, SECONDS));
                var pending = singleBraveWire(caller);
                attemptId = pending.get("providerAttemptId");
                assertEquals(caller.get("requestId"), pending.get("requestId"));
                assertEquals("RESPONSE_NOT_OBSERVED", pending.get("failureClass"));
                assertEquals(false, pending.get("providerReceiptObserved"));
                assertNull(pending.get("httpStatus"));
                if (beforeCutoff) {
                    release.countDown();
                    assertEquals(503, response.get(3, SECONDS).httpStatus());
                }
            } finally {
                release.countDown();
            }
            assertEquals(503, response.get(3, SECONDS).httpStatus());
            var finalRow = singleBraveWire(caller);
            assertEquals(attemptId, finalRow.get("providerAttemptId"));
            assertEquals(beforeCutoff, finalRow.get("providerReceiptObserved"));
            assertEquals(beforeCutoff ? 503L : null, finalRow.get("httpStatus"));
            TraceStore.clear();
            assertNull(TraceStore.get("web.brave.attempt.runs"));
            wire.verify();
        }
    }

    private static Map<String, Object> singleBraveWire(Map<String, Object> trace) {
        List<Map<String, Object>> wires = AnswerExecutionTrace.capture(trace, null, true, 0).searches();
        assertEquals(1, wires.size());
        assertEquals("provider_wire", wires.get(0).get("receiptKind"));
        return wires.get(0);
    }

    @Test
    void unavailable503ThroughBackoffAspectKeepsEffectiveDelaySeparateFromRemoteHint() throws Throwable {
        var service = service();
        var wire = respondWithError(service, HttpStatus.SERVICE_UNAVAILABLE, "UNKNOWN_DETAIL", null);
        var coordinator = new RateLimitBackoffCoordinator(new MockEnvironment());
        var aspect = new ProviderRateLimitBackoffAspect(coordinator, null);
        var call = mock(ProceedingJoinPoint.class);
        when(call.getTarget()).thenReturn(service);
        when(call.proceed()).thenAnswer(invocation -> service.searchWithMeta("brave aspect unavailable", 2));

        var result = (BraveSearchResult) aspect.aroundBraveSearchWithMeta(call);

        wire.verify();
        assertEquals(BraveSearchResult.Status.HTTP_503, result.status());
        assertTrue(coordinator.shouldSkip(RateLimitBackoffCoordinator.PROVIDER_BRAVE).shouldSkip());
        assertEquals(2000L, TraceStore.get("web.failsoft.rateLimitBackoff.brave.last.baseMs"));
        assertEquals(2000L, TraceStore.get("web.failsoft.rateLimitBackoff.brave.last.hintMs"));
        assertEquals(2000L, TraceStore.get("web.brave.skipped.extraMs"));
        assertNull(TraceStore.get("web.failsoft.rateLimitBackoff.brave.retryAfterMs"));
        assertNull(TraceStore.get("web.failsoft.rateLimitBackoff.brave.last.retryAfterMs"));
    }

    @Test
    void explicitRetryAfterIsReportedAndAppliedToTheLocalCooldown() {
        var service = service();
        var wire = respondWithError(service, HttpStatus.TOO_MANY_REQUESTS, "RATE_LIMITED", "7");

        var result = service.searchWithMeta("brave unavailable with hint", 2);

        wire.verify();
        assertEquals(BraveSearchResult.Status.HTTP_429, result.status());
        assertEquals(7000L, result.cooldownMs());
        assertEquals(7000L, TraceStore.get("web.brave.retryAfterMs"));
        assertEquals("remote 429 retryAfterMs=7000", result.message());
    }

    @Test
    void http402OnFreeLaneLatchesFreeQuotaAndPromotesSubsequentCallsToBaseWithoutWireRetry() {
        var service = service(2000L);
        var template = (RestTemplate) ReflectionTestUtils.getField(service, "restTemplate");
        var wire = MockRestServiceServer.bindTo(template).build();
        wire.expect(requestTo(org.hamcrest.Matchers.startsWith(ENDPOINT + "?")))
                .andExpect(header("X-Subscription-Token", "free-subscription-fixture"))
                .andRespond(withStatus(HttpStatus.PAYMENT_REQUIRED).contentType(MediaType.APPLICATION_JSON)
                        .body("{\"type\":\"ErrorResponse\",\"error\":{\"code\":\"PAYMENT_REQUIRED\",\"status\":402}}"));
        wire.expect(requestTo(org.hamcrest.Matchers.startsWith(ENDPOINT + "?")))
                .andExpect(header("X-Subscription-Token", "base-subscription-fixture"))
                .andRespond(withStatus(HttpStatus.OK).contentType(MediaType.APPLICATION_JSON)
                        .body("{\"web\":{\"results\":[{\"title\":\"Brave Base\",\"url\":\"https://example.org/base\",\"description\":\"Base lane evidence\"}]}}"));

        var first = service.searchWithMeta("brave credit exhausted", 2);
        assertEquals(BraveSearchResult.Status.HTTP_ERROR, first.status());
        assertEquals(402, first.httpStatus());
        assertEquals(0, service.monthlyRemaining().get());
        assertTrue(service.isQuotaExhausted());
        assertEquals("base", service.selectedKeyLane());
        assertTrue(service.isEnabled());

        var second = service.searchWithMeta("brave promoted base", 2);
        assertEquals(BraveSearchResult.Status.OK, second.status());
        assertFalse(second.snippets().isEmpty());
        wire.verify();
    }

    @Test
    void transientBaseCooldownDuringFreeExhaustionDoesNotPermanentlyDisableProvider() {
        var service = service();
        service.recordLaneCooldown("base", System.currentTimeMillis() + 50L);
        var wire = respondWith429(service, "QUOTA_LIMITED");

        assertEquals(BraveSearchResult.Status.HTTP_429, service.searchWithMeta("brave quota", 2).status());
        wire.verify();
        assertTrue(service.isQuotaExhausted());
        assertTrue(service.isEnabled());
        assertEquals("base", service.selectedKeyLane());
    }

    @Test
    void freeReserveFloorRoutesG2CallToBaseAndPreservesFinalFreeCreditForChat() {
        var service = service(2000L);
        service.monthlyRemaining().set(1);
        var template = (RestTemplate) ReflectionTestUtils.getField(service, "restTemplate");
        var wire = MockRestServiceServer.bindTo(template).build();
        wire.expect(requestTo(org.hamcrest.Matchers.startsWith(ENDPOINT + "?")))
                .andExpect(header("X-Subscription-Token", "base-subscription-fixture"))
                .andRespond(withStatus(HttpStatus.OK).contentType(MediaType.APPLICATION_JSON)
                        .body("{\"web\":{\"results\":[{\"title\":\"G2 Base\",\"url\":\"https://example.org/g2\",\"description\":\"Base lane for G2\"}]}}"));
        wire.expect(requestTo(org.hamcrest.Matchers.startsWith(ENDPOINT + "?")))
                .andExpect(header("X-Subscription-Token", "free-subscription-fixture"))
                .andRespond(withStatus(HttpStatus.OK).contentType(MediaType.APPLICATION_JSON)
                        .body("{\"web\":{\"results\":[{\"title\":\"Chat Free\",\"url\":\"https://example.org/chat\",\"description\":\"Final free credit for chat\"}]}}"));

        var g2Result = service.searchWithMetaPreservingFreeReserve("g2 reserve query", 2, 1);
        assertEquals(BraveSearchResult.Status.OK, g2Result.status());
        assertEquals(1, service.monthlyRemaining().get());
        assertFalse(service.isQuotaExhausted());

        var chatResult = service.searchWithMeta("chat consumes last free credit", 2);
        assertEquals(BraveSearchResult.Status.OK, chatResult.status());
        assertEquals(0, service.monthlyRemaining().get());
        assertEquals("base", service.selectedKeyLane());
        wire.verify();
    }

    private static BraveSearchService service() {
        return service(0L);
    }

    private static BraveSearchService service(long acquireTimeoutMs) {
        var service = new BraveSearchService(
                new BraveSearchProperties(true, ENDPOINT, "", 1, 8, acquireTimeoutMs, 0, 2000));
        ReflectionTestUtils.setField(service, "baseUrl", ENDPOINT);
        ReflectionTestUtils.setField(service, "configEnabled", true);
        ReflectionTestUtils.setField(service, "apiKey", "base-subscription-fixture");
        ReflectionTestUtils.setField(service, "apiKeyFree", "free-subscription-fixture");
        ReflectionTestUtils.setField(service, "adaptiveSearchEnabled", false);
        service.init();
        return service;
    }

    private static MockRestServiceServer respondWith429(BraveSearchService service, String errorCode) {
        return respondWithError(service, HttpStatus.TOO_MANY_REQUESTS, errorCode, null);
    }

    private static MockRestServiceServer respondWithError(BraveSearchService service, HttpStatus status,
                                                         String errorCode, String retryAfter) {
        var template = (RestTemplate) ReflectionTestUtils.getField(service, "restTemplate");
        var wire = MockRestServiceServer.bindTo(template).build();
        var response = withStatus(status).contentType(MediaType.APPLICATION_JSON)
                .body("{\"type\":\"ErrorResponse\",\"error\":{\"code\":\"" + errorCode
                        + "\",\"status\":" + status.value() + "}}");
        if (retryAfter != null) response.header(HttpHeaders.RETRY_AFTER, retryAfter);
        wire.expect(requestTo(org.hamcrest.Matchers.startsWith(ENDPOINT + "?")))
                .andExpect(header("X-Subscription-Token", "free-subscription-fixture"))
                .andRespond(response);
        return wire;
    }
}
