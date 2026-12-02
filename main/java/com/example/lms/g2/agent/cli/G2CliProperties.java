package com.example.lms.g2.agent.cli;

import java.util.List;
import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.stereotype.Component;

/** G2-only CLI policy; durations are milliseconds and invalid limits use bounded defaults. */
@Component
@ConfigurationProperties(prefix = "awx.g2.agent.cli")
public class G2CliProperties {
    /** Enables the CLI chain; false keeps server memory on the API path. */
    private boolean enabled = true;
    /** Ordered backend IDs; API is always the final backend. */
    private List<String> order = List.of("codex", "devin", "api");
    /** Maximum whole-turn time in ms, capped at the native 24000 ms window. */
    private long totalBudgetMs = 24_000;
    /** Time in ms reserved for the final API path. */
    private long apiReserveMs = 8_000;
    /** Maximum time in ms for one attempt, including its probe. */
    private long maxAttemptMs = 16_000;
    /** Maximum concurrent turns and worker threads; zero uses two. */
    private int concurrency = 2;
    /** Isolated child working directory; adapters resolve it under the project root. */
    private String workdir = "var/g2-agent/cli-work";
    /** Per-backend breaker policy, in milliseconds. */
    private Breaker breaker = new Breaker();

    public boolean isEnabled() { return enabled; }
    public void setEnabled(boolean value) { enabled = value; }
    public List<String> getOrder() { return order; }
    public void setOrder(List<String> value) { order = value == null ? List.of() : List.copyOf(value); }
    public long getTotalBudgetMs() { return Math.min(24_000, totalBudgetMs > 0 ? totalBudgetMs : 24_000); }
    public void setTotalBudgetMs(long value) { totalBudgetMs = value; }
    public long getApiReserveMs() { return Math.max(0, Math.min(getTotalBudgetMs(), apiReserveMs)); }
    public void setApiReserveMs(long value) { apiReserveMs = value; }
    public long getMaxAttemptMs() { return maxAttemptMs > 0 ? Math.min(24_000, maxAttemptMs) : 16_000; }
    public void setMaxAttemptMs(long value) { maxAttemptMs = value; }
    public int getConcurrency() { return concurrency > 0 ? Math.min(32, concurrency) : 2; }
    public void setConcurrency(int value) { concurrency = value; }
    public String getWorkdir() { return workdir; }
    public void setWorkdir(String value) { workdir = value; }
    public Breaker getBreaker() { return breaker; }
    public void setBreaker(Breaker value) { if (value != null) breaker = value; }

    /** Two ordinary failures open for 60s; quota failures open immediately for 15min. */
    public static class Breaker {
        /** Consecutive ordinary failures before opening; minimum one. */
        private int failureThreshold = 2;
        /** Ordinary cooldown in ms; minimum one. */
        private long cooldownMs = 60_000;
        /** Usage-limit cooldown in ms; never shorter than the ordinary cooldown. */
        private long usageLimitCooldownMs = 900_000;
        public int getFailureThreshold() { return Math.max(1, failureThreshold); }
        public void setFailureThreshold(int value) { failureThreshold = value; }
        public long getCooldownMs() { return Math.max(1, cooldownMs); }
        public void setCooldownMs(long value) { cooldownMs = value; }
        public long getUsageLimitCooldownMs() { return Math.max(getCooldownMs(), usageLimitCooldownMs); }
        public void setUsageLimitCooldownMs(long value) { usageLimitCooldownMs = value; }
    }
}
