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

    private static BraveSearchService service() {
        var service = new BraveSearchService(new BraveSearchProperties(true, ENDPOINT, "", 1, 8, 0, 0, 2000));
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
