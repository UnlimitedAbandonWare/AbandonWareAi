package com.example.lms.agent.search;

import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.*;

class SearchHandoffPolicyTest {
    @Test void quotaAndRateAreTheOnlyGrokHandoffs() {
        assertTrue(SearchHandoffPolicy.quotaOnly("rate_limited"));
        assertTrue(SearchHandoffPolicy.quotaOnly("quota_exceeded"));
        assertFalse(SearchHandoffPolicy.quotaOnly("provider_unauthorized"));
        assertFalse(SearchHandoffPolicy.quotaOnly("provider_not_configured"));
        assertFalse(SearchHandoffPolicy.quotaOnly("gemini_grounding_missing"));
    }

    @Test void groundingRestrictionIsNotAProviderFailure() {
        assertTrue(SearchHandoffPolicy.groundingRestricted("gemini_grounding_missing"));
        assertTrue(SearchHandoffPolicy.groundingRestricted("GROUNDING_RESTRICTED"));
        assertFalse(SearchHandoffPolicy.providerFailure("gemini_grounding_missing"));
        assertTrue(SearchHandoffPolicy.providerFailure("rate_limited"));
        assertTrue(SearchHandoffPolicy.authOrUnconfigured("provider_unauthorized"));
        assertTrue(SearchHandoffPolicy.authOrUnconfigured("provider_not_configured"));
        assertFalse(SearchHandoffPolicy.authOrUnconfigured("rate_limited"));
    }
}
