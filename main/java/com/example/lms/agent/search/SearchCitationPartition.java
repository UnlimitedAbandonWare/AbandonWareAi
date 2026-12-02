package com.example.lms.agent.search;

import com.example.lms.agent.roster.ProductAgent.Citation;
import java.util.List;

/** Keeps citations from one provider. Restricted Gemini chunks are withheld. */
public final class SearchCitationPartition {
    private SearchCitationPartition() {}

    public static List<Citation> admit(String provider, List<Citation> citations, boolean groundingRestricted) {
        if (provider == null || provider.isBlank() || citations == null) return List.of();
        if (groundingRestricted && provider.startsWith("gemini")) return List.of();
        return citations.stream()
                .filter(citation -> citation != null && provider.equals(citation.source()))
                .filter(citation -> SearchFallbackChain.safeUrl(citation.url()))
                .limit(8)
                .toList();
    }
}
