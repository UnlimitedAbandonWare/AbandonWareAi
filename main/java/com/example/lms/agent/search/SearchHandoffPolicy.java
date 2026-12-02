package com.example.lms.agent.search;

/**
 * Pure route decision for one answer. Grounding restriction is not a provider failure.
 * <p>Quota and rate may hand off once. Auth, missing configuration, and grounding do not.
 */
public final class SearchHandoffPolicy {
    private SearchHandoffPolicy() {}

    public static boolean quotaOnly(String reasonCode) {
        return "rate_limited".equals(reasonCode) || "quota_exceeded".equals(reasonCode);
    }

    public static boolean groundingRestricted(String reasonCode) {
        return "gemini_grounding_missing".equals(reasonCode) || "GROUNDING_RESTRICTED".equals(reasonCode);
    }

    /** Auth and other real provider failures stay failures. Grounding restriction does not. */
    public static boolean providerFailure(String reasonCode) {
        return reasonCode != null && !reasonCode.isBlank() && !groundingRestricted(reasonCode);
    }

    public static boolean authOrUnconfigured(String reasonCode) {
        return "provider_unauthorized".equals(reasonCode) || "provider_not_configured".equals(reasonCode);
    }

    public static boolean sunsetDisabled(String reasonCode) {
        return GrokCliSunsetPolicy.REASON_AUTO_DISABLED.equals(reasonCode);
    }
}
