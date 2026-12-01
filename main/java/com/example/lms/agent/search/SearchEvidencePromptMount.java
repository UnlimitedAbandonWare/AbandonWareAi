package com.example.lms.agent.search;

import com.example.lms.agent.roster.ProductAgent.Citation;
import java.util.List;

/**
 * Mounts evidence from one provider. Does not call PromptBuilder.
 * <p>Restricted chunks are not accepted as a body argument and cannot be appended.
 */
public final class SearchEvidencePromptMount {
    private SearchEvidencePromptMount() {}

    public static String mount(String provider, String allowedReasoning, List<Citation> citations,
                               boolean groundingRestricted) {
        String reasoning = allowedReasoning == null ? "" : allowedReasoning.strip();
        var admitted = SearchCitationPartition.admit(provider, citations, groundingRestricted);
        if (admitted.isEmpty()) return reasoning;
        var text = new StringBuilder(reasoning);
        for (Citation citation : admitted) {
            if (!text.isEmpty()) text.append('\n');
            text.append(citation.title() == null ? "" : citation.title().strip());
            text.append("\nURL: ").append(citation.url());
        }
        return text.toString().strip();
    }
}
