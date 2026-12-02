package com.example.lms.agent.search;

import org.springframework.core.env.Environment;

import java.time.Instant;
import java.time.LocalDateTime;
import java.time.OffsetDateTime;
import java.time.ZoneId;
import java.time.format.DateTimeParseException;

/**
 * Scheduled KST cutoff gate for Grok CLI auto-routing and fallback exclusion.
 *
 * <p>Preserves all Grok CLI sources, auth, and configuration switches so re-activation
 * remains a pure configuration toggle ({@code grok.cli.sunset-override-enabled=true}).
 */
public final class GrokCliSunsetPolicy {

    public static final String PROP_AUTO_DISABLE_AFTER_KST = "grok.cli.auto-disable-after-kst";
    public static final String DEFAULT_CUTOFF_KST = "2026-12-13T00:00:00+09:00";
    public static final String PROP_OVERRIDE_ENABLED = "grok.cli.sunset-override-enabled";
    public static final String REASON_AUTO_DISABLED = "grok_cli_auto_disabled_20261213";
    private static final ZoneId KST = ZoneId.of("Asia/Seoul");

    private GrokCliSunsetPolicy() {
    }

    public record Evaluation(
            boolean autoDisabled,
            boolean pastCutoff,
            boolean overrideActive,
            String reasonCode,
            Instant cutoffInstant) {
    }

    public static Evaluation evaluate(Environment env, Instant now) {
        String rawCutoff = env == null ? DEFAULT_CUTOFF_KST
                : env.getProperty(PROP_AUTO_DISABLE_AFTER_KST, DEFAULT_CUTOFF_KST);
        Instant cutoff = parseCutoff(rawCutoff);
        boolean overrideActive = env != null && Boolean.TRUE.equals(
                env.getProperty(PROP_OVERRIDE_ENABLED, Boolean.class, false));
        Instant effectiveNow = now == null ? Instant.now() : now;
        boolean pastCutoff = !effectiveNow.isBefore(cutoff);
        boolean autoDisabled = pastCutoff && !overrideActive;
        String reason = autoDisabled ? REASON_AUTO_DISABLED
                : (pastCutoff ? "grok_cli_sunset_override_active" : "grok_cli_active_window");
        return new Evaluation(autoDisabled, pastCutoff, overrideActive, reason, cutoff);
    }

    static Instant parseCutoff(String rawCutoff) {
        if (rawCutoff == null || rawCutoff.isBlank()) {
            return OffsetDateTime.parse(DEFAULT_CUTOFF_KST).toInstant();
        }
        String trimmed = rawCutoff.trim();
        try {
            return OffsetDateTime.parse(trimmed).toInstant();
        } catch (DateTimeParseException ignored) {
        }
        try {
            return LocalDateTime.parse(trimmed).atZone(KST).toInstant();
        } catch (DateTimeParseException ignored) {
        }
        return OffsetDateTime.parse(DEFAULT_CUTOFF_KST).toInstant();
    }
}
