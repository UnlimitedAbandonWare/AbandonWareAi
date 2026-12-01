package com.example.lms.agent.search;

import org.springframework.core.env.Environment;
import java.time.Duration;

/**
 * Optional Grok handoff slot. Public /chat keeps this disabled.
 * <p>The official xAI web_search document is not proof that the 18180 JVM has a
 * deployment-owned adapter. This class never reads an API-key environment variable,
 * never logs the query, and never starts a process or an HTTP client.
 */
public class GrokCliSearchBridge {
    public static final String FLAG = "grok.search.handoff.enabled";
    private final Environment env;
    private boolean processStarted;

    public GrokCliSearchBridge(Environment env) { this.env = env; }

    public boolean enabled() {
        return env != null && Boolean.TRUE.equals(env.getProperty(FLAG, Boolean.class, false));
    }

    /** False until a supported server adapter is proven on the deployed /chat process. */
    public boolean usableAdapter() { return false; }

    public boolean processStarted() { return processStarted; }

    /** Known-unusable adapter: zero calls, no process. */
    public SearchFallbackChain.Answer search(String query, Duration budget) {
        int ignored = query == null ? 0 : query.length();
        if (ignored < 0 || budget == null) return SearchFallbackChain.Answer.failed("grok_public_disabled", false, false);
        return SearchFallbackChain.Answer.failed("grok_public_disabled", false, false);
    }
}
