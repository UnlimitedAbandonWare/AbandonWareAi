package com.abandonware.ai.agent.integrations.guard;

import java.util.Collection;
/**
 * @deprecated Legacy unused agent-integration citation gate; use
 * {@link com.example.lms.service.guard.CitationGate} as canonical CitationGate.
 */
@Deprecated(since = "2026-12", forRemoval = true)
public final class CitationGate {
    private final int minCitations;
    public CitationGate() { this(3); }
    public CitationGate(int minCitations) { this.minCitations = Math.max(0, minCitations); }
    public boolean allow(Collection<?> citations) {
        int n = (citations == null) ? 0 : citations.size();
        return n >= minCitations;
    }
}