package com.example.lms.gptsearch.decision;

import com.example.lms.nlp.QueryIntentSignals.IntentSignalResult;
import java.util.List;
import java.util.Set;

/** Chooses the least costly retrieval route that can satisfy the observed intent. */
public final class DynamicRagRoutePolicy {
    private DynamicRagRoutePolicy() {}

    public enum DynamicRagRoute {
        DIRECT_ANSWER(0, 0, List.of(), false, false),
        LITE_RAG(4, 1, List.of("pre_support", "burst_attack"), false, true),
        WEB_SEARCH_RAG(8, 2, List.of("pre_support", "burst_attack", "recovery_swap"), false, true),
        GRAPH_RAG(10, 3, List.of("pre_support", "burst_attack", "parallel_linkage", "recovery_swap"),
                false, false),
        HYBRID_AGENTIC_RAG(12, 4, List.of("pre_support", "burst_attack", "parallel_linkage", "defense_verify",
                "recovery_swap", "recirculate"), true, false);

        private static final Set<Integer> COOLDOWN_NON_RETRYABLE = Set.of(401, 403, 429);

        private final int maxTopK;
        private final int maxQueries;
        private final List<String> agentRoles;
        private final boolean requiresIndependentVerify;
        private final boolean earlyStopOnSufficientEvidence;

        DynamicRagRoute(int maxTopK, int maxQueries, List<String> agentRoles,
                        boolean requiresIndependentVerify, boolean earlyStopOnSufficientEvidence) {
            this.maxTopK = maxTopK;
            this.maxQueries = maxQueries;
            this.agentRoles = List.copyOf(agentRoles);
            this.requiresIndependentVerify = requiresIndependentVerify;
            this.earlyStopOnSufficientEvidence = earlyStopOnSufficientEvidence;
        }

        public int limitTopK(int requested) { return Math.min(maxTopK, Math.max(1, requested)); }
        public int maxQueries() { return maxQueries; }
        public boolean usesGraph() { return this == GRAPH_RAG || this == HYBRID_AGENTIC_RAG; }
        public List<String> agentRoles() { return agentRoles; }
        public boolean requiresIndependentVerify() { return requiresIndependentVerify; }
        public boolean earlyStopOnSufficientEvidence() { return earlyStopOnSufficientEvidence; }
        public Set<Integer> cooldownNonRetryable() { return COOLDOWN_NON_RETRYABLE; }
    }

    enum DefinitionIntent { NONE, GENERAL_CONCEPT, NAMED_SUBJECT }

    enum Freshness { UNSPECIFIED, STABLE_KNOWLEDGE, VOLATILE_FACT }

    record Selection(DynamicRagRoute route, SearchDecision.Depth depth, String reason) {}

    static Selection select(IntentSignalResult intent, Freshness freshness, DefinitionIntent definition,
                            boolean explicitLookup, boolean verification, boolean namedSubject,
                            boolean localOrRecommendation, boolean sessionContext, boolean inferFacts) {
        if (freshness == Freshness.STABLE_KNOWLEDGE) {
            return light(DynamicRagRoute.DIRECT_ANSWER, definition == DefinitionIntent.GENERAL_CONCEPT
                    ? "general_concept_definition" : "self_contained_task");
        }
        boolean current = freshness == Freshness.VOLATILE_FACT;
        if (sessionContext && !current && !explicitLookup) {
            return light(DynamicRagRoute.DIRECT_ANSWER, "session_context");
        }
        if (explicitLookup && verification) {
            return deep(DynamicRagRoute.HYBRID_AGENTIC_RAG, "explicit_cross_verification");
        }
        boolean namedDefinition = definition == DefinitionIntent.NAMED_SUBJECT;
        if (!namedDefinition && intent.hasMultiHopRelationCue()) {
            return current || verification || explicitLookup || intent.compound()
                    ? deep(DynamicRagRoute.HYBRID_AGENTIC_RAG, "relation_requires_cross_check")
                    : deep(DynamicRagRoute.GRAPH_RAG, "multi_hop_relation");
        }
        if (current || verification) {
            return intent.hasExternalComparisonCue()
                    ? deep(DynamicRagRoute.WEB_SEARCH_RAG, "time_sensitive_comparison")
                    : light(DynamicRagRoute.WEB_SEARCH_RAG, "current_or_verified_fact");
        }
        if (intent.hasPriorEntityAttributeCue()) return light(DynamicRagRoute.LITE_RAG, "prior_entity_attribute");
        if (explicitLookup) return light(DynamicRagRoute.WEB_SEARCH_RAG, "explicit_web_lookup");
        if (intent.hasExternalComparisonCue()) return deep(DynamicRagRoute.WEB_SEARCH_RAG, "external_comparison");
        if (namedDefinition || namedSubject || localOrRecommendation || (inferFacts && intent.hasFactualLookupCue())) {
            return light(DynamicRagRoute.LITE_RAG, "bounded_factual_lookup");
        }
        return light(DynamicRagRoute.DIRECT_ANSWER, "no_external_evidence_needed");
    }

    private static Selection light(DynamicRagRoute route, String reason) {
        return new Selection(route, SearchDecision.Depth.LIGHT, reason);
    }

    private static Selection deep(DynamicRagRoute route, String reason) {
        return new Selection(route, SearchDecision.Depth.DEEP, reason);
    }
}
