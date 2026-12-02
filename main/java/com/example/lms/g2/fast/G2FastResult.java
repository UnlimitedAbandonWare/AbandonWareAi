package com.example.lms.g2.fast;

/**
 * Outcome of one {@link G2FastAgent#handle(String)} (or streaming variant) call.
 * <p>Immutable value only; never carries request history, raw prompts, or secrets.
 * {@link #fallbackReason()} is {@code "none"} on a clean route and a short
 * machine-readable reason code otherwise (never an exception message verbatim).</p>
 */
public record G2FastResult(
        String content,
        Route route,
        String model,
        long elapsedMs,
        long firstTokenMs,
        String fallbackReason) {

    /** Which stage produced the answer. */
    public enum Route {
        /** Bounded in-process answer cache hit (~ms). */
        CACHE,
        /** Deterministic canned/precomputed answer (~ms). */
        PRECOMPUTED,
        /** Local small model (e.g. Ollama) answered inside its budget. */
        LOCAL_MODEL,
        /** Large-LLM fallback produced the answer (target 1-5s). */
        FALLBACK_LLM,
        /** Every stage failed; content is a safe generic apology. */
        DEGRADED
    }

    /**
     * Server-internal streaming callback. The /api/chat/sync contract rejects
     * {@code stream:true}, so this is for first-token latency and early delivery
     * inside the JVM only — never an Even client stream.
     */
    @FunctionalInterface
    public interface TokenSink {
        void onToken(String token);
    }

    public G2FastResult {
        route = route == null ? Route.DEGRADED : route;
        model = model == null ? "unknown" : model;
        fallbackReason = fallbackReason == null || fallbackReason.isBlank()
                ? "none" : fallbackReason;
        content = content == null ? "" : content;
        elapsedMs = Math.max(0L, elapsedMs);
    }

    /** True when content is usable (non-degraded routes may still be usable). */
    public boolean ok() {
        return route != Route.DEGRADED && !content.isBlank();
    }

    /** Safe degraded answer; callers still get a non-throwing result. */
    public static G2FastResult degraded(String reason, long elapsedMs) {
        return new G2FastResult(
                "지금은 빠른 답을 준비하지 못했습니다. 잠시 후 다시 물어봐 주세요.",
                Route.DEGRADED, "g2-fast-degraded", elapsedMs, -1L, reason);
    }

    @Override
    public String toString() {
        return "G2FastResult[route=" + route + ",model=" + model + ",elapsedMs=" + elapsedMs
                + ",firstTokenMs=" + firstTokenMs + ",reason=" + fallbackReason + ",chars="
                + content.length() + "]";
    }
}
