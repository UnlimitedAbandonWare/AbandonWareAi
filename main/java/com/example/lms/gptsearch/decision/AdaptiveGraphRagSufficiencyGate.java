package com.example.lms.gptsearch.decision;

import com.example.lms.gptsearch.decision.RoutingConstraintDecision.Intent;
import com.example.lms.gptsearch.decision.RoutingConstraintDecision.TriConstraint;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Objects;
import java.util.Optional;
import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;

/**
 * Adaptive Web / RAG / GraphRAG mode selector, evidence sufficiency &amp; contradiction gate,
 * bounded 1-step DRIFT expansion planner, and version-bound scoped cache isolator (C12, §9).
 *
 * <p>Adapts the algorithmic strengths of Microsoft GraphRAG (Basic / Local / Global / DRIFT)
 * natively onto AbandonWareAi's Java 17 + LangChain4j 1.0.1 stack without foreign runtime dependencies.
 */
public final class AdaptiveGraphRagSufficiencyGate {

    public enum GraphSearchMode {
        /** General concepts, casual chat, pure text transforms — no retrieval. */
        NONE,
        /** Latest external facts / official public docs — web search only. */
        WEB_ONLY,
        /** Single-document / direct chunk lookup (Microsoft GraphRAG Basic Search equivalent). */
        BASIC_VECTOR,
        /** Entity-neighborhood &amp; explicit 1-2 hop relation lookup (Microsoft Local Search equivalent). */
        LOCAL_ENTITY_GRAPH,
        /** Corpus-wide architecture/theme synthesis across summaries (Microsoft Global Search equivalent). */
        GLOBAL_SUMMARY_RAG,
        /** Primer overview + targeted entity/relation gap follow-up (Microsoft DRIFT Search equivalent). */
        DRIFT_HYBRID_EXPAND,
        /** Explicit cross-check comparing external web sources with internal docs/graph. */
        WEB_PLUS_INTERNAL_COMPARE
    }

    public record EvidenceCandidate(
            String id,
            String sourceKind, // WEB, VECTOR, GRAPH_LOCAL, GRAPH_COMMUNITY
            String entityOrTopic,
            String attributeKey,
            String claimValue,
            String asOfDate,
            double relevanceScore,
            boolean authorizedScope) {
    }

    public record ContradictionPair(
            String entityOrTopic,
            String attributeKey,
            EvidenceCandidate first,
            EvidenceCandidate second,
            String resolutionPolicy) {
    }

    public record SufficiencyVerdict(
            boolean sufficient,
            double coverageRatio,
            List<String> coveredFacets,
            List<String> missingFacets,
            List<ContradictionPair> contradictions,
            List<EvidenceCandidate> retainedEvidence,
            boolean recommendDriftFollowUp,
            String driftFollowUpQuery) {
    }

    /**
     * Immutable cache key strictly isolating user, session, graph scope, corpus/graph version,
     * and active routing constraint signature (§9).
     */
    public record ScopedRetrievalCacheKey(
            String userScope,
            String sessionId,
            String graphScope,
            String corpusDataVersion,
            String constraintSignature,
            GraphSearchMode graphMode,
            String normalizedQuery) {

        public ScopedRetrievalCacheKey {
            userScope = normalizeRequiredScope(userScope, "anonymous");
            sessionId = normalizeRequiredScope(sessionId, "stateless");
            graphScope = normalizeRequiredScope(graphScope, "public-default");
            corpusDataVersion = normalizeRequiredScope(corpusDataVersion, "v0");
            constraintSignature = normalizeRequiredScope(constraintSignature, "default");
            graphMode = Objects.requireNonNullElse(graphMode, GraphSearchMode.NONE);
            normalizedQuery = normalizedQuery == null ? "" : normalizedQuery.strip().toLowerCase(Locale.ROOT);
        }

        private static String normalizeRequiredScope(String val, String fallback) {
            return (val == null || val.isBlank()) ? fallback : val.strip();
        }
    }

    /** Version-validated bounded cache ensuring stale corpus/graph versions never serve hits. */
    public static final class VersionedScopedCache<V> {
        private final Map<ScopedRetrievalCacheKey, V> store = new ConcurrentHashMap<>();
        private volatile String activeCorpusDataVersion;

        public VersionedScopedCache(String initialCorpusDataVersion) {
            this.activeCorpusDataVersion = Objects.requireNonNullElse(initialCorpusDataVersion, "v1");
        }

        public void updateCorpusDataVersion(String newVersion) {
            String next = Objects.requireNonNullElse(newVersion, "v1");
            if (!next.equals(this.activeCorpusDataVersion)) {
                this.activeCorpusDataVersion = next;
                store.keySet().removeIf(k -> !next.equals(k.corpusDataVersion()));
            }
        }

        public String activeCorpusDataVersion() {
            return activeCorpusDataVersion;
        }

        public void put(ScopedRetrievalCacheKey key, V value) {
            Objects.requireNonNull(key, "key");
            if (!activeCorpusDataVersion.equals(key.corpusDataVersion())) {
                return;
            }
            if (isMissingOrUnverifiedIsolationScope(key)) {
                return;
            }
            store.put(key, value);
        }

        public Optional<V> getIfValid(ScopedRetrievalCacheKey key) {
            if (key == null || !activeCorpusDataVersion.equals(key.corpusDataVersion())) {
                return Optional.empty();
            }
            if (isMissingOrUnverifiedIsolationScope(key)) {
                return Optional.empty();
            }
            return Optional.ofNullable(store.get(key));
        }

        private static boolean isMissingOrUnverifiedIsolationScope(ScopedRetrievalCacheKey key) {
            return "anonymous".equalsIgnoreCase(key.userScope())
                    || "stateless".equalsIgnoreCase(key.sessionId())
                    || "unverified".equalsIgnoreCase(key.userScope())
                    || "unverified".equalsIgnoreCase(key.sessionId())
                    || "unverified".equalsIgnoreCase(key.graphScope());
        }
    }

    /** Per-turn atomic call deduplicator preventing repeated identical searches across prefetch/main/DRIFT. */
    public static final class TurnSearchDeduplicator {
        private final Set<String> executedSignatures = new LinkedHashSet<>();

        public synchronized boolean tryAcquire(String backend, String query, String scopeSignature) {
            String sig = (backend == null ? "default" : backend.trim().toLowerCase(Locale.ROOT))
                    + "|" + (query == null ? "" : query.trim().replaceAll("\\s+", " ").toLowerCase(Locale.ROOT))
                    + "|" + (scopeSignature == null ? "" : scopeSignature.trim());
            return executedSignatures.add(sig);
        }

        public synchronized int uniqueCallCount() {
            return executedSignatures.size();
        }
    }

    private AdaptiveGraphRagSufficiencyGate() {
    }

    public static GraphSearchMode selectMode(RoutingConstraintDecision decision, String rawQuery) {
        Objects.requireNonNull(decision, "decision");
        String q = rawQuery == null ? "" : rawQuery.strip();
        boolean needWeb = decision.webSearchConstraint() == TriConstraint.REQUIRED;
        boolean needRag = decision.ragConstraint() == TriConstraint.REQUIRED;
        boolean needGraph = decision.graphRagConstraint() == TriConstraint.REQUIRED;

        if (needWeb && (needRag || needGraph)) {
            return GraphSearchMode.WEB_PLUS_INTERNAL_COMPARE;
        }
        if (needWeb) {
            return GraphSearchMode.WEB_ONLY;
        }
        if (!needRag && !needGraph) {
            return GraphSearchMode.NONE;
        }
        if (needGraph) {
            boolean multiHopExploratory = decision.multiIntent()
                    || q.matches("(?is).*(?:단계별|전체\\s*흐름|모순|충돌|인과\\s*관계|밸류체인|공급망|어떻게\\s*연결).*");
            return multiHopExploratory ? GraphSearchMode.DRIFT_HYBRID_EXPAND : GraphSearchMode.LOCAL_ENTITY_GRAPH;
        }
        if (decision.intent() == Intent.INTERNAL_SYSTEM_ARCHITECTURE
                && q.matches("(?is).*(?:전체|전반|요약|차이|개요|구조).*")) {
            return GraphSearchMode.GLOBAL_SUMMARY_RAG;
        }
        return GraphSearchMode.BASIC_VECTOR;
    }

    /**
     * Evaluates retrieved candidates for facet coverage and inter-source contradictions,
     * preserving both sides of any conflict and recommending at most 1 DRIFT expansion on missing facets.
     */
    public static SufficiencyVerdict evaluateSufficiencyAndConflicts(
            String originalQuery,
            List<String> requiredFacets,
            List<EvidenceCandidate> candidates,
            double relevanceThreshold,
            boolean driftAlreadyExecuted,
            boolean expansionPermitted) {
        List<String> facets = (requiredFacets == null || requiredFacets.isEmpty())
                ? List.of("primary") : requiredFacets;
        List<EvidenceCandidate> authorizedRelevant = new ArrayList<>();
        if (candidates != null) {
            for (EvidenceCandidate c : candidates) {
                if (c != null && c.authorizedScope() && c.relevanceScore() >= relevanceThreshold) {
                    authorizedRelevant.add(c);
                }
            }
        }

        // Detect contradictions on (entityOrTopic, attributeKey) with incompatible claimValue
        List<ContradictionPair> contradictions = new ArrayList<>();
        Map<String, EvidenceCandidate> firstBySlot = new LinkedHashMap<>();
        Set<String> protectedConflictIds = new LinkedHashSet<>();
        for (EvidenceCandidate c : authorizedRelevant) {
            if (c.entityOrTopic() == null || c.attributeKey() == null || c.claimValue() == null) continue;
            String slot = c.entityOrTopic().trim().toLowerCase(Locale.ROOT)
                    + "::" + c.attributeKey().trim().toLowerCase(Locale.ROOT);
            EvidenceCandidate prev = firstBySlot.get(slot);
            if (prev == null) {
                firstBySlot.put(slot, c);
            } else if (!prev.claimValue().trim().equalsIgnoreCase(c.claimValue().trim())) {
                String policy = (prev.asOfDate() != null && c.asOfDate() != null && !prev.asOfDate().equals(c.asOfDate()))
                        ? "PRESERVE_BOTH_AS_TEMPORAL_CHANGE_HISTORY"
                        : "PRESERVE_BOTH_WITH_SOURCE_AND_DATE_ATTRIBUTION";
                contradictions.add(new ContradictionPair(c.entityOrTopic(), c.attributeKey(), prev, c, policy));
                protectedConflictIds.add(prev.id());
                protectedConflictIds.add(c.id());
            }
        }

        // Ensure conflicting counter-evidence survives top-K ranking (P6 Principle 5!)
        List<EvidenceCandidate> retained = new ArrayList<>();
        for (EvidenceCandidate c : authorizedRelevant) {
            if (protectedConflictIds.contains(c.id()) || retained.size() < 8) {
                retained.add(c);
            }
        }

        List<String> covered = new ArrayList<>();
        List<String> missing = new ArrayList<>();
        for (String f : facets) {
            String fl = f.toLowerCase(Locale.ROOT);
            boolean hit = "primary".equals(fl)
                    ? !retained.isEmpty()
                    : retained.stream().anyMatch(c ->
                            (c.entityOrTopic() != null && c.entityOrTopic().toLowerCase(Locale.ROOT).contains(fl))
                                    || (c.attributeKey() != null && c.attributeKey().toLowerCase(Locale.ROOT).contains(fl))
                                    || (c.claimValue() != null && c.claimValue().toLowerCase(Locale.ROOT).contains(fl)));
            if (hit) covered.add(f);
            else missing.add(f);
        }

        double coverageRatio = facets.isEmpty() ? 1.0 : (double) covered.size() / (double) facets.size();
        boolean sufficient = missing.isEmpty() && !retained.isEmpty();
        boolean recommendDrift = !sufficient && !driftAlreadyExecuted && expansionPermitted && !missing.isEmpty();
        String driftQuery = recommendDrift
                ? ((originalQuery == null ? "" : originalQuery.strip()) + " " + missing.get(0)).strip()
                : null;

        return new SufficiencyVerdict(
                sufficient,
                Math.round(coverageRatio * 10000.0) / 10000.0,
                List.copyOf(covered),
                List.copyOf(missing),
                List.copyOf(contradictions),
                List.copyOf(retained),
                recommendDrift,
                driftQuery
        );
    }
}
