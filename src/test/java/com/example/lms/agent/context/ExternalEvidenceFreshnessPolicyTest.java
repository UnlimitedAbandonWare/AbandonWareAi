package com.example.lms.agent.context;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.Test;

import java.time.Clock;
import java.time.Instant;
import java.time.ZoneOffset;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

class ExternalEvidenceFreshnessPolicyTest {

    private static final ObjectMapper JSON = new ObjectMapper();
    private static final Instant NOW = Instant.parse("2026-01-01T12:00:00Z");

    private final ExternalEvidenceFreshnessPolicy policy =
            new ExternalEvidenceFreshnessPolicy(Clock.fixed(NOW, ZoneOffset.UTC));

    @Test
    void freshValidGeneratedAtIsCurrentEvenWhenAgeMinutesZero() throws Exception {
        JsonNode evidence = evidence("{\"generatedAt\":\"2026-01-01T11:50:00Z\",\"ageMinutes\":0,\"staleAfterMinutes\":60}");

        ExternalEvidenceFreshnessPolicy.Freshness freshness = policy.evaluate(evidence);

        assertEquals(ExternalEvidenceFreshnessPolicy.Status.FRESH, freshness.status());
        assertEquals("current", freshness.reason());
        assertEquals(10, freshness.ageMinutes());
        assertEquals(60, freshness.staleAfterMinutes());
        assertFalse(freshness.stale());
    }

    @Test
    void expiredValidGeneratedAtIsStale() throws Exception {
        JsonNode evidence = evidence("{\"generatedAt\":\"2026-01-01T10:00:00Z\",\"ageMinutes\":120,\"staleAfterMinutes\":60}");

        ExternalEvidenceFreshnessPolicy.Freshness freshness = policy.evaluate(evidence);

        assertEquals(ExternalEvidenceFreshnessPolicy.Status.STALE, freshness.status());
        assertEquals("stale", freshness.reason());
        assertEquals(120, freshness.ageMinutes());
        assertTrue(freshness.stale());
    }

    @Test
    void missingGeneratedAtIsUnknown() throws Exception {
        JsonNode evidence = evidence("{\"ageMinutes\":0,\"staleAfterMinutes\":60}");

        ExternalEvidenceFreshnessPolicy.Freshness freshness = policy.evaluate(evidence);

        assertEquals(ExternalEvidenceFreshnessPolicy.Status.UNKNOWN, freshness.status());
        assertEquals("missing_generated_at", freshness.reason());
        assertEquals(-1, freshness.ageMinutes());
        assertTrue(freshness.stale());
    }

    @Test
    void invalidGeneratedAtIsUnknown() throws Exception {
        JsonNode evidence = evidence("{\"generatedAt\":\"not-a-time\",\"ageMinutes\":4,\"staleAfterMinutes\":60}");

        ExternalEvidenceFreshnessPolicy.Freshness freshness = policy.evaluate(evidence);

        assertEquals(ExternalEvidenceFreshnessPolicy.Status.UNKNOWN, freshness.status());
        assertEquals("invalid_generated_at", freshness.reason());
        assertEquals(-1, freshness.ageMinutes());
        assertTrue(freshness.stale());
    }

    @Test
    void futureGeneratedAtIsUnknown() throws Exception {
        JsonNode evidence = evidence("{\"generatedAt\":\"2026-01-01T12:05:00Z\",\"ageMinutes\":0,\"staleAfterMinutes\":60}");

        ExternalEvidenceFreshnessPolicy.Freshness freshness = policy.evaluate(evidence);

        assertEquals(ExternalEvidenceFreshnessPolicy.Status.UNKNOWN, freshness.status());
        assertEquals("future_generated_at", freshness.reason());
        assertEquals(-1, freshness.ageMinutes());
        assertTrue(freshness.stale());
    }

    @Test
    void staleGeneratedAtWithZeroAgeMinutesIsUnknown() throws Exception {
        JsonNode evidence = evidence("{\"generatedAt\":\"2026-01-01T10:00:00Z\",\"ageMinutes\":0,\"staleAfterMinutes\":60}");

        ExternalEvidenceFreshnessPolicy.Freshness freshness = policy.evaluate(evidence);

        assertEquals(ExternalEvidenceFreshnessPolicy.Status.UNKNOWN, freshness.status());
        assertEquals("stale_generated_at_zero_age", freshness.reason());
        assertEquals(120, freshness.ageMinutes());
        assertTrue(freshness.stale());
    }

    private static JsonNode evidence(String json) throws Exception {
        return JSON.readTree(json);
    }
}
