package com.example.lms.gptsearch.decision;

import com.example.lms.gptsearch.web.ProviderId;
import com.example.lms.gptsearch.decision.DynamicRagRoutePolicy.DynamicRagRoute;
import java.util.List;



/**
 * Encapsulates the output of the search decision engine.  A decision
 * determines whether a search should be executed, the depth (LIGHT or
 * DEEP), the providers to use and the number of results to fetch.
 */
public class SearchDecision {
    private final boolean shouldSearch;
    private final Depth depth;
    private final List<ProviderId> providers;
    private final int topK;
    private final String reason;
    private final DynamicRagRoute route;
    private final RoutingConstraintDecision constraintDecision;

    public enum Depth { LIGHT, DEEP }

    public SearchDecision(boolean shouldSearch, Depth depth, List<ProviderId> providers, int topK, String reason) {
        this(shouldSearch, depth, providers, topK, reason, !shouldSearch ? DynamicRagRoute.DIRECT_ANSWER
                : depth == Depth.DEEP ? DynamicRagRoute.HYBRID_AGENTIC_RAG : DynamicRagRoute.LITE_RAG, null);
    }

    public SearchDecision(boolean shouldSearch, Depth depth, List<ProviderId> providers, int topK,
                          String reason, DynamicRagRoute route) {
        this(shouldSearch, depth, providers, topK, reason, route, null);
    }

    public SearchDecision(boolean shouldSearch, Depth depth, List<ProviderId> providers, int topK,
                          String reason, DynamicRagRoute route, RoutingConstraintDecision constraintDecision) {
        this.shouldSearch = shouldSearch;
        this.depth = depth;
        this.providers = providers;
        this.topK = topK;
        this.reason = reason;
        this.route = route;
        this.constraintDecision = constraintDecision;
    }

    public boolean shouldSearch() {
        return shouldSearch;
    }

    public Depth depth() {
        return depth;
    }

    public List<ProviderId> providers() {
        return providers;
    }

    public int topK() {
        return topK;
    }

    public DynamicRagRoute route() {
        return route;
    }

    public String reason() {
        return reason;
    }

    public RoutingConstraintDecision constraintDecision() {
        return constraintDecision;
    }
}