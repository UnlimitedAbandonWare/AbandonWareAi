package com.example.lms.g2.fast;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

import java.time.Duration;
import java.util.Objects;
import java.util.Optional;
import java.util.concurrent.TimeUnit;

/**
 * Ordered fast-path stages for the G2 glasses answer lane:
 * cache → precomputed → local small model → large-LLM fallback.
 * <p>Every stage is fail-soft with its own budget share; the router never throws
 * for provider failures and returns {@link G2FastResult.Route#DEGRADED} only when
 * all stages failed. Latency goals: cache/precomputed ≈0.1s, local first token
 * ≈0.1s (warm), fallback 1-5s.</p>
 */
public final class FastPathRouter {

    private static final Logger log = LoggerFactory.getLogger(FastPathRouter.class);
    private static final String LOCAL_PROMPT_PREFIX =
            "안경으로 듣기 쉽게 두세 문장 이내의 한국어 존댓말로 짧게 답하세요. URL과 마크다운은 쓰지 마세요.\n질문: ";

    /** Immutable stage toggles and budget floors. */
    public record Config(
            boolean cacheEnabled,
            boolean precomputedEnabled,
            boolean localEnabled,
            boolean fallbackEnabled,
            Duration localMaxBudget,
            Duration minLocalBudget,
            Duration minFallbackBudget) {
        public static Config defaults() {
            return new Config(true, true, true, true,
                    Duration.ofMillis(1800), Duration.ofMillis(250), Duration.ofMillis(500));
        }
    }

    private final FastPathCache cache;
    private final LocalModelClient local;
    private final FallbackLlmClient fallback;
    private final Config config;

    public FastPathRouter(FastPathCache cache, LocalModelClient local,
            FallbackLlmClient fallback, Config config) {
        this.cache = Objects.requireNonNull(cache, "cache");
        this.local = Objects.requireNonNull(local, "local");
        this.fallback = Objects.requireNonNull(fallback, "fallback");
        this.config = config == null ? Config.defaults() : config;
    }

    /**
     * Route one question through the fast stages. {@code totalBudget} bounds the
     * whole attempt; {@code sink} receives streamed tokens when the local stage runs
     * (null allowed). Never throws; returns DEGRADED on total failure.
     */
    public G2FastResult route(String userInput, G2FastResult.TokenSink sink, Duration totalBudget) {
        long started = System.nanoTime();
        String question = userInput == null ? "" : userInput.strip();
        if (question.isEmpty())
            return G2FastResult.degraded("empty_input", 0L);
        Duration cap = totalBudget == null || totalBudget.isNegative() || totalBudget.isZero()
                ? Duration.ofSeconds(8) : totalBudget;
        long deadline = started + cap.toNanos();

        if (config.cacheEnabled()) {
            Optional<FastPathCache.Entry> hit = safeGet(question);
            if (hit.isPresent())
                return new G2FastResult(hit.get().content(), G2FastResult.Route.CACHE,
                        hit.get().model(), elapsedSince(started), elapsedSince(started), "none");
        }
        if (config.precomputedEnabled()) {
            Optional<FastPathCache.Entry> canned = safePrecomputed(question);
            if (canned.isPresent())
                return new G2FastResult(canned.get().content(), G2FastResult.Route.PRECOMPUTED,
                        canned.get().model(), elapsedSince(started), elapsedSince(started), "none");
        }

        String lastReason = "none";
        if (config.localEnabled() && remaining(deadline) > config.minLocalBudget().toNanos()) {
            try {
                if (local.available()) {
                    Duration slice = min(config.localMaxBudget(), remaining(deadline));
                    // The liveness probe may spend the allowance; zero must never renew a client timeout.
                    if (slice.isZero() || slice.isNegative()) {
                        lastReason = "local_budget_skipped";
                    } else {
                        LocalModelClient.Reply reply = local.generate(
                                LOCAL_PROMPT_PREFIX + question, slice, sink);
                        if (reply != null && !reply.content().isBlank()) {
                            safePut(question, new FastPathCache.Entry(reply.content(), reply.model()));
                            return new G2FastResult(reply.content(), G2FastResult.Route.LOCAL_MODEL,
                                    reply.model(), elapsedSince(started), reply.firstTokenMs(), "none");
                        }
                        lastReason = "local_empty";
                    }
                } else {
                    lastReason = "local_unavailable";
                }
            } catch (LocalModelClient.Failure failure) {
                lastReason = "local_" + failure.reason();
            } catch (RuntimeException unexpected) {
                lastReason = "local_error";
            }
        } else if (config.localEnabled()) {
            lastReason = "local_budget_skipped";
        } else {
            lastReason = "local_disabled";
        }

        if (config.fallbackEnabled() && remaining(deadline) > config.minFallbackBudget().toNanos()) {
            try {
                String content = fallback.answer(question,
                        Duration.ofNanos(remaining(deadline)));
                if (content != null && !content.isBlank()) {
                    long elapsed = elapsedSince(started);
                    safePut(question, new FastPathCache.Entry(content, fallback.modelName()));
                    return new G2FastResult(content, G2FastResult.Route.FALLBACK_LLM,
                            fallback.modelName(), elapsed, elapsed, "none");
                }
                lastReason = append(lastReason, "fallback_empty");
            } catch (RuntimeException unavailable) {
                lastReason = append(lastReason, "fallback_error");
            }
        } else {
            lastReason = append(lastReason,
                    config.fallbackEnabled() ? "fallback_budget_skipped" : "fallback_disabled");
        }

        G2FastResult degraded = G2FastResult.degraded(lastReason, elapsedSince(started));
        log.info("[AWX][g2-fast] route={} reason={} ms={}", degraded.route(),
                degraded.fallbackReason(), degraded.elapsedMs());
        return degraded;
    }

    private Optional<FastPathCache.Entry> safeGet(String question) {
        try { return cache.get(question); } catch (RuntimeException e) { return Optional.empty(); }
    }

    private Optional<FastPathCache.Entry> safePrecomputed(String question) {
        try { return cache.precomputed(question); } catch (RuntimeException e) { return Optional.empty(); }
    }

    private void safePut(String question, FastPathCache.Entry entry) {
        try { cache.put(question, entry); } catch (RuntimeException ignored) { }
    }

    private static long remaining(long deadline) {
        return Math.max(0L, deadline - System.nanoTime());
    }

    private static Duration min(Duration a, long nanos) {
        return a.toNanos() <= nanos ? a : Duration.ofNanos(nanos);
    }

    private static long elapsedSince(long started) {
        return TimeUnit.NANOSECONDS.toMillis(Math.max(0, System.nanoTime() - started));
    }

    private static String append(String a, String b) {
        return "none".equals(a) || a == null || a.isBlank() ? b : a + "+" + b;
    }
}
