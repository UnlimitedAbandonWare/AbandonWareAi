package com.example.lms.agent.context;

import com.fasterxml.jackson.databind.JsonNode;

import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.time.format.DateTimeParseException;
import java.util.Objects;

final class ExternalEvidenceFreshnessPolicy {

    private static final int DEFAULT_STALE_AFTER_MINUTES = 60;
    private static final int UNKNOWN_AGE_MINUTES = -1;

    private final Clock clock;

    ExternalEvidenceFreshnessPolicy() {
        this(Clock.systemUTC());
    }

    ExternalEvidenceFreshnessPolicy(Clock clock) {
        this.clock = Objects.requireNonNull(clock, "clock");
    }

    Freshness evaluate(JsonNode evidence) {
        int staleAfterMinutes = staleAfterMinutes(evidence);
        if (evidence == null) {
            return unknown(staleAfterMinutes, "evidence_missing");
        }
        JsonNode generatedAtNode = evidence.get("generatedAt");
        String generatedAt = generatedAtNode == null || generatedAtNode.isNull()
                ? ""
                : generatedAtNode.asText("");
        if (generatedAt == null || generatedAt.isBlank()) {
            return unknown(staleAfterMinutes, "missing_generated_at");
        }

        Instant generatedAtInstant;
        try {
            generatedAtInstant = Instant.parse(generatedAt.trim());
        } catch (DateTimeParseException ex) {
            AgentPipelineHealthTrace.traceSuppressed("external_smoke_age", ex);
            return unknown(staleAfterMinutes, "invalid_generated_at");
        }

        Duration age = Duration.between(generatedAtInstant, clock.instant());
        if (age.isNegative()) {
            return unknown(staleAfterMinutes, "future_generated_at");
        }

        int ageMinutes = boundedMinutes(age.toMinutes());
        boolean expired = staleAfterMinutes > 0 && ageMinutes >= staleAfterMinutes;
        if (expired && isZeroAgeMinutesClaim(evidence.get("ageMinutes"))) {
            return new Freshness(ageMinutes, staleAfterMinutes, true,
                    Status.UNKNOWN, "stale_generated_at_zero_age");
        }
        if (evidence.path("stale").asBoolean(false)) {
            return new Freshness(ageMinutes, staleAfterMinutes, true,
                    Status.STALE, "declared_stale");
        }
        if (expired) {
            return new Freshness(ageMinutes, staleAfterMinutes, true,
                    Status.STALE, "stale");
        }
        return new Freshness(ageMinutes, staleAfterMinutes, false,
                Status.FRESH, "current");
    }

    private static Freshness unknown(int staleAfterMinutes, String reason) {
        return new Freshness(UNKNOWN_AGE_MINUTES, staleAfterMinutes, true, Status.UNKNOWN, reason);
    }

    private static int boundedMinutes(long age) {
        if (age <= 0L) {
            return 0;
        }
        return (int) Math.min(Integer.MAX_VALUE, age);
    }

    private static boolean isZeroAgeMinutesClaim(JsonNode ageNode) {
        if (ageNode == null || ageNode.isNull() || !ageNode.isValueNode()) {
            return false;
        }
        if (ageNode.isNumber()) {
            return ageNode.asDouble() == 0.0d;
        }
        if (!ageNode.isTextual()) {
            return false;
        }
        try {
            return Double.parseDouble(ageNode.asText("").trim()) == 0.0d;
        } catch (NumberFormatException ex) {
            return false;
        }
    }

    private static int staleAfterMinutes(JsonNode evidence) {
        if (evidence == null) {
            return 0;
        }
        int configured = Math.max(0, evidence.path("staleAfterMinutes").asInt(0));
        return configured > 0 ? configured : DEFAULT_STALE_AFTER_MINUTES;
    }

    enum Status {
        FRESH,
        STALE,
        UNKNOWN
    }

    record Freshness(int ageMinutes, int staleAfterMinutes, boolean stale, Status status, String reason) {
        boolean unknown() {
            return status == Status.UNKNOWN;
        }
    }
}
