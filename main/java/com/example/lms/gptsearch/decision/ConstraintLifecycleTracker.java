package com.example.lms.gptsearch.decision;

import com.example.lms.gptsearch.decision.RoutingConstraintDecision.ForbiddenAction;
import com.example.lms.gptsearch.decision.RoutingConstraintDecision.Intent;
import com.example.lms.gptsearch.decision.RoutingConstraintDecision.TimeScope;
import com.example.lms.gptsearch.decision.RoutingConstraintDecision.TriConstraint;
import com.example.lms.search.TraceStore;

import java.util.ArrayList;
import java.util.EnumMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.UUID;

/**
 * End-to-end 7-state constraint lifecycle tracker &amp; turn-scoped TraceStore isolator (C8, §6).
 *
 * <p>Distinguishes:
 * <ol>
 *   <li>{@link Stage#REQUIRED} — obligation determined by routing</li>
 *   <li>{@link Stage#SCHEDULED} — execution plan assigned an attempt</li>
 *   <li>{@link Stage#STARTED} — retriever/tool/verifier actually entered execution</li>
 *   <li>{@link Stage#SUCCEEDED} — execution returned without transport error (even if 0 hits)</li>
 *   <li>{@link Stage#VALID_EVIDENCE_RETURNED} — non-empty, relevant, scope-authorized evidence validated</li>
 *   <li>{@link Stage#USED_IN_FINAL_ANSWER} — validated evidence injected into prompt &amp; grounded in final reply</li>
 *   <li>{@link Stage#FAILED_OR_INCOMPLETE} — omitted, errored, empty/irrelevant, or dropped before final answer</li>
 * </ol>
 */
public final class ConstraintLifecycleTracker {

    public static final List<String> TURN_SCOPED_TRACE_KEYS = List.of(
            "chat.routing.constraint.turnId",
            "chat.routing.constraint.intent",
            "chat.routing.constraint.complexity",
            "chat.routing.constraint.freshnessScope",
            "chat.routing.constraint.webSearch",
            "chat.routing.constraint.rag",
            "chat.routing.constraint.graphRag",
            "chat.routing.constraint.verbosity",
            "chat.routing.constraint.outputFormat",
            "chat.routing.constraint.coverage",
            "chat.routing.constraint.reasoningEffort",
            "chat.routing.constraint.candidateTier",
            "chat.routing.constraint.uncertaintyDisclosure",
            "chat.routing.constraint.noSourceMutation",
            "chat.routing.constraint.lifecycleVerdict"
    );

    public enum ObligationKind {
        WEB_SEARCH,
        INTERNAL_RAG,
        GRAPH_RAG,
        EVIDENCE_GROUNDING,
        UNCERTAINTY_DISCLOSURE
    }

    public enum Stage {
        REQUIRED,
        SCHEDULED,
        STARTED,
        SUCCEEDED,
        VALID_EVIDENCE_RETURNED,
        USED_IN_FINAL_ANSWER,
        FAILED_OR_INCOMPLETE
    }

    public record ObligationRecord(
            ObligationKind kind,
            Stage stage,
            int attemptCount,
            String lastAttemptId,
            int validEvidenceCount,
            int citedInAnswerCount,
            String failureReason) {
    }

    public record FinalLifecycleReport(
            String turnId,
            boolean allSatisfied,
            Map<ObligationKind, ObligationRecord> obligations,
            List<String> violations) {
    }

    /** Semantic validation result separated from syntactic JSON Schema validation (§6). */
    public record SemanticValidationResult(boolean valid, List<String> semanticConflicts) {
    }

    private final String turnId;
    private final RoutingConstraintDecision decision;
    private final Map<ObligationKind, ObligationRecord> state = new EnumMap<>(ObligationKind.class);
    private final List<String> prohibitionViolations = new ArrayList<>();
    private boolean closed;

    public ConstraintLifecycleTracker(String turnId, RoutingConstraintDecision decision) {
        this.turnId = (turnId == null || turnId.isBlank()) ? "turn-" + UUID.randomUUID() : turnId.strip();
        this.decision = Objects.requireNonNull(decision, "decision");
        initObligations(decision);
    }

    private void initObligations(RoutingConstraintDecision d) {
        if (d.webSearchConstraint() == TriConstraint.REQUIRED) {
            putInitial(ObligationKind.WEB_SEARCH);
        }
        if (d.ragConstraint() == TriConstraint.REQUIRED) {
            putInitial(ObligationKind.INTERNAL_RAG);
        }
        if (d.graphRagConstraint() == TriConstraint.REQUIRED) {
            putInitial(ObligationKind.GRAPH_RAG);
        }
        if (d.evidenceRequired()) {
            putInitial(ObligationKind.EVIDENCE_GROUNDING);
        }
        if (d.uncertaintyDisclosureRequired()) {
            putInitial(ObligationKind.UNCERTAINTY_DISCLOSURE);
        }
    }

    private void putInitial(ObligationKind kind) {
        state.put(kind, new ObligationRecord(kind, Stage.REQUIRED, 0, null, 0, 0, null));
    }

    public String turnId() {
        return turnId;
    }

    public RoutingConstraintDecision decision() {
        return decision;
    }

    /** Clears any stale constraint keys from prior turns on the current thread and binds this turnId. */
    public void bindTurnTraceScope() {
        clearTurnTraceScope();
        TraceStore.put("chat.routing.constraint.turnId", turnId);
    }

    public static void clearTurnTraceScope() {
        for (String key : TURN_SCOPED_TRACE_KEYS) {
            TraceStore.put(key, null);
        }
    }

    public synchronized void markScheduled(ObligationKind kind, String attemptId) {
        if (closed) return;
        ObligationRecord cur = state.get(kind);
        if (cur == null) {
            cur = new ObligationRecord(kind, Stage.REQUIRED, 0, null, 0, 0, null);
        }
        if (cur.stage() == Stage.REQUIRED || cur.stage() == Stage.FAILED_OR_INCOMPLETE) {
            state.put(kind, new ObligationRecord(kind, Stage.SCHEDULED, cur.attemptCount() + 1,
                    attemptId, cur.validEvidenceCount(), cur.citedInAnswerCount(), null));
        }
    }

    public synchronized void markStarted(ObligationKind kind, String attemptId) {
        if (closed) return;
        checkProhibitionOnStart(kind);
        ObligationRecord cur = state.get(kind);
        if (cur == null) return;
        if (cur.stage() == Stage.REQUIRED || cur.stage() == Stage.SCHEDULED || cur.stage() == Stage.FAILED_OR_INCOMPLETE) {
            int attempts = cur.stage() == Stage.SCHEDULED ? cur.attemptCount() : cur.attemptCount() + 1;
            state.put(kind, new ObligationRecord(kind, Stage.STARTED, attempts,
                    attemptId != null ? attemptId : cur.lastAttemptId(), 0, 0, null));
        }
    }

    public synchronized void markSucceededRaw(ObligationKind kind) {
        if (closed) return;
        ObligationRecord cur = state.get(kind);
        if (cur != null && cur.stage() == Stage.STARTED) {
            state.put(kind, new ObligationRecord(kind, Stage.SUCCEEDED, cur.attemptCount(),
                    cur.lastAttemptId(), 0, 0, null));
        }
    }

    public synchronized void markValidEvidenceReturned(ObligationKind kind, int validCount) {
        if (closed) return;
        ObligationRecord cur = state.get(kind);
        if (cur == null) return;
        if (validCount <= 0 || cur.attemptCount() <= 0) {
            state.put(kind, new ObligationRecord(kind, Stage.FAILED_OR_INCOMPLETE, cur.attemptCount(),
                    cur.lastAttemptId(), 0, 0, "ZERO_VALID_EVIDENCE_RETURNED"));
            return;
        }
        if (cur.stage() == Stage.STARTED || cur.stage() == Stage.SUCCEEDED || cur.stage() == Stage.VALID_EVIDENCE_RETURNED) {
            state.put(kind, new ObligationRecord(kind, Stage.VALID_EVIDENCE_RETURNED, cur.attemptCount(),
                    cur.lastAttemptId(), validCount, cur.citedInAnswerCount(), null));
        }
    }

    public synchronized void markUsedInFinalAnswer(ObligationKind kind, int usedCount) {
        if (closed) return;
        ObligationRecord cur = state.get(kind);
        if (cur == null) return;
        if (kind == ObligationKind.UNCERTAINTY_DISCLOSURE) {
            if (usedCount > 0) {
                state.put(kind, new ObligationRecord(kind, Stage.USED_IN_FINAL_ANSWER,
                        Math.max(1, cur.attemptCount()), cur.lastAttemptId(), 1, usedCount, null));
            }
            return;
        }
        // Flag-only calls, unstarted/unvalidated calls, or usedCount > validEvidenceCount MUST fail closed!
        if (cur.stage() != Stage.VALID_EVIDENCE_RETURNED || cur.validEvidenceCount() <= 0 || usedCount <= 0) {
            state.put(kind, new ObligationRecord(kind, Stage.FAILED_OR_INCOMPLETE, cur.attemptCount(),
                    cur.lastAttemptId(), cur.validEvidenceCount(), 0,
                    "CANNOT_CLAIM_USED_WITHOUT_VALIDATED_EVIDENCE"));
            return;
        }
        if (usedCount > cur.validEvidenceCount()) {
            state.put(kind, new ObligationRecord(kind, Stage.FAILED_OR_INCOMPLETE, cur.attemptCount(),
                    cur.lastAttemptId(), cur.validEvidenceCount(), 0,
                    "CLAIMED_USAGE_EXCEEDS_VALID_EVIDENCE_COUNT"));
            return;
        }
        state.put(kind, new ObligationRecord(kind, Stage.USED_IN_FINAL_ANSWER, cur.attemptCount(),
                cur.lastAttemptId(), cur.validEvidenceCount(), usedCount, null));
    }

    public synchronized void markFailed(ObligationKind kind, String reason) {
        if (closed) return;
        ObligationRecord cur = state.get(kind);
        if (cur != null) {
            state.put(kind, new ObligationRecord(kind, Stage.FAILED_OR_INCOMPLETE, cur.attemptCount(),
                    cur.lastAttemptId(), cur.validEvidenceCount(), cur.citedInAnswerCount(),
                    reason == null || reason.isBlank() ? "EXECUTION_FAILED" : reason));
        }
    }

    public synchronized void recordSourceMutationAttempt() {
        if (!decision.sourceMutationAllowed()
                || decision.forbiddenActions().contains(ForbiddenAction.SOURCE_MUTATION)) {
            prohibitionViolations.add("FORBIDDEN_SOURCE_MUTATION_ATTEMPTED");
        }
    }

    public synchronized void recordInternalDiagnosticLeak() {
        prohibitionViolations.add("INTERNAL_DIAGNOSTIC_LEAK_DETECTED");
    }

    private void checkProhibitionOnStart(ObligationKind kind) {
        if (kind == ObligationKind.WEB_SEARCH && decision.webSearchConstraint() == TriConstraint.FORBIDDEN) {
            prohibitionViolations.add("FORBIDDEN_WEB_SEARCH_STARTED");
        }
        if (kind == ObligationKind.GRAPH_RAG && decision.graphRagConstraint() == TriConstraint.FORBIDDEN) {
            prohibitionViolations.add("FORBIDDEN_GRAPH_RAG_STARTED");
        }
        if (kind == ObligationKind.INTERNAL_RAG && decision.ragConstraint() == TriConstraint.FORBIDDEN) {
            prohibitionViolations.add("FORBIDDEN_INTERNAL_RAG_STARTED");
        }
    }

    /**
     * Seals the turn before response commit: any obligation not at {@link Stage#USED_IN_FINAL_ANSWER}
     * transitions to {@link Stage#FAILED_OR_INCOMPLETE} with an explicit stage-specific violation code.
     */
    public synchronized FinalLifecycleReport finalizeTurn() {
        List<String> violations = new ArrayList<>(prohibitionViolations);
        Map<ObligationKind, ObligationRecord> finalized = new LinkedHashMap<>();
        for (var entry : state.entrySet()) {
            ObligationKind kind = entry.getKey();
            ObligationRecord rec = entry.getValue();
            if (rec.stage() != Stage.USED_IN_FINAL_ANSWER) {
                String reason = rec.failureReason() != null ? rec.failureReason()
                        : "INCOMPLETE_AT_STAGE_" + rec.stage().name();
                ObligationRecord failed = new ObligationRecord(kind, Stage.FAILED_OR_INCOMPLETE,
                        rec.attemptCount(), rec.lastAttemptId(), rec.validEvidenceCount(),
                        rec.citedInAnswerCount(), reason);
                finalized.put(kind, failed);
                violations.add(kind.name() + ":" + reason);
            } else {
                finalized.put(kind, rec);
            }
        }
        closed = true;
        boolean ok = violations.isEmpty();
        if (Objects.equals(turnId, TraceStore.get("chat.routing.constraint.turnId"))) {
            TraceStore.put("chat.routing.constraint.lifecycleVerdict", ok ? "SATISFIED" : "VIOLATED");
        }
        return new FinalLifecycleReport(turnId, ok, Map.copyOf(finalized), List.copyOf(violations));
    }

    /**
     * Validates semantic consistency of a schema-valid {@link RoutingConstraintDecision} (§6):
     * catches logical contradictions between fields even when JSON syntax &amp; enums match.
     */
    public static SemanticValidationResult validateStructuredSemantics(RoutingConstraintDecision d) {
        Objects.requireNonNull(d, "d");
        List<String> conflicts = new ArrayList<>();
        if (d.webSearchConstraint() == TriConstraint.REQUIRED
                && d.forbiddenActions().contains(ForbiddenAction.WEB_SEARCH)) {
            conflicts.add("CONFLICT_WEB_REQUIRED_AND_FORBIDDEN");
        }
        if (d.graphRagConstraint() == TriConstraint.REQUIRED
                && d.forbiddenActions().contains(ForbiddenAction.INTERNAL_GRAPH_SEARCH)) {
            conflicts.add("CONFLICT_GRAPH_REQUIRED_AND_FORBIDDEN");
        }
        if (d.sourceMutationAllowed() && d.forbiddenActions().contains(ForbiddenAction.SOURCE_MUTATION)) {
            conflicts.add("CONFLICT_MUTATION_ALLOWED_AND_FORBIDDEN");
        }
        if ((d.webSearchConstraint() == TriConstraint.REQUIRED
                || d.ragConstraint() == TriConstraint.REQUIRED
                || d.graphRagConstraint() == TriConstraint.REQUIRED) && !d.toolRequired()) {
            conflicts.add("CONFLICT_MANDATORY_RETRIEVAL_WITHOUT_TOOL_REQUIRED");
        }
        if (d.intent() == Intent.CURRENT_FACT_OR_NEWS
                && d.freshnessScope() == TimeScope.EXTERNAL_CURRENT
                && d.webSearchConstraint() == TriConstraint.FORBIDDEN
                && !d.uncertaintyDisclosureRequired()) {
            conflicts.add("CONFLICT_CURRENT_FACT_NO_SEARCH_WITHOUT_UNCERTAINTY_DISCLOSURE");
        }
        return new SemanticValidationResult(conflicts.isEmpty(), List.copyOf(conflicts));
    }
}
