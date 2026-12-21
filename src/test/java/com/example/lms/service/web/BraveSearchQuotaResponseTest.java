package com.example.lms.service.web;

import com.example.lms.search.TraceStore;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.test.web.client.MockRestServiceServer;
import org.springframework.web.client.RestTemplate;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;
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
        var template = (RestTemplate) ReflectionTestUtils.getField(service, "restTemplate");
        var wire = MockRestServiceServer.bindTo(template).build();
        wire.expect(requestTo(org.hamcrest.Matchers.startsWith(ENDPOINT + "?")))
                .andExpect(header("X-Subscription-Token", "free-subscription-fixture"))
                .andRespond(withStatus(HttpStatus.TOO_MANY_REQUESTS).contentType(MediaType.APPLICATION_JSON)
                        .body("{\"type\":\"ErrorResponse\",\"error\":{\"code\":\"" + errorCode + "\",\"status\":429}}"));
        return wire;
    }
}
