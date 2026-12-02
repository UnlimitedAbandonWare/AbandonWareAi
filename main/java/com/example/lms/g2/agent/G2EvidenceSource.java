package com.example.lms.g2.agent;

import java.time.Duration;
import java.util.List;

/**
 * t369u contract (Grok, 2026-11-10 KST): an evidence source for the G2 agent pipeline.
 * Implementations must return within {@code budget} (best effort), never throw for
 * provider failures (return an empty list and log a reason code), and never log key values.
 */
public interface G2EvidenceSource {
    /** Short stable name, e.g. "brave" or "graph-rag". */
    String name();

    /** Fetch up to {@code maxItems} evidence items for {@code query} within {@code budget}. */
    List<G2Evidence> fetch(String query, int maxItems, Duration budget);
}