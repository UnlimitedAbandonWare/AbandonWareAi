package com.example.lms.g2.agent;

import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.util.Objects;

/**
 * t369u contract (Grok, 2026-11-10 KST): latency budget for one Even Realities
 * G2 agent answer. The Even client gives up near ~30s, so the server-side total
 * defaults to 24s: 7s evidence fetch + 14s generation, leaving ~3s reserve for
 * sanitizing/formatting/fallback shaping.
 *
 * Defaults are overridable via system properties {@code awx.g2.agent.total-ms},
 * {@code awx.g2.agent.evidence-ms}, {@code awx.g2.agent.generation-ms}; values are
 * clamped (total <= 27000ms, each phase <= total) and captured once at
 * {@link #start(Clock)} so a mid-request property change cannot shift a live budget.
 */
public final class G2AnswerBudget {

    static final String PROP_TOTAL_MS = "awx.g2.agent.total-ms";
    static final String PROP_EVIDENCE_MS = "awx.g2.agent.evidence-ms";
    static final String PROP_GENERATION_MS = "awx.g2.agent.generation-ms";

    private static final long DEFAULT_TOTAL_MS = 24_000;
    private static final long DEFAULT_EVIDENCE_MS = 7_000;
    private static final long DEFAULT_GENERATION_MS = 14_000;

    private static final long MIN_TOTAL_MS = 2_000;
    private static final long MAX_TOTAL_MS = 27_000;
    private static final long MIN_PHASE_MS = 250;

    // "답변이 지연되고 있어요. 잠시 후 다시 질문해 주세요." (<=80 chars, no URLs)
    private static final String FALLBACK =
            "\ub2f5\ubcc0\uc774 \uc9c0\uc5f0\ub418\uace0 \uc788\uc5b4\uc694."
            + " \uc7a0\uc2dc \ud6c4 \ub2e4\uc2dc \uc9c8\ubb38\ud574 \uc8fc\uc138\uc694.";

    private final Clock clock;
    private final Instant startedAt;
    private final Duration total;
    private final Duration evidence;
    private final Duration generation;

    private G2AnswerBudget(Clock clock, Instant startedAt,
                           Duration total, Duration evidence, Duration generation) {
        this.clock = clock;
        this.startedAt = startedAt;
        this.total = total;
        this.evidence = evidence;
        this.generation = generation;
    }

    /** Start a new budget now on {@code clock}; property values are snapshotted here. */
    public static G2AnswerBudget start(Clock clock) {
        Objects.requireNonNull(clock, "clock");
        long totalMs = clamp(millis(PROP_TOTAL_MS, DEFAULT_TOTAL_MS), MIN_TOTAL_MS, MAX_TOTAL_MS);
        long evidenceMs = clamp(millis(PROP_EVIDENCE_MS, DEFAULT_EVIDENCE_MS), MIN_PHASE_MS, totalMs);
        long generationMs = clamp(millis(PROP_GENERATION_MS, DEFAULT_GENERATION_MS), MIN_PHASE_MS, totalMs);
        return new G2AnswerBudget(clock, clock.instant(),
                Duration.ofMillis(totalMs),
                Duration.ofMillis(evidenceMs),
                Duration.ofMillis(generationMs));
    }

    /** Time the evidence phase may use (default 7s). */
    public Duration evidenceBudget() {
        return evidence;
    }

    /**
     * Evidence cap inside a possibly caller-shortened window ({@code window}):
     * the smaller of the configured evidence budget and ~35% of the window, so
     * generation keeps the majority when e.g. a slow CLI leaves the API only ~8s.
     */
    public Duration evidenceBudgetWithin(Duration window) {
        long cap = Math.max(0L, window.toNanos() * 35 / 100);
        return evidence.toNanos() <= cap ? evidence : Duration.ofNanos(cap);
    }

    /** Time the generation phase may use (default 14s). */
    public Duration generationBudget() {
        return generation;
    }

    /** Total time left out of the whole-request budget; never negative, never above total. */
    public Duration remaining() {
        Duration left = total.minus(Duration.between(startedAt, clock.instant()));
        if (left.isNegative()) {
            return Duration.ZERO;
        }
        return left.compareTo(total) > 0 ? total : left;
    }

    /** True once the whole-request budget is used up. */
    public boolean expired() {
        return remaining().compareTo(Duration.ZERO) <= 0;
    }

    /**
     * Short Korean fallback line for when the budget cannot produce an answer
     * (delayed, ask again). The message is accepted for future personalization;
     * the current text is constant and URL-free.
     */
    public static String fallbackText(String userMessage) {
        return FALLBACK;
    }

    private static long millis(String prop, long defaultMs) {
        String v = System.getProperty(prop);
        if (v == null || v.isBlank()) {
            return defaultMs;
        }
        try {
            return Long.parseLong(v.trim());
        } catch (NumberFormatException e) {
            return defaultMs;
        }
    }

    private static long clamp(long v, long lo, long hi) {
        return Math.max(lo, Math.min(hi, v));
    }
}
