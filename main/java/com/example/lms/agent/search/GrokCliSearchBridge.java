package com.example.lms.agent.search;

import org.springframework.core.env.Environment;
import java.time.Clock;
import java.time.Duration;
import java.util.Objects;

/**
 * Optional Grok handoff slot. Public /chat keeps this disabled, and scheduled
 * 2026-12-13 00:00 KST cutoff excludes it from automatic fallback unless overridden.
 * <p>The official xAI web_search document is not proof that the 18180 JVM has a
 * deployment-owned adapter. This class never reads an API-key environment variable,
 * never logs the query, and never starts a process or an HTTP client.
 */
public class GrokCliSearchBridge {
    public static final String FLAG = "grok.search.handoff.enabled";
    private final Environment env;
    private final Clock clock;
    private boolean processStarted;

    public GrokCliSearchBridge(Environment env) {
        this(env, Clock.systemUTC());
    }

    public GrokCliSearchBridge(Environment env, Clock clock) {
        this.env = env;
        this.clock = Objects.requireNonNull(clock);
    }

    public boolean enabled() {
        return env != null
                && Boolean.TRUE.equals(env.getProperty(FLAG, Boolean.class, false))
                && !autoDisabledBySchedule();
    }

    public GrokCliSunsetPolicy.Evaluation sunsetEvaluation() {
        return GrokCliSunsetPolicy.evaluate(env, clock.instant());
    }

    public boolean autoDisabledBySchedule() {
        return sunsetEvaluation().autoDisabled();
    }

    /** False until a supported server adapter is proven on the deployed /chat process. */
    public boolean usableAdapter() { return false; }

    public boolean processStarted() { return processStarted; }

    /** Known-unusable adapter: zero calls, no process. */
    public SearchFallbackChain.Answer search(String query, Duration budget) {
        if (autoDisabledBySchedule()) {
            return SearchFallbackChain.Answer.failed(GrokCliSunsetPolicy.REASON_AUTO_DISABLED, false, false);
        }
        int ignored = query == null ? 0 : query.length();
        if (ignored < 0 || budget == null) return SearchFallbackChain.Answer.failed("grok_public_disabled", false, false);
        return SearchFallbackChain.Answer.failed("grok_public_disabled", false, false);
    }
}
