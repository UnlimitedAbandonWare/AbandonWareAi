package com.example.lms.dto;

import com.example.lms.trace.SafeRedactor;
import com.example.lms.service.rag.graph.reasoning.ChatRelationReasoning;
import com.fasterxml.jackson.annotation.JsonInclude;
import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;

import java.util.ArrayList;
import java.util.Base64;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.TreeMap;

/** Bounded, answer-scoped operational facts. Never project arbitrary trace metadata. */
@JsonInclude(JsonInclude.Include.NON_EMPTY)
public record AnswerExecutionTrace(Map<String, Object> facts, List<Map<String, Object>> stages,
        List<Map<String, Object>> searches, List<Map<String, Object>> tools, List<Map<String, Object>> modelAttempts,
        List<Map<String, Object>> executionEvents) {
    public AnswerExecutionTrace(Map<String, Object> facts, List<Map<String, Object>> stages,
            List<Map<String, Object>> searches, List<Map<String, Object>> tools, List<Map<String, Object>> modelAttempts) {
        this(facts, stages, searches, tools, modelAttempts, List.of());
    }
    public AnswerExecutionTrace {
        executionEvents = executionEvents == null ? List.of() : List.copyOf(executionEvents);
    }
    public static final String KEY = "chat.answer.executionTrace";
    private static final String SEARCH_ROWS_OMITTED = "search.receipts.omittedCount";
    private static final String SEARCH_ROWS_COMPACTED = "search.receipts.compacted";
    private static final String PROMOTION_REASON = "rag.evidence.promotion.disabledReason";
    private static final String INITIAL_PROMOTION_REASON = "chat.citableAlias.initialPromotionReason";
    private static final String CITE_RECOVERY_SKIP = "chat.citableAlias.lastSkipReason";
    private static final String CITE_RECOVERY_OUTCOME = "chat.citableAlias.lastOutcome";
    private static final Set<String> PROMOTION_REASONS = Set.of("promoted", "no_citable_locator",
            "evidence_gate_blocked", "citation_gate_blocked", "gate_exception", "service_unavailable",
            "caller_failure", "unknown");
    private static final Set<String> CITE_RECOVERY_SKIPS = Set.of("no_citable_gap", "cancellation", "web_unavailable",
            "opt_out", "scope_bound", "containment_block", "risk_gate", "constraints", "provider_terminal",
            "unknown_alias_provenance", "deadline_reserve", "budget_exhausted");
    private static final Set<String> CITE_RECOVERY_OUTCOMES = Set.of("provider_terminal", "empty",
            "still_insufficient", "committed", "cancellation", "failed");
    private static final Set<String> OUTPUT_DEPTHS = Set.of("brief", "standard", "deep", "ultra");
    private static final Set<String> SEARCH_GATE_DETAILS = Set.of("hint_disabled", "nightmare_mode",
            "aux_llm_down", "cheap_search_mode", "interrupted", "budget_expired");
    private static final String ATTRIBUTED_REPAIR_STOP = "factVerifier.attributedRepair.stopReason";
    private static final String STANDALONE_LEAD_STATUS = "claimVerifier.standaloneLeadStatus";
    private static final String DEFINITION_IDENTITY_STATUS = "claimVerifier.definition.identityStatus";
    private static final String JUDGMENT_INVALID_SHAPE = "claimVerifier.judgment.invalidShape";
    private static final Set<String> DEFINITION_IDENTITY_STATUSES = Set.of("not_evaluated", "resolved", "unresolved",
            "judgment_unknown");
    private static final Set<String> STANDALONE_LEAD_STATUSES = Set.of("not_evaluated", "no_eligible_paragraph",
            "judgment_unavailable", "complete_answer_supported", "claim_rejected", "independence_rejected",
            "approved", "post_check_rejected");
    private static final Set<String> JUDGMENT_INVALID_SHAPES = Set.of("verdict_array_required", "verdict_count_mismatch",
            "verdict_boolean_required", "standalone_boolean_required");
    private static final Set<String> ATTRIBUTED_REPAIR_STOPS = Set.of("source_recheck_accepted",
            "source_recheck_citation_invalid", "source_recheck_claim_rejected", "source_recheck_judge_unknown",
            "source_recheck_correction_invalid", "source_recheck_correction_insufficient",
            "source_recheck_correction_empty", "source_recheck_correction_unavailable",
            "source_recheck_budget_insufficient", "source_recheck_unconfirmed",
            "source_recheck_conditional_technical_fallback");
    private static final Set<String> FRESHNESS_STATES = Set.of("NOT_APPLICABLE", "BASELINE_GROUNDED",
            "FRESH_VERIFIED", "CACHED_REUSED", "CONFLICT_DETECTED", "UNVERIFIED_RECENCY");
    private static final List<String> PHASE_METRICS = List.of(
            "web.reconcile.sameUrlGroups", "web.reconcile.exactDedupedCount", "web.reconcile.paraphraseDedupedCount",
            "web.reconcile.updatedSlotCount", "web.reconcile.complementaryCount", "web.reconcile.conflictCount",
            "web.reconcile.olderRejectedCount", "web.reconcile.corroboratedCount", "web.reconcile.elapsedMs",
            "rag.pipeline.preparation.history_load.latencyMs", "rag.pipeline.preparation.intent_decision.latencyMs",
            "rag.pipeline.preparation.query_rewrite.latencyMs", "rag.pipeline.preparation.planning.latencyMs",
            "rag.pipeline.preparation.web_search.latencyMs", "rag.pipeline.preparation.vector_graph.latencyMs",
            "rag.pipeline.preparation.rerank.latencyMs", "rag.pipeline.preparation.memory_context_compress.latencyMs",
            "rag.pipeline.preparation.evidence_assembly.latencyMs", "rag.pipeline.preparation.prompt_build.latencyMs",
            "rag.stream.firstModelTokenMs", "rag.stream.firstSseTokenSentMs", "rag.stream.chunkCount",
            "prompt.citableEvidenceRenderedCount",
            "factVerifier.meta.elapsedMs", "factVerifier.classifier.elapsedMs", "factVerifier.correction.elapsedMs",
            "factVerifier.sourceFetch.elapsedMs", "claimVerifier.judgmentElapsedMs", "claimVerifier.boundSpanCount",
            "claimVerifier.supportedSpanCount", "claimVerifier.rejectedSpanCount",
            "factVerifier.ordinaryOrigin.attempts", "factVerifier.ordinaryOrigin.wireObserved",
            "factVerifier.ordinaryOrigin.successes", "factVerifier.ordinaryOrigin.applied",
            "rag.evidence.webLineage.retrieval.count", "rag.evidence.webLineage.retrieval.rejectedLocatorCount",
            "rag.evidence.webLineage.rerank.count", "rag.evidence.webLineage.rerank.rejectedLocatorCount",
            "rag.evidence.webLineage.promotionInput.count", "rag.evidence.webLineage.promotionInput.rejectedLocatorCount",
            "embed.apiLane.fallbackEntryMs", "rerank.api.elapsedMs", "rerank.local.elapsedMs",
            "plan.minCitations", "promptPose.application.minCitations");
    private static final int MAX_BYTES = 8_192;
    private static final ObjectMapper MAPPER = new ObjectMapper();
    private static final Set<String> SUBSYSTEM_STATES = Set.of("VERIFIED_OK", "SKIPPED_BY_POLICY",
            "EXECUTED_NO_EVIDENCE", "EXECUTION_FAILED", "AUTH_OR_QUOTA_LIMITED",
            "RECOVERED_BY_FALLBACK", "PARTIAL_WITH_RESIDUAL_FAILURE", "BUDGET_EXHAUSTED", "PROVIDER_BUSY");
    private static final Set<String> CONTRIBUTING_LANES = Set.of(
            "CODEX_WEB", "LEGACY_WEB", "OPENAI_WEB", "VECTOR_RAG", "GRAPH_RAG", "LOCAL_DOCS", "DIRECT_MODEL");
    private static final Map<String, Set<String>> DYNAMIC_RAG_LABELS = Map.ofEntries(
            Map.entry("rag.dynamic.route", Set.of("DIRECT_ANSWER", "LITE_RAG", "WEB_SEARCH_RAG",
                    "GRAPH_RAG", "HYBRID_AGENTIC_RAG")),
            Map.entry("rag.dynamic.routeReason", Set.of("self_contained_task", "explicit_cross_verification",
                    "relation_requires_cross_check", "multi_hop_relation", "time_sensitive_comparison",
                    "current_or_verified_fact", "prior_entity_attribute", "explicit_web_lookup",
                    "session_context", "external_comparison", "bounded_factual_lookup", "no_external_evidence_needed",
                    "prior_web_evidence_reused")),
            Map.entry("rag.dynamic.escalationReason", Set.of("none", "lite_evidence_insufficient", "web_evidence_insufficient")),
            Map.entry("rag.dynamic.comparisonGapSearch", Set.of("search_policy", "query_constraints", "budget_or_policy",
                    "no_complement", "recovered", "search_unavailable", "authority_recovered", "authority_not_found",
                    "authority_unavailable")),
            Map.entry("rag.dynamic.comparisonAuthorityProvider", Set.of("brave", "naver")),
            Map.entry("rag.dynamic.comparisonAuthorityProviderOutcome", Set.of("NONE", "TRUE_ZERO", "FILTER_ZERO",
                    "PARSE_ERROR", "PROVIDER_ERROR", "AUTH_OR_CONFIG", "RATE_LIMIT", "TIMEOUT_OR_BUDGET",
                    "CLIENT_CANCELLED", "BREAKER_OR_COOLDOWN", "EXECUTOR_SATURATED", "UNKNOWN", "CACHE_HIT")),
            Map.entry("factVerifier.comparisonRecovery", Set.of("partial_policy_not_selected", "no_exact_passages",
                    "both_operands_admitted", "no_operand_admitted", "one_operand_admitted", "draft_not_bound",
                    "cited_subset_verified", "cited_subset_unconfirmed")),
            Map.entry("rag.dynamic.kgReason", Set.of("disabled_by_request", "excluded_by_plan", "retriever_unavailable",
                    "pending", "legacy_default", "enabled_by_request", "early_stop",
                    "seeded_graph_authorized", "fixed_chain_enabled")),
            Map.entry("rag.dynamic.reuseOutcome", Set.of("reused", "staleness_requires_fresh_evidence",
                    "no_eligible_prior_evidence", "not_requested")),
            Map.entry("chat.subsystem.overallState", SUBSYSTEM_STATES),
            Map.entry("chat.subsystem.legacyWebState", SUBSYSTEM_STATES),
            Map.entry("chat.subsystem.codexWebState", SUBSYSTEM_STATES),
            Map.entry("chat.subsystem.vectorRagState", SUBSYSTEM_STATES),
            Map.entry("chat.subsystem.graphRagState", SUBSYSTEM_STATES),
            Map.entry("chat.subsystem.agentOrchState", SUBSYSTEM_STATES),
            Map.entry("chat.agentOrch.executedAgents", Set.of("", "nova-core")),
            Map.entry("chat.agentOrch.stage", Set.of("skipped", "defense_verify")),
            Map.entry("chat.agentOrch.verifyVerdict", Set.of("PASS", "PARTIAL", "FAILED", "SKIPPED")),
            Map.entry("chat.agentOrch.roleSwapReason", Set.of("agent_ineligible", "prompt_agent_reentry",
                    "limited_evidence", "verification_failed", "http_401", "http_403", "http_429")),
            Map.entry("web.codex.control", Set.of("auto", "live", "indexed", "off", "only")),
            Map.entry("web.codex.mode", Set.of("live", "cached", "indexed", "disabled", "off")),
            Map.entry("web.origin.fetchOutcome", Set.of("FETCHED", "NOT_FOUND", "AUTH_OR_ACCESS", "RATE_LIMIT",
                    "TIMEOUT", "NETWORK_ERROR", "POLICY_BLOCKED", "RESPONSE_TOO_LARGE", "UNSUPPORTED_CONTENT",
                    "EMPTY_DOCUMENT", "HTTP_ERROR", "BUDGET_EXHAUSTED")),
            Map.entry("chat.evidence.deliveryState", Set.of("NOT_REQUESTED", "NOT_OBSERVED", "NO_RAW_RESULTS",
                    "FILTERED_BEFORE_PROMPT", "PROMPT_CONTEXT_WITHOUT_PROMOTION",
                    "PROMOTED_WITHHELD_AT_RELEASE", "DELIVERED_TO_ANSWER")),
            Map.entry("chat.subsystem.codexReason", Set.of("VERIFIED_OK", "CLIENT_CANCELLED",
                    "BUDGET_EXHAUSTED", "PROVIDER_BUSY", "PROVIDER_ERROR", "AUTH_OR_QUOTA", "POLICY_SKIPPED",
                    "NO_RELEVANT_EVIDENCE")),
            Map.entry("chat.subsystem.legacyReason", Set.of("VERIFIED_OK", "CLIENT_CANCELLED",
                    "TIMEOUT_OR_BUDGET", "BUDGET_EXHAUSTED", "PROVIDER_ERROR", "AUTH_OR_QUOTA", "POLICY_SKIPPED")),
            Map.entry("chat.search.transformReason", Set.of("unchanged", "query_rewrite", "entity_identity_lookup")),
            Map.entry("chat.search.volatilityClass", Set.of("STABLE_KNOWLEDGE", "PERIODIC_UPDATE", "VOLATILE_FACT")),
            Map.entry("chat.search.freshnessState", FRESHNESS_STATES),
            Map.entry("chat.search.freshnessStateBefore", FRESHNESS_STATES),
            Map.entry("rag.lineage.verdict", Set.of("VERIFIED_LINEAGE", "CONTEXT_ONLY", "WITHHELD_BY_POLICY",
                    "WITHHELD_UNATTRIBUTED_SUBSET", "PROMPT_EVIDENCE_GAP", "PROMOTION_EVIDENCE_GAP",
                    "FINAL_EVIDENCE_GAP", "GRAPH_EVIDENCE_DROPPED", "LINEAGE_MISMATCH", "NOT_APPLICABLE")),
            Map.entry("rag.lineage.status", Set.of("VERIFIED_END_TO_END", "LINEAGE_INCOMPLETE",
                    "WITHDRAWN_BY_POLICY", "WITHHELD_UNATTRIBUTED_SUBSET", "NO_EXTERNAL_RETRIEVAL")),
            Map.entry("rag.lineage.dropReason", Set.of("none", "retrieved_dropped_before_prompt",
                    "prompt_evidence_not_promoted", "graph_evidence_dropped_before_answer",
                    "retrieved_missing_from_final_answer", "final_evidence_unlinked_to_prompt",
                    "combined_subset_unattributed_withheld")),
            Map.entry("rag.lineage.firstBrokenStage", Set.of("NONE", "UNOBSERVED", "RETRIEVAL", "PRE_PROMPT_FILTER",
                    "PROMOTION", "PROMPT_RENDER", "VERIFICATION_RELEASE", "PUBLIC_FREEZE")),
            Map.entry("rag.lineage.recoveryAction", Set.of("none", "retained_exact_subset_citations",
                    "retained_verified_subset_citations", "withheld_combined_unattributed")),
            Map.entry("relationReasoning.expandSkipReason", Set.of("none", "privacy_or_rate_limited",
                    "insufficient_input", "insufficient_budget", "brave_unavailable", "missing_search_budget",
                    "no_public_evidence_gap", "no_query_or_pair_budget")),
            Map.entry("guard.citation.qualitative.status", Set.of("NOT_APPLICABLE", "EMPTY_OR_UNGROUNDED",
                    "SUPPORTED", "PARTIAL_SUPPORT", "LOW_PRECISION")),
            Map.entry("chat.run.terminalCategory", Set.of("NONE", "CANCELLATION", "TRANSPORT",
                    "PROVIDER", "DEADLINE", "RESULT")),
            Map.entry("chat.run.terminalCause", Set.of("USER_CANCELLED", "DETACHED_GUARD_EXPIRED",
                    "TRANSPORT_DISCONNECTED", "PROVIDER_AUTH_401", "PROVIDER_FORBIDDEN_403",
                    "PROVIDER_RATE_LIMIT_429", "LOCAL_WAIT_EXPIRED", "LATE_AFTER_DEADLINE",
                    "PERSISTENCE_FAILED", "VALIDATION_OR_EVIDENCE_HELD", "TASK_ERROR")),
            Map.entry("timeBudget.policy.decision", Set.of("CONTINUE", "DEEPEN", "REDUCE", "PIVOT",
                    "COMPACT", "HANDOFF", "RETURN_PARTIAL", "STOP")),
            Map.entry("timeBudget.policy.causeClass", Set.of("NONE", "PARENT_BUDGET_EXHAUSTED",
                    "STAGE_TIMEOUT", "PROVIDER_RATE_LIMIT_429", "AUTH_OR_FORBIDDEN", "LOCAL_WAIT_EXPIRED",
                    "DIMINISHING_MARGINAL_UTILITY", "CONTEXT_POLLUTION", "USER_CANCELLED", "LATE_AFTER_DEADLINE")),
            Map.entry("timeBudget.policy.pivotReason", Set.of("user_cancelled", "late_response_quarantined",
                    "auth_or_forbidden_stop", "local_wait_expired_remote_unconfirmed", "parent_budget_exhausted",
                    "provider_429_pivot_alternate", "provider_429_no_replay", "context_pollution_compact",
                    "sufficient_verified_evidence", "stage_timeout_pivot_alternate", "stage_timeout_bounded_reduce",
                    "low_marginal_gain_pivot", "low_marginal_gain_return_partial", "unverified_reward_trap_stop",
                    "low_marginal_gain_reduce", "superior_marginal_alternative", "prerequisite_or_conflict_deepen",
                    "marginal_plateau_answer_now", "tight_remaining_budget_reduce", "positive_marginal_progress",
                    "direct_verified_answer", "fallback_route_recovered")),
            Map.entry("timeBudget.policy.userNoticeCode", Set.of("EVIDENCE_READY", "CHECKING_MORE_EVIDENCE",
                    "PIVOTED_EFFICIENT_ROUTE", "LOW_MARGINAL_GAIN_ANSWER", "BUDGET_REACHED_PARTIAL")),
            Map.entry("selfask.exploration.status", Set.of("EXECUTED", "SKIPPED_CASUAL",
                    "SKIPPED_CASUAL_OR_SELF_CONTAINED", "SKIPPED_SUFFICIENT_EVIDENCE",
                    "SKIPPED_BUDGET_OR_POLICY", "FALLBACK_DETERMINISTIC",
                    "SKIPPED_JEV_NONE", "SKIPPED_BUDGET", "FALLBACK_BASELINE")),
            Map.entry("selfask.exploration.axes", Set.of("NONE", "POSITIVE", "POSITIVE_ONLY",
                    "POSITIVE_NEGATIVE", "POSITIVE_COUNTEREXAMPLE", "COUNTER_FOCUS", "FULL_TRIAD")),
            Map.entry("selfask.jev.decisionReason", Set.of("jev_applied", "jev_off",
                    "jev_deferred_fallback", "skipped_casual_or_self_contained",
                    "accepted", "low_confidence", "off", "casual_or_self_contained",
                    "budget_blocked", "permission_denied", "rate_limited", "fallback_baseline")),
            Map.entry("finalAnswer.outputPath", Set.of(
                    "GROUNDED_FULL",
                    "PARTIAL_GROUNDED_DISTINGUISHED",
                    "CONDITIONAL_LOW_CONFIDENCE",
                    "REFERENCE_GENERAL_REASONING",
                    "DEGRADED_PROVIDER_FALLBACK",
                    "RESTRICTED_OR_ACTIONABLE_LIMIT")));
    private static final String VECTOR_STORE_OPERATIONS = "vector.store.operations.v1";
    private static final List<String> FACTS = List.of(
            VECTOR_STORE_OPERATIONS,
            "requestedModel", "selectedModel", "observedModel", "observedProvider", "routeId", "observedReason",
            "modelFailureCategory", "factVerifier.releaseMode", "factVerifier.auxiliaryVerifierStatus", "factVerifier.verifiedScope",
            "web.origin.fetchOutcome", "web.origin.fetchAttempts",
            "retrieval.order.executions",
            "retrieval.fusion.completed.v1",
            "rag.dynamic.route", "rag.dynamic.routeReason", "rag.dynamic.escalated", "rag.dynamic.escalationReason",
            "rag.dynamic.kgActivated", "rag.dynamic.kgReason", "rag.dynamic.earlyStopped", "rag.dynamic.dedupedCount",
            "rag.dynamic.reuseOutcome", "rag.dynamic.searchCalls", "rag.dynamic.duplicateSearchSuppressed",
            "rag.dynamic.agentCalls", "chat.agentOrch.executedAgents", "chat.agentOrch.stage",
            "chat.agentOrch.verifyVerdict", "chat.agentOrch.synergyApplied", "chat.agentOrch.roleSwapReason",
            "chat.agentOrch.cooldownNonRetryable",
            "rag.dynamic.comparisonGapSearch", "rag.dynamic.comparisonAuthorityGap",
            "rag.dynamic.comparisonAuthorityProvider", "rag.dynamic.comparisonAuthorityProviderMethodObserved",
            "rag.dynamic.comparisonAuthorityProviderOutcome",
            "rag.dynamic.comparisonEvidenceRecovered", "chatgpt.oauth.generation.effortRequested",
            "chatgpt.oauth.generation.effortSent", "chatgpt.oauth.generation.effortEchoed",
            "chat.search.volatilityClass", "chat.search.freshnessState", "chat.search.freshnessStateBefore",
            "rag.stream.liveStreamed",
            "web.reconcile.sameUrlGroups", "web.reconcile.exactDedupedCount", "web.reconcile.paraphraseDedupedCount",
            "web.reconcile.updatedSlotCount", "web.reconcile.complementaryCount", "web.reconcile.conflictCount",
            "web.reconcile.olderRejectedCount", "web.reconcile.corroboratedCount", "web.reconcile.elapsedMs",
            "chat.subsystem.overallState", "chat.subsystem.legacyWebState", "chat.subsystem.codexWebState",
            "chat.subsystem.vectorRagState", "chat.subsystem.graphRagState", "chat.subsystem.agentOrchState",
            "chat.subsystem.novaAnalyzeTimedOut", "chat.subsystem.codexReason", "chat.subsystem.legacyReason",
            "chat.evidence.deliveryState", "web.codex.control", "web.codex.enabled", "web.codex.mode",
            "web.codex.invoked", "web.codex.searchCallObserved", "web.codex.sourcesCount",
            "web.codex.afterFilterCount", "web.codex.contributedCount", "web.codex.latencyMs",
            "web.codex.rescuedLegacyFailure", "chat.search.originalQueryHash", "chat.search.originalQueryLen",
            "chat.search.transformedQueryHash", "chat.search.transformedQueryLen", "chat.search.transformReason",
            "rag.attribution.contributingLanes",
            "llm.route", "fallbackCount", "fallbackReason", "answer.mode", "orch.mode",
            "executionMode.effective", "executionMode.reason", "selfask.safetyGate.detail",
            "selfask.exploration.status", "selfask.exploration.axes", "selfask.jev.decisionReason",
            "prompt.targetOutputTokens", "prompt.outputDepth", "ragUsed", "prompt.memoryPresent",
            "chat.request.useRag", "chat.request.useWebSearch",
            "prompt.memory.compressor.activated", "prompt.memory.compressor.inputLen",
            "prompt.memory.compressor.outputLen", "llm.call.memoryIncluded",
            "rag.compress.applied", "rag.compress.beforeDocs", "rag.compress.afterDocs",
            "prompt.historyRendered", "extremez.execute.activated", "extremez.execute.skipped",
            "extremez.execute.reason", "guard.action", "guard.final.action", "guard.degradedToEvidence",
            "finalAnswer.releaseAllowed", "finalAnswer.releaseStatus", "finalAnswer.releaseReason",
            "finalAnswer.originalReleaseReason", "finalAnswer.originalVerificationReleaseBlocked",
            "finalAnswer.memorySaveAllowed", "finalAnswer.memoryDenyReason", "claimVerifier.sourceCoverage",
            "finalAnswer.releaseDetail", "finalAnswer.presentationHeld", "finalAnswer.presentationReason",
            "finalAnswer.verificationStatus", "finalAnswer.evidenceReleaseState",
            "finalAnswer.outputPath", "finalAnswer.practicalReleaseBound",
            "finalAnswer.publicEvidenceCount", "factVerifier.terminalStage", "factVerifier.terminalReason",
            "factVerifier.meta.status", "factVerifier.ordinaryExact.draftBound", "factVerifier.comparisonRecovery",
            "factVerifier.comparisonTrust",
            "factVerifier.entityCheck.first", "factVerifier.entityCheck.last", "factVerifier.entityCoverage",
            ATTRIBUTED_REPAIR_STOP, STANDALONE_LEAD_STATUS, DEFINITION_IDENTITY_STATUS, JUDGMENT_INVALID_SHAPE,
            "chat.llm.authOnly", "chat.llm.oauthTransports", "chat.llm.oauthResponses", "chat.llm.rejectedTransports",
            "chat.llm.oauth.draft", "chat.llm.oauth.verification", "chat.llm.oauth.query", "chat.llm.oauth.context",
            "chat.llm.oauth.repair", "chat.llm.oauth.expansion", "chat.llm.oauth.other",
            "embed.apiLane.attempts", "embed.apiLane.fallbackUsed", "embed.apiLane.fallbackCategory",
            "embed.apiLane.fallbackReason", "embed.apiLane.servingProvider",
            "rerank.api.attempted", "rerank.api.model", "rerank.chain.backend", "rerank.api.disabledReason",
            "rerank.api.httpStatus", "rerank.cutoff.dropped", "rag.evidence.appendix.dedupedCount",
            "answer.expansion.skipped", "web.publisherCharacter.outcome",
            "claimVerifier.judge.disabledReason", "topicCarry.resolvedSubjectHash", "topicCarry.resolvedSubjectLen",
            "factVerifier.corrective.attempts", "factVerifier.corrective.firstStage",
            "factVerifier.corrective.firstReason", "factVerifier.corrective.stopReason",
            "webSearch.namedOfficialChapterFetch",
            "webSearch.namedOfficialPassageSupplement",
            "prompt.citableEvidenceCount", "prompt.webCount", "prompt.ragCount", "prompt.localDocsCount",
            "prompt.searchEvidenceRenderedCount", "prompt.answer.searchEvidenceRenderedCount",
            "prompt.verifier.attributedSourceCount",
            "attachment.media.frameCount",
            "rag.evidence.promotion.candidateCount", "rag.evidence.promotion.citableLocatorCount",
            "rag.evidence.promotion.distinctCitableLocatorCount", "rag.evidence.promotion.filteredCandidateCount",
            "rag.evidence.promotion.filteredDistinctLocatorCount", "rag.evidence.promotion.promotedCount",
            "rag.evidence.promotion.contextCitationMin", "rag.evidence.promotion.citationMin",
            "rag.evidence.promotion.evidenceGatePassed", "rag.evidence.promotion.citationGateMinPassed",
            "rag.evidence.promotion.citationGateSoftPassed",
            PROMOTION_REASON,
            INITIAL_PROMOTION_REASON, CITE_RECOVERY_SKIP, CITE_RECOVERY_OUTCOME,
            "chat.citableAlias.attempted", "chat.citableAlias.repromotions",
            "chat.citableAlias.releaseFeatureOriginOutcome",
            "chat.citableAlias.releaseFeatureRepromotion.sourceType",
            "chat.citableAlias.releaseFeatureRepromotion.localizedTitleMatch",
            "chat.citableAlias.releaseFeatureRepromotion.reason",
            "chat.citableAlias.releaseFeatureRepromotion.newSourceRetained",
            "chat.citableAlias.releaseFeatureRepromotion.previousMarkersRetained",
            "web.evidenceSupplier.priorEvidenceReused", "web.evidenceSupplier.priorEvidenceCount",
            "chat.search.autoDecision.reason", "queryTransformer.reason", "chat.search.queryPlanReused",
            "chatApi.web.prefetch.stream.providerQueryHash", "chatApi.web.prefetch.stream.providerQueryLength",
            "chatApi.web.prefetch.stream.snippetCount", "chatApi.web.prefetch.sync.snippetCount",
            "chatApi.web.prefetch.identityMatch", "webSearch.prefetch.identityMatch",
            "web.evidenceSupplier.planAllowed", "web.evidenceSupplier.budgetAllowed",
            "webSearch.queryAliasDenied",
            "chat.search.autoDecision.initialWeb", "chat.search.autoDecision.source", "chat.search.autoDecision.depth",
            "chat.search.autoDecision.vectorFirst", "chat.search.autoDecision.vectorCovered",
            "chat.search.autoDecision.vectorGapSearch", "chat.search.autoDecision.webVerification",
            "chat.search.autoDecision.draftGapSearch", "chat.search.autoDecision.draftRecoveryAccepted",
            "chat.search.autoDecision.verifierGapAttempted", "chat.search.autoDecision.verifierGapBound",
            "chat.jev.main.reason", "webSearch.providerPreference",
            "executionMode.queryCount", "executionMode.httpAttempts",
            "chat.search.light.requested", "chat.search.light.reason", "chat.search.light.subjectMatches",
            "chat.search.light.candidates", "chat.search.light.results",
            "chat.search.subject.hash", "chat.search.subject.length", "chat.search.subject.source",
            "chat.subject.currentQuestionHash", "chat.subject.retrievalQueryHash",
            "rag.pipeline.preparation.latencyMs", "rag.pipeline.generation.latencyMs",
            "rag.pipeline.post_generation.latencyMs", "rag.pipeline.verification.latencyMs",
            "rag.pipeline.finalization.latencyMs",
            "web.await.events.count", "web.await.events.nonOk.count", "tool.invoke.receiptCount",
            "relationReasoning.status", "relationReasoning.nodeCount", "relationReasoning.edgeCount",
            "relationReasoning.depth", "relationReasoning.preparationMillis", "relationReasoning.hypothesis1",
            "relationReasoning.hypothesis2", "relationReasoning.hypothesis3",
            "relationReasoning.supportSearch", "relationReasoning.refuteSearch", "relationReasoning.searchMillis",
            "relationReasoning.expandSkipReason",
            "guard.citation.qualitative.status", "guard.citation.qualitative.factualClaims",
            "guard.citation.qualitative.supportedClaims", "guard.citation.qualitative.totalMarkers",
            "guard.citation.qualitative.supportedMarkers", "guard.citation.qualitative.distinctHosts",
            "factVerifier.partialConflictDisclosed",
            "relationReasoning.connection1", "relationReasoning.connection2",
            "relationReasoning.connection3", "relationReasoning.connection4",
            "search.augment.requestedModel", "search.augment.actualModel", "search.augment.provider",
            "search.augment.fallbackReason", "search.augment.transitionState", "search.augment.queryExpanded",
            "search.augment.dedupedCount", "search.augment.crossCheckedCount", "search.augment.freshnessChecked",
            "search.augment.reexplored",
            "search.rescue.requestedModel", "search.rescue.actualModel", "search.rescue.provider",
            "search.rescue.fallbackReason", "search.rescue.grokSunsetState",
            "rag.lineage.retrievedCount", "rag.lineage.graphRetrievedCount", "rag.lineage.promptEvidenceCount",
            "rag.lineage.promptCitableCount", "rag.lineage.finalPublicCount", "rag.lineage.graphDeliveredCount",
            "rag.lineage.verdict", "rag.lineage.silentDrop", "rag.lineage.graphDropped",
            "rag.lineage.status", "rag.lineage.dropReason", "rag.lineage.firstBrokenStage",
            "rag.lineage.recoveryAction", "rag.lineage.unattributedCombinedSubset",
            "chat.run.terminalCategory", "chat.run.terminalCause",
            "timeBudget.policy.decision", "timeBudget.policy.causeClass",
            "timeBudget.policy.pivotReason", "timeBudget.policy.userNoticeCode",
            "timeBudget.policy.elapsedMs", "timeBudget.policy.budgetMs",
            "timeBudget.policy.remainingMs", "timeBudget.policy.reserveMs",
            "timeBudget.policy.cumulativeWorkMs", "timeBudget.policy.routePath",
            "timeBudget.policy.duplicateRewardSuppressed",
            "execution.events.totalCount", "execution.events.omittedCount", "execution.terminalSeq",
            SEARCH_ROWS_OMITTED, SEARCH_ROWS_COMPACTED,
            "inputTokens", "outputTokens", "totalTokens", "serverElapsedMs");
    private static final List<String> RETRIEVAL_PHASE_FACTS = List.of(
            "web.codex.latencyMs", "chat.search.originalQueryLen", "chat.search.transformedQueryLen",
            "chatApi.web.prefetch.stream.snippetCount", "chatApi.web.prefetch.sync.snippetCount",
            "chatApi.web.prefetch.identityMatch", "webSearch.prefetch.identityMatch",
            "web.evidenceSupplier.planAllowed", "web.evidenceSupplier.budgetAllowed",
            "webSearch.queryAliasDenied",
            "chat.search.queryPlanReused",
            "chat.search.light.requested", "chat.search.light.reason", "chat.search.light.subjectMatches",
            "chat.search.light.candidates", "chat.search.light.results",
            "chat.search.subject.hash", "chat.search.subject.length",
            "rag.pipeline.preparation.latencyMs", "rag.pipeline.generation.latencyMs",
            "rag.pipeline.post_generation.latencyMs", "rag.pipeline.verification.latencyMs",
            "rag.pipeline.finalization.latencyMs");
    private static final Set<String> TYPED_BOOLEAN_FACTS = Set.of(
            "chat.request.useRag", "chat.request.useWebSearch",
            "chat.citableAlias.attempted",
            "rag.dynamic.escalated", "rag.dynamic.kgActivated", "rag.dynamic.earlyStopped",
            "rag.dynamic.duplicateSearchSuppressed", "rag.stream.liveStreamed",
            "chat.agentOrch.synergyApplied", "chat.agentOrch.cooldownNonRetryable",
            "rag.dynamic.comparisonAuthorityGap", "rag.dynamic.comparisonAuthorityProviderMethodObserved",
            "web.codex.enabled", "web.codex.invoked", "web.codex.searchCallObserved",
            "web.codex.rescuedLegacyFailure", "chat.subsystem.novaAnalyzeTimedOut",
            "finalAnswer.originalVerificationReleaseBlocked", "finalAnswer.memorySaveAllowed",
            "factVerifier.ordinaryExact.draftBound",
            "chat.search.autoDecision.initialWeb", "chat.search.autoDecision.vectorFirst",
            "chat.search.autoDecision.vectorCovered", "chat.search.autoDecision.vectorGapSearch",
            "chat.search.autoDecision.webVerification",
            "chat.search.autoDecision.draftGapSearch", "chat.search.autoDecision.draftRecoveryAccepted",
            "chat.search.autoDecision.verifierGapAttempted", "chat.search.autoDecision.verifierGapBound",
            "prompt.memory.compressor.activated", "llm.call.memoryIncluded", "rag.compress.applied",
            "chat.llm.authOnly", "embed.apiLane.fallbackUsed", "rerank.api.attempted",
            "rag.evidence.promotion.evidenceGatePassed", "rag.evidence.promotion.citationGateMinPassed",
            "rag.evidence.promotion.citationGateSoftPassed",
            "chatApi.web.prefetch.identityMatch", "webSearch.prefetch.identityMatch",
            "web.evidenceSupplier.planAllowed", "web.evidenceSupplier.budgetAllowed",
            "webSearch.queryAliasDenied", "chat.search.light.requested", "chat.search.queryPlanReused",
            "search.augment.queryExpanded", "search.augment.freshnessChecked", "search.augment.reexplored",
            "rag.lineage.silentDrop", "rag.lineage.graphDropped", "rag.lineage.unattributedCombinedSubset",
            "factVerifier.partialConflictDisclosed",
            "timeBudget.policy.duplicateRewardSuppressed");
    private static final Set<String> TYPED_LONG_FACTS = Set.of(
            "prompt.searchEvidenceRenderedCount", "prompt.answer.searchEvidenceRenderedCount",
            "prompt.verifier.attributedSourceCount",
            "web.origin.fetchAttempts",
            "chat.citableAlias.repromotions",
            "attachment.media.frameCount",
            "embed.apiLane.attempts", "rerank.cutoff.dropped", "rag.evidence.appendix.dedupedCount",
            "search.augment.dedupedCount", "search.augment.crossCheckedCount",
            "web.reconcile.sameUrlGroups", "web.reconcile.exactDedupedCount", "web.reconcile.paraphraseDedupedCount",
            "web.reconcile.updatedSlotCount", "web.reconcile.complementaryCount", "web.reconcile.conflictCount",
            "web.reconcile.olderRejectedCount", "web.reconcile.corroboratedCount", "web.reconcile.elapsedMs",
            "rag.dynamic.dedupedCount", "rag.dynamic.searchCalls",
            "web.codex.sourcesCount", "web.codex.afterFilterCount", "web.codex.contributedCount", "web.codex.latencyMs",
            "chat.search.originalQueryLen", "chat.search.transformedQueryLen",
            "executionMode.queryCount", "executionMode.httpAttempts",
            "chat.search.light.subjectMatches", "chat.search.light.candidates", "chat.search.light.results",
            "chat.search.subject.length",
            "finalAnswer.publicEvidenceCount", "topicCarry.resolvedSubjectLen",
            "rag.evidence.promotion.candidateCount", "rag.evidence.promotion.citableLocatorCount",
            "rag.evidence.promotion.distinctCitableLocatorCount", "rag.evidence.promotion.filteredCandidateCount",
            "rag.evidence.promotion.filteredDistinctLocatorCount", "rag.evidence.promotion.promotedCount",
            "rag.evidence.promotion.contextCitationMin", "rag.evidence.promotion.citationMin",
            "chat.llm.oauthTransports", "chat.llm.oauthResponses", "chat.llm.rejectedTransports",
            "chat.llm.oauth.draft", "chat.llm.oauth.verification", "chat.llm.oauth.query", "chat.llm.oauth.context",
            "chat.llm.oauth.repair", "chat.llm.oauth.expansion", "chat.llm.oauth.other",
            "prompt.memory.compressor.inputLen", "prompt.memory.compressor.outputLen",
            "rag.compress.beforeDocs", "rag.compress.afterDocs",
            "chatApi.web.prefetch.stream.snippetCount", "chatApi.web.prefetch.sync.snippetCount",
            "rag.pipeline.preparation.latencyMs", "rag.pipeline.generation.latencyMs",
            "rag.pipeline.post_generation.latencyMs", "rag.pipeline.verification.latencyMs",
            "rag.pipeline.finalization.latencyMs", "prompt.targetOutputTokens",
            "rag.stream.firstModelTokenMs", "rag.stream.firstSseTokenSentMs", "rag.stream.chunkCount",
            "rag.pipeline.preparation.intent_decision.latencyMs", "rag.pipeline.preparation.web_search.latencyMs",
            "rag.pipeline.preparation.vector_graph.latencyMs", "rag.pipeline.preparation.rerank.latencyMs",
            "rag.lineage.retrievedCount", "rag.lineage.graphRetrievedCount", "rag.lineage.promptEvidenceCount",
            "rag.lineage.promptCitableCount", "rag.lineage.finalPublicCount", "rag.lineage.graphDeliveredCount",
            "execution.events.totalCount", "execution.events.omittedCount", "execution.terminalSeq",
            "guard.citation.qualitative.factualClaims", "guard.citation.qualitative.supportedClaims",
            "guard.citation.qualitative.totalMarkers", "guard.citation.qualitative.supportedMarkers",
            "guard.citation.qualitative.distinctHosts",
            "timeBudget.policy.elapsedMs", "timeBudget.policy.budgetMs",
            "timeBudget.policy.remainingMs", "timeBudget.policy.reserveMs",
            "timeBudget.policy.cumulativeWorkMs");
    private static final Set<String> TYPED_LABEL_FACTS = Set.of(
            "embed.apiLane.fallbackCategory", "embed.apiLane.fallbackReason", "embed.apiLane.servingProvider",
            "rerank.api.model", "rerank.chain.backend", "rerank.api.disabledReason");
    private static final Set<String> MODELS = Set.of("requestedModel", "selectedModel", "observedModel", "rerank.api.model");
    private static final List<String> STAGE_FIELDS = List.of("seq", "stage", "step", "component", "status",
            "durationMs", "returnedCount", "queryHash", "queryLen", "failureAction", "reason");
    private static final List<String> SEARCH_FIELDS = List.of("engine", "provider", "stage", "step", "cause", "outcome",
            "failureClass", "receiptKind", "receiptBinding", "countScope", "clientAttemptBoundary",
            "requestId", "retrievalExecutionId", "searchExecutionId", "providerAttemptId",
            "providerRequestIdHash", "providerResponseIdHash",
            "waitedMs", "timeoutMs", "resultCount", "httpStatus", "queryHash", "queryLen",
            "requestCount", "requestCountScope", "latencyMs", "elapsedMs", "failureReason", "fallbackReason", "cacheHit",
            "clientAttemptObserved", "providerReceiptObserved", "returnedCount", "rawSize", "parsedCount", "afterFilterCount",
            "citationInvalidOffsetCount", "citationInvalidUrlCount", "citationMissingExcerptCount",
            "model", "nativeModel", "nativeMode", "nativeSearchCompleted", "nativeSearchCalls", "nativeSearchRequests",
            "nativeInputTokens", "nativeOutputTokens", "nativeCachedInputTokens",
            "contributionCount", "delegationReason", "researchTaskHash",
            "cooldownTrigger", "cooldownScope", "hydrationOutcome");
    private static final Set<String> PROVIDER_RECEIPT_KINDS = Set.of(
            "provider_wire", "provider_cache", "native_web_search", "responses_web_search");
    private static final List<String> COMPACT_PROVIDER_FIELDS = List.of(
            "provider", "engine", "receiptKind", "receiptBinding", "requestId", "retrievalExecutionId",
            "searchExecutionId", "providerAttemptId", "providerRequestIdHash", "providerResponseIdHash",
            "httpStatus", "outcome", "failureClass", "failureReason", "clientAttemptBoundary",
            "clientAttemptObserved", "providerReceiptObserved", "nativeSearchCompleted", "cacheHit",
            "countScope", "requestCountScope", "requestCount", "resultCount", "returnedCount", "rawSize",
            "parsedCount", "afterFilterCount", "contributionCount", "nativeSearchCalls", "nativeSearchRequests",
            "latencyMs", "elapsedMs", "queryHash", "queryLen");
    private static final int SEARCH_ROW_LIMIT = 12;
    private static final Set<String> SEARCH_COUNT_FIELDS = Set.of("waitedMs", "timeoutMs", "resultCount",
            "queryLen", "requestCount", "latencyMs", "elapsedMs", "returnedCount", "rawSize", "parsedCount",
            "citationInvalidOffsetCount", "citationInvalidUrlCount", "citationMissingExcerptCount",
            "afterFilterCount", "nativeSearchCalls", "nativeSearchRequests", "nativeInputTokens",
            "nativeOutputTokens", "nativeCachedInputTokens", "contributionCount");
    private static final Set<String> SEARCH_HASH_FIELDS = Set.of("requestId", "retrievalExecutionId",
            "searchExecutionId", "providerAttemptId", "researchTaskHash", "providerRequestIdHash", "providerResponseIdHash");
    private static final List<String> TOOL_FIELDS = List.of("tool", "status", "durationMs", "reason");
    private static final List<String> MODEL_ATTEMPT_FIELDS = List.of("sequence", "lane", "outcome", "terminal",
            "failureClass", "attemptObserved", "deliveryObserved", "observedAtElapsedMs");
    private static final int EXECUTION_EVENT_ROW_LIMIT = 16;

    public static boolean isPublicOutputPath(String key, String value) {
        return "finalAnswer.outputPath".equals(key) && value != null && DYNAMIC_RAG_LABELS.get(key).contains(value);
    }

    public static AnswerExecutionTrace capture(Map<String, Object> trace, String requestedModel,
            boolean ragUsed, long elapsedMs) {
        var observed = new LinkedHashMap<>(trace);
        observed.remove(VECTOR_STORE_OPERATIONS);
        var storeOperations = vectorStoreOperations(trace);
        if (storeOperations != null) observed.put(VECTOR_STORE_OPERATIONS, storeOperations);
        if (trace.get("llm.model.requestedExplicit") instanceof String explicit && !explicit.isBlank()) {
            observed.put("requestedModel", explicit);
        } else if (requestedModel != null) {
            observed.put("requestedModel", requestedModel);
        }
        observed.put("ragUsed", ragUsed);
        observed.put("serverElapsedMs", elapsedMs);
        var toolRows = trace.get("tool.invoke.receipts");
        if (toolRows instanceof List<?> rows && !rows.isEmpty()) {
            observed.put("tool.invoke.receiptCount", rows.size());
        }
        var rawExecEvents = trace.get("chat.execution.events.v1");
        var projectedExecEvents = executionEventRows(rawExecEvents);
        Long explicitExecTotal = nonNegativeLong(
                trace.getOrDefault("execution.events.totalCount", trace.get("chat.execution.events.totalCount")));
        if (rawExecEvents instanceof List<?> allExec && (!allExec.isEmpty() || explicitExecTotal != null)) {
            long effectiveTotal = Math.max(explicitExecTotal == null ? 0L : explicitExecTotal, (long) allExec.size());
            observed.put("execution.events.totalCount", effectiveTotal);
            observed.put("execution.events.omittedCount", Math.max(0L, effectiveTotal - projectedExecEvents.size()));
        } else if (explicitExecTotal != null && explicitExecTotal > 0L) {
            observed.put("execution.events.totalCount", explicitExecTotal);
            observed.put("execution.events.omittedCount", Math.max(0L, explicitExecTotal - projectedExecEvents.size()));
        }
        var searches = searchRows(trace);
        var boundedSearches = capSearchRows(searches, SEARCH_ROW_LIMIT);
        observed.remove(SEARCH_ROWS_OMITTED);
        observed.remove(SEARCH_ROWS_COMPACTED);
        if (boundedSearches.size() < searches.size()) {
            observed.put(SEARCH_ROWS_OMITTED, searches.size() - boundedSearches.size());
        }
        var receipt = new AnswerExecutionTrace(publicFacts(observed),
                stageRows(trace.get("orch.events.v1")),
                boundedSearches, rows(toolRows, TOOL_FIELDS, 8),
                rows(trace.get("llm.requestAttempt.summary.v1"), MODEL_ATTEMPT_FIELDS, 8),
                projectedExecEvents);
        // The same bounded receipt is sent live and can be persisted.
        while (receipt.encode() == null) {
            var withoutOptionalFacts = withoutOptionalPhaseFacts(receipt, true);
            if (withoutOptionalFacts == receipt) withoutOptionalFacts = withoutOptionalPhaseFacts(receipt, false);
            if (withoutOptionalFacts != receipt) {
                receipt = withoutOptionalFacts;
            } else if (!receipt.stages().isEmpty()) {
                receipt = new AnswerExecutionTrace(receipt.facts(),
                        receipt.stages().subList(0, receipt.stages().size() - 1), receipt.searches(), receipt.tools(),
                        receipt.modelAttempts(), receipt.executionEvents());
            } else if (receipt.executionEvents().size() > 4) {
                var trimmedEvents = evictOneExecutionEventRow(receipt.executionEvents());
                var facts = new LinkedHashMap<>(receipt.facts());
                Long total = nonNegativeLong(facts.get("execution.events.totalCount"));
                if (total != null) {
                    facts.put("execution.events.omittedCount", Math.max(0L, total - trimmedEvents.size()));
                }
                receipt = new AnswerExecutionTrace(Collections.unmodifiableMap(facts), List.of(), receipt.searches(),
                        receipt.tools(), receipt.modelAttempts(), trimmedEvents);
            } else if (!receipt.tools().isEmpty() || !receipt.modelAttempts().isEmpty()) {
                receipt = new AnswerExecutionTrace(receipt.facts(), List.of(), receipt.searches(), List.of(), List.of(),
                        receipt.executionEvents());
            } else if (!receipt.searches().isEmpty()) {
                receipt = compactSearchReceipt(receipt);
            } else if (!receipt.executionEvents().isEmpty()) {
                var facts = new LinkedHashMap<>(receipt.facts());
                Long total = nonNegativeLong(facts.get("execution.events.totalCount"));
                if (total != null) {
                    facts.put("execution.events.omittedCount", total);
                }
                receipt = new AnswerExecutionTrace(Collections.unmodifiableMap(facts), List.of(), List.of(), List.of(), List.of(), List.of());
            } else {
                // The allowlist bounds the field count, but long valid labels can still exceed the JSON byte limit.
                var facts = new LinkedHashMap<>(receipt.facts());
                var names = new ArrayList<>(facts.keySet());
                facts.remove(names.get(names.size() - 1));
                receipt = new AnswerExecutionTrace(Collections.unmodifiableMap(facts), List.of(), List.of(), List.of(), List.of(), List.of());
            }
        }
        return receipt;
    }

    private static AnswerExecutionTrace compactSearchReceipt(AnswerExecutionTrace receipt) {
        var searches = receipt.searches();
        // Only already projected, bound provider receipts are eligible for compact storage.
        var compact = searches.stream()
                .filter(AnswerExecutionTrace::isBoundProviderReceipt)
                .map(row -> fields(row, COMPACT_PROVIDER_FIELDS))
                .toList();
        if (compact.equals(searches)) compact = capSearchRows(searches, searches.size() - 1);
        var facts = new LinkedHashMap<>(receipt.facts());
        facts.put(SEARCH_ROWS_COMPACTED, true);
        long newlyOmitted = searches.size() - compact.size();
        if (newlyOmitted > 0L) {
            Long previous = nonNegativeLong(facts.get(SEARCH_ROWS_OMITTED));
            facts.put(SEARCH_ROWS_OMITTED, (previous == null ? 0L : previous) + newlyOmitted);
        }
        return new AnswerExecutionTrace(Collections.unmodifiableMap(facts), List.of(), compact,
                List.of(), List.of(), receipt.executionEvents());
    }

    private static List<Map<String, Object>> capSearchRows(List<Map<String, Object>> rows, int limit) {
        if (rows.size() <= limit) return rows;
        var firstByProvider = new LinkedHashMap<Object, Map<String, Object>>();
        for (var row : rows) {
            if (isBoundProviderReceipt(row)) {
                firstByProvider.putIfAbsent(row.getOrDefault("provider", row.get("engine")), row);
            }
        }
        var prioritized = new java.util.LinkedHashSet<>(firstByProvider.values());
        rows.stream().filter(AnswerExecutionTrace::isBoundProviderReceipt).forEach(prioritized::add);
        prioritized.addAll(rows);
        return prioritized.stream().limit(limit).toList();
    }

    private static boolean isBoundProviderReceipt(Map<String, Object> row) {
        return row.get("receiptBinding") instanceof String binding && !"unknown".equals(binding)
                && row.get("receiptKind") instanceof String kind && PROVIDER_RECEIPT_KINDS.contains(kind);
    }

    private static List<Map<String, Object>> executionEventRows(Object raw) {
        if (!(raw instanceof List<?> items) || items.isEmpty()) return List.of();
        var valid = new ArrayList<Map<String, Object>>();
        for (Object item : items) {
            if (!(item instanceof Map<?, ?> row)) continue;
            var out = new LinkedHashMap<String, Object>();
            Long seq = nonNegativeLong(row.get("seq"));
            if (seq != null) out.put("seq", seq);
            String eventType = row.get("eventType") instanceof String et
                    && ChatStreamEvent.ExecutionEventSignal.ALLOWED_EVENT_TYPES.contains(et) ? et : null;
            if (eventType == null) continue;
            out.put("eventType", eventType);
            if (("SEARCH_STARTED".equals(eventType) || "SEARCH_COMPLETED".equals(eventType))
                    && row.get("taskIdHash") instanceof String task && task.matches("hash:[0-9a-f]{12}")) {
                out.put("taskIdHash", task);
            }
            if (row.get("lifecycleState") instanceof String ls
                    && ChatStreamEvent.ExecutionEventSignal.ALLOWED_LIFECYCLE_STATES.contains(ls)) {
                out.put("lifecycleState", ls);
            }
            for (String key : List.of("actorId", "operationIdHash", "verdict")) {
                if (!(row.get(key) instanceof String value) || !value.matches("^[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}$")) {
                    continue;
                }
                String labelForRedaction = value.replace(':', '.');
                if (labelForRedaction.equals(SafeRedactor.traceLabel(labelForRedaction))) {
                    out.put(key, value);
                }
            }
            for (String key : List.of("count", "durationMs")) {
                Long n = nonNegativeLong(row.get(key));
                if (n != null) out.put(key, n);
            }
            if (row.get("targetPath") instanceof String tp) {
                String safePath = ChatStreamEvent.ExecutionEventSignal.sanitizeWorkspacePath(tp);
                if (safePath != null) out.put("targetPath", safePath);
            }
            if (row.get("changeKind") instanceof String ck
                    && ChatStreamEvent.ExecutionEventSignal.ALLOWED_CHANGE_KINDS.contains(ck)) {
                out.put("changeKind", ck);
            }
            if (row.get("narration") instanceof String nar) {
                String safeNarration = ChatStreamEvent.ExecutionEventSignal.sanitizeNarration(nar);
                if (safeNarration != null) {
                    out.put("narration", safeNarration.length() <= 120 ? safeNarration : safeNarration.substring(0, 120));
                }
            }
            valid.add(Collections.unmodifiableMap(out));
        }
        if (valid.size() <= EXECUTION_EVENT_ROW_LIMIT) return List.copyOf(valid);
        var working = new ArrayList<Map<String, Object>>(valid);
        while (working.size() > EXECUTION_EVENT_ROW_LIMIT) {
            working = new ArrayList<>(evictOneExecutionEventRow(working));
        }
        return List.copyOf(working);
    }

    private static final Set<String> TRACE_PINNED_MILESTONES = Set.of(
            "TASK_STARTED", "PLAN_UPDATED", "EVIDENCE_FOUND", "FILE_CHANGED",
            "SEARCH_COMPLETED", "TOOL_FAILED", "VALIDATION_COMPLETED", "TASK_COMPLETED", "TASK_CANCELLED");

    private static List<Map<String, Object>> evictOneExecutionEventRow(List<Map<String, Object>> rows) {
        if (rows.size() <= 1) return List.of();
        int lastIdx = rows.size() - 1;
        int evictIdx = -1;
        // First evict oldest non-milestone intermediate progress row (preserving opening & terminal rows)
        for (int i = 1; i < lastIdx; i++) {
            String et = java.util.Objects.toString(rows.get(i).get("eventType"), "");
            if (!TRACE_PINNED_MILESTONES.contains(et)) {
                evictIdx = i;
                break;
            }
        }
        if (evictIdx < 0) {
            // A long series of evidence updates must not displace a real search outcome.
            evictIdx = 1;
            for (int i = 1; i < lastIdx; i++) {
                if (!"SEARCH_COMPLETED".equals(rows.get(i).get("eventType"))) {
                    evictIdx = i;
                    break;
                }
            }
        }
        var copy = new ArrayList<Map<String, Object>>(rows.size() - 1);
        for (int i = 0; i < rows.size(); i++) {
            if (i != evictIdx) copy.add(rows.get(i));
        }
        return List.copyOf(copy);
    }

    private static AnswerExecutionTrace withoutOptionalPhaseFacts(AnswerExecutionTrace receipt, boolean newMetrics) {
        var facts = new LinkedHashMap<>(receipt.facts());
        boolean removed = newMetrics ? facts.keySet().removeAll(PHASE_METRICS)
                : facts.keySet().removeAll(RETRIEVAL_PHASE_FACTS);
        if (newMetrics && facts.remove(ATTRIBUTED_REPAIR_STOP) != null) removed = true;
        if (newMetrics && facts.remove(STANDALONE_LEAD_STATUS) != null) removed = true;
        if (newMetrics && facts.remove(JUDGMENT_INVALID_SHAPE) != null) removed = true;
        if (!removed) return receipt;
        return new AnswerExecutionTrace(Collections.unmodifiableMap(facts), receipt.stages(), receipt.searches(),
                receipt.tools(), receipt.modelAttempts(), receipt.executionEvents());
    }

    private static List<Map<String, Object>> searchRows(Map<String, Object> trace) {
        var candidates = new ArrayList<SearchCandidate>();
        int sourceOrder = 0;
        sourceOrder = collectSearchCandidates(candidates, trace.get("web.codex.runs"), "web.codex.runs", sourceOrder);
        sourceOrder = collectSearchCandidates(candidates, trace.get("web.openai.attempt.runs"), "web.openai.attempt.runs", sourceOrder);
        sourceOrder = collectSearchCandidates(candidates, trace.get("web.brave.attempt.runs"), "web.brave.attempt.runs", sourceOrder);
        sourceOrder = collectSearchCandidates(candidates, trace.get("web.naver.filter.runs"), "web.naver.filter.runs", sourceOrder);
        sourceOrder = collectSearchCandidates(candidates, trace.get("web.exa.attempt.runs"), "web.exa.attempt.runs", sourceOrder);
        sourceOrder = collectSearchCandidates(candidates, trace.get("web.exa.runs"), "web.exa.runs", sourceOrder);
        sourceOrder = collectSearchCandidates(candidates, trace.get("web.serpapi.attempt.runs"), "web.serpapi.attempt.runs", sourceOrder);
        sourceOrder = collectSearchCandidates(candidates, trace.get("web.tavily.attempt.runs"), "web.tavily.attempt.runs", sourceOrder);
        collectSearchCandidates(candidates, trace.get("web.await.events"), "web.await.events", sourceOrder);
        if (candidates.isEmpty()) return List.of();

        String contextRequest = firstHashId(trace.get("requestId"), trace.get("x-request-id"), trace.get("trace.id"));
        String contextRetrieval = hashId(trace.get("retrievalExecutionId"));
        String contextSearch = hashId(trace.get("searchExecutionId"));
        var compatible = new ArrayList<SearchCandidate>();
        for (SearchCandidate candidate : candidates) {
            if (!conflictsWithContext(candidate, contextRequest, contextRetrieval, contextSearch)) compatible.add(candidate);
        }
        if (compatible.isEmpty()) return List.of();
        compatible.sort((left, right) -> {
            int compared = Long.compare(right.timeRank(), left.timeRank());
            if (compared != 0) return compared;
            compared = Integer.compare(right.sourceOrder(), left.sourceOrder());
            return compared != 0 ? compared : Integer.compare(right.rowIndex(), left.rowIndex());
        });

        SearchCandidate anchor = null;
        for (SearchCandidate candidate : compatible) {
            if (candidate.hasBinding()) {
                anchor = candidate;
                break;
            }
        }
        String selectedRequest = contextRequest != null ? contextRequest : anchor == null ? null : anchor.requestId();
        String selectedRetrieval = contextRetrieval != null ? contextRetrieval : anchor == null ? null : anchor.retrievalExecutionId();
        String selectedSearch = contextSearch != null ? contextSearch : anchor == null ? null : anchor.searchExecutionId();
        var relatedSearches = new java.util.HashSet<String>();
        var relatedRetrievals = new java.util.HashSet<String>();
        var relatedRequests = new java.util.HashSet<String>();
        for (SearchCandidate candidate : compatible) {
            if (selectedRetrieval != null && selectedRetrieval.equals(candidate.retrievalExecutionId())) {
                if (candidate.searchExecutionId() != null) relatedSearches.add(candidate.searchExecutionId());
                if (candidate.requestId() != null) relatedRequests.add(candidate.requestId());
            }
            if (selectedSearch != null && selectedSearch.equals(candidate.searchExecutionId())) {
                if (candidate.retrievalExecutionId() != null) relatedRetrievals.add(candidate.retrievalExecutionId());
                if (candidate.requestId() != null) relatedRequests.add(candidate.requestId());
            }
            if (selectedRequest != null && selectedRequest.equals(candidate.requestId())) {
                if (candidate.retrievalExecutionId() != null) relatedRetrievals.add(candidate.retrievalExecutionId());
                if (candidate.searchExecutionId() != null) relatedSearches.add(candidate.searchExecutionId());
            }
        }
        if (selectedRetrieval == null && relatedRetrievals.size() == 1) selectedRetrieval = relatedRetrievals.iterator().next();
        if (selectedRequest == null && relatedRequests.size() == 1) selectedRequest = relatedRequests.iterator().next();

        var matched = new ArrayList<BoundSearchCandidate>();
        var unknown = new ArrayList<BoundSearchCandidate>();
        for (SearchCandidate candidate : compatible) {
            String binding = searchBinding(candidate, selectedRetrieval, selectedSearch, selectedRequest,
                    relatedSearches, relatedRetrievals, relatedRequests);
            if (binding == null) continue;
            var bound = new BoundSearchCandidate(candidate, binding, receiptKind(candidate));
            if ("unknown".equals(binding)) unknown.add(bound);
            else matched.add(bound);
        }

        var rows = new ArrayList<Map<String, Object>>();
        var seen = new java.util.HashSet<String>();
        for (var group : List.of(matched, unknown)) {
            for (BoundSearchCandidate bound : group) {
                String dedupKey = dedupKey(bound);
                if (!seen.add(dedupKey)) continue;
                var projected = new LinkedHashMap<>(fields(bound.candidate().row(), SEARCH_FIELDS));
                if (projected.get("requestId") == null && selectedRequest != null && !"unknown".equals(bound.binding())) {
                    projected.put("requestId", selectedRequest);
                }
                projected.put("receiptKind", bound.receiptKind());
                projected.put("receiptBinding", bound.binding());
                rows.add(Collections.unmodifiableMap(projected));
            }
        }
        return List.copyOf(rows);
    }

    private static int collectSearchCandidates(List<SearchCandidate> out, Object raw, String sourceKey, int sourceOrder) {
        if (!(raw instanceof List<?> source)) return sourceOrder;
        int rowIndex = 0;
        for (Object row : source) {
            if (row instanceof Map<?, ?> map) {
                out.add(new SearchCandidate(sourceKey, sourceOrder, rowIndex, map,
                        hashId(map.get("requestId")), hashId(map.get("retrievalExecutionId")),
                        hashId(map.get("searchExecutionId")), hashId(map.get("providerAttemptId"))));
            }
            rowIndex++;
        }
        return sourceOrder + 1;
    }

    private static boolean conflictsWithContext(SearchCandidate candidate, String request, String retrieval, String search) {
        if (request != null && candidate.requestId() != null && !request.equals(candidate.requestId())) return true;
        boolean sameRequest = request != null && request.equals(candidate.requestId());
        if (!sameRequest && retrieval != null && candidate.retrievalExecutionId() != null
                && !retrieval.equals(candidate.retrievalExecutionId())) return true;
        return !sameRequest && search != null && candidate.searchExecutionId() != null && !search.equals(candidate.searchExecutionId())
                && (candidate.retrievalExecutionId() == null || retrieval == null
                || !candidate.retrievalExecutionId().equals(retrieval));
    }

    private static String searchBinding(SearchCandidate candidate, String selectedRetrieval, String selectedSearch,
            String selectedRequest, Set<String> relatedSearches, Set<String> relatedRetrievals, Set<String> relatedRequests) {
        if (!candidate.hasBinding()) return "unknown";
        boolean matchesRetrieval = selectedRetrieval != null && selectedRetrieval.equals(candidate.retrievalExecutionId());
        boolean matchesSearch = selectedSearch != null && selectedSearch.equals(candidate.searchExecutionId());
        boolean matchesRequest = selectedRequest != null && selectedRequest.equals(candidate.requestId());
        if (candidate.retrievalExecutionId() != null && selectedRetrieval != null
                && !selectedRetrieval.equals(candidate.retrievalExecutionId()) && !matchesRequest) return null;
        if (candidate.requestId() != null && selectedRequest != null
                && !selectedRequest.equals(candidate.requestId())) return null;
        if (candidate.searchExecutionId() != null && selectedSearch != null
                && !selectedSearch.equals(candidate.searchExecutionId()) && !matchesRetrieval
                && !relatedSearches.contains(candidate.searchExecutionId()) && !matchesRequest) return null;
        if (matchesSearch) return "search_execution";
        if (matchesRetrieval || relatedSearches.contains(candidate.searchExecutionId())
                || relatedRetrievals.contains(candidate.retrievalExecutionId())
                || relatedRequests.contains(candidate.requestId())) return "retrieval_execution";
        if (matchesRequest) return "request";
        return null;
    }

    private static String receiptKind(SearchCandidate candidate) {
        Object explicit = candidate.row().get("receiptKind");
        if (explicit instanceof String kind && kind.matches("[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}")) return kind;
        if ("web.await.events".equals(candidate.sourceKey())) return "await_attempt";
        if ("web.codex.runs".equals(candidate.sourceKey())) return "native_web_search";
        if (Boolean.TRUE.equals(candidate.row().get("cacheHit"))
                || "CACHE_HIT".equals(candidate.row().get("outcome"))
                || "CACHE_SHARED_IN_FLIGHT".equals(candidate.row().get("outcome"))) return "provider_cache";
        if ("provider_search_method".equals(candidate.row().get("requestCountScope"))) return "hybrid_provider_search_method";
        if (candidate.row().containsKey("clientAttemptBoundary") || candidate.row().containsKey("countScope")
                || candidate.row().containsKey("clientAttemptObserved") || candidate.row().containsKey("providerReceiptObserved")
                || candidate.row().containsKey("httpStatus")) return "provider_wire";
        if ("web.naver.filter.runs".equals(candidate.sourceKey())) return "provider_filter";
        if ("web.exa.attempt.runs".equals(candidate.sourceKey())) return "provider_adapter_attempt";
        if ("web.exa.runs".equals(candidate.sourceKey())) return "provider_adapter";
        return "search_receipt";
    }

    private static String dedupKey(BoundSearchCandidate bound) {
        var row = bound.candidate().row();
        String provider = row.get("provider") instanceof String value ? value
                : row.get("engine") instanceof String value ? value : bound.candidate().sourceKey();
        String attemptId = bound.candidate().providerAttemptId();
        if (attemptId != null) return provider + "|" + bound.receiptKind() + "|" + attemptId;
        Object scope = row.get("requestCountScope");
        if (scope == null) scope = row.get("countScope");
        if (scope == null) scope = row.get("clientAttemptBoundary");
        if (scope == null && "await_attempt".equals(bound.receiptKind())) scope = row.get("step");
        if (scope == null) scope = bound.receiptKind();
        return provider + "|" + bound.receiptKind() + "|" + scope;
    }

    private static String firstHashId(Object... values) {
        for (Object value : values) {
            String id = hashId(value);
            if (id != null) return id;
        }
        return null;
    }

    private static String hashId(Object value) {
        return value instanceof String id && id.matches("hash:[a-f0-9]{12}") ? id : null;
    }

    private static long epochMillis(Object value) {
        if (!(value instanceof Number number)) return 0L;
        long millis = number.longValue();
        return millis >= 0L && millis <= 4_102_444_800_000L ? millis : 0L;
    }

    private record SearchCandidate(String sourceKey, int sourceOrder, int rowIndex, Map<?, ?> row,
            String requestId, String retrievalExecutionId, String searchExecutionId, String providerAttemptId) {
        private boolean hasBinding() {
            return requestId != null || retrievalExecutionId != null || searchExecutionId != null;
        }

        private long timeRank() {
            long finished = epochMillis(row.get("finishedAtEpochMs"));
            if (finished > 0L) return finished;
            long started = epochMillis(row.get("startedAtEpochMs"));
            return started > 0L ? started : epochMillis(row.get("tsMs"));
        }
    }

    private record BoundSearchCandidate(SearchCandidate candidate, String binding, String receiptKind) { }

    private static List<Map<String, Object>> stageRows(Object source) {
        if (!(source instanceof List<?> events)) return List.of();
        var ordered = new TreeMap<Long, Map<String, Object>>();
        for (Object raw : events) {
            if (!(raw instanceof Map<?, ?> row) || !(safe("seq", row.get("seq")) instanceof Long seq)
                    || !row.containsKey("stage") || !row.containsKey("status")) continue;
            var flat = new LinkedHashMap<>(fields(row, STAGE_FIELDS));
            if (row.get("input") instanceof Map<?, ?> input) {
                flat.putAll(fields(input, List.of("queryHash", "queryLen")));
            }
            if (row.get("output") instanceof Map<?, ?> output) {
                flat.putAll(fields(output, List.of("durationMs", "returnedCount")));
                copyFact(flat, "durationMs", output, "stageMs");
            }
            if (row.get("failure") instanceof Map<?, ?> failure) {
                copyFact(flat, "reason", failure, "reasonCode");
            }
            if (row.get("control") instanceof Map<?, ?> control) {
                copyFact(flat, "failureAction", control, "action");
                copyFact(flat, "reason", control, "reasonCode");
            }
            ordered.putIfAbsent(seq, Collections.unmodifiableMap(flat));
        }
        return ordered.values().stream().limit(20).toList();
    }

    private static void copyFact(Map<String, Object> target, String key, Map<?, ?> source, String sourceKey) {
        Object value = safe(key, source.get(sourceKey));
        if (value != null) target.putIfAbsent(key, value);
    }

    private static List<Map<String, Object>> rows(Object raw, List<String> allowed, int limit) {
        if (!(raw instanceof List<?> source)) return List.of();
        List<Map<String, Object>> result = new ArrayList<>();
        for (Object row : source) {
            if (!(row instanceof Map<?, ?> map)) continue;
            var projected = fields(map, allowed);
            if (!projected.isEmpty()) result.add(projected);
            if (result.size() == limit) break;
        }
        return List.copyOf(result);
    }

    private static Map<String, Object> fields(Map<?, ?> source, List<String> names) {
        var result = new LinkedHashMap<String, Object>();
        for (String name : names) {
            Object value = safe(name, source.get(name));
            if (value != null) result.put(name, value);
        }
        return Collections.unmodifiableMap(result);
    }

    private static Map<String, Object> publicFacts(Map<?, ?> source) {
        var facts = new LinkedHashMap<>(fields(source, FACTS));
        facts.putAll(fields(source, PHASE_METRICS));
        return Collections.unmodifiableMap(facts);
    }

    private static Long nonNegativeLong(Object value) {
        if ((value instanceof Integer || value instanceof Long) && value instanceof Number number) {
            long count = number.longValue();
            return count >= 0L && count <= 1_000_000_000L ? count : null;
        }
        return null;
    }

    private static List<Map<String, Object>> retrievalOrderExecutions(Object value) {
        if (!(value instanceof List<?> rows)) return null;
        var clean = new ArrayList<Map<String, Object>>();
        for (Object item : rows) {
            if (!(item instanceof Map<?, ?> row)
                    || !(row.get("origin") instanceof String origin)
                    || !Set.of("order_service", "explicit_override", "default_fallback", "fixed_chain").contains(origin)
                    || !(row.get("earlyStopped") instanceof Boolean earlyStopped)
                    || !retrievalOrder(row.get("plan"))
                    || !retrievalOrder(row.get("handlerStarts"))) continue;
            var plan = (List<?>) row.get("plan");
            var starts = (List<?>) row.get("handlerStarts");
            if ("fixed_chain".equals(origin) && (earlyStopped || !plan.equals(List.of("WEB", "KG", "VECTOR")))) continue;
            if (!plan.stream().filter(starts::contains).toList().equals(starts)) continue;
            if (earlyStopped && (starts.isEmpty() || plan.get(plan.size() - 1).equals(starts.get(starts.size() - 1)))) {
                continue;
            }
            clean.add(Map.of("origin", origin, "plan", List.copyOf(plan),
                    "handlerStarts", List.copyOf(starts), "earlyStopped", earlyStopped));
            if (clean.size() == 4) break;
        }
        return clean.isEmpty() ? null : List.copyOf(clean);
    }

    private static boolean retrievalOrder(Object value) {
        return value instanceof List<?> order && order.size() <= 3
                && order.stream().allMatch(item -> item instanceof String name
                        && Set.of("WEB", "VECTOR", "KG").contains(name))
                && order.stream().distinct().count() == order.size();
    }

    private static String comparisonTrust(Object value) {
        if (!(value instanceof String summary)) return null;
        if ("profile_unavailable".equals(summary) || "analysis_unavailable".equals(summary)) return summary;
        if (!summary.matches("evidence(?::[0-9]{1,3}){5}")) return null;
        var counts = summary.split(":");
        int previous = 999;
        for (int index = 1; index < counts.length; index++) {
            int count = Integer.parseInt(counts[index]);
            if (count > previous) return null;
            previous = count;
        }
        return summary;
    }

    public static List<ChatStreamEvent.VectorRetrievalSnapshot> vectorRetrievalSnapshots(
            Map<String, Object> meta, java.util.function.Function<Object, String> skipLabel) {
        if (!(meta.get("vector.retrieval.executions.v1") instanceof List<?> rows) || rows.isEmpty()) return null;
        List<ChatStreamEvent.VectorRetrievalSnapshot> snapshots = new ArrayList<>();
        for (Object value : rows) {
            if (snapshots.size() >= 32) break;
            if (!(value instanceof Map<?, ?> row)) continue;
            Object expected = meta.get("vector.retrieval.bindings.v1") instanceof Map<?, ?> bindings
                    ? bindings.get(row.get("executionId")) : null;
            Map<?, ?> binding = expected instanceof Map<?, ?> valueBinding ? valueBinding : Map.of();
            Object ownerId = meta.get("vector.retrieval.ownerId");
            Object requestId = meta.get("requestId");
            if (!(requestId instanceof String id) || id.isBlank()) requestId = meta.get("x-request-id");
            String requestHash = requestId instanceof String id && !id.isBlank() ? SafeRedactor.hashValue(id) : null;
            String retrievalHash = meta.get("retrievalExecutionId") instanceof String id && !id.isBlank()
                    ? SafeRedactor.hashValue(id) : null;
            boolean bound = ownerId instanceof String id
                    && id.matches("[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
                    && ownerId.equals(binding.get("ownerId")) && ownerId.equals(row.get("ownerId"))
                    && java.util.Objects.equals(requestHash, binding.get("requestIdHash"))
                    && java.util.Objects.equals(binding.get("requestIdHash"), row.get("requestIdHash"))
                    && java.util.Objects.equals(binding.get("retrievalExecutionIdHash"), row.get("retrievalExecutionIdHash"))
                    && (retrievalHash == null || retrievalHash.equals(binding.get("retrievalExecutionIdHash")))
                    && (!row.containsKey("requestId") || java.util.Objects.equals(requestId, row.get("requestId")))
                    && (!row.containsKey("retrievalExecutionId")
                        || java.util.Objects.equals(meta.get("retrievalExecutionId"), row.get("retrievalExecutionId")));
            Integer[] counts = new Integer[4];
            String[] keys = {"storeAttempts", "storeResponses", "rawMatchCount", "keptCount"};
            for (int i = 0; i < keys.length; i++) {
                Object count = row.get(keys[i]);
                if (count instanceof Integer n && n >= 0 && n <= 1000000) counts[i] = n;
            }
            snapshots.add(new ChatStreamEvent.VectorRetrievalSnapshot(
                    row.get("executionId") instanceof String id ? id : null,
                    row.get("outcome") instanceof String outcome ? outcome : null,
                    counts[0], counts[1], counts[2], counts[3], bound, skipLabel.apply(row.get("skipReason"))));
        }
        return snapshots.isEmpty() ? null : List.copyOf(snapshots);
    }

    // Preserve I/O only for complete sets of verified operations whose match counts were unavailable.
    // Execution IDs deduplicate live events and are never persisted in this fact.
    private static List<Map<String, Integer>> vectorStoreOperations(Map<String, Object> trace) {
        Object input = trace.get("vector.retrieval.executions.v1");
        if (!(input instanceof List<?> rows) || rows.isEmpty() || rows.size() > 32) return null;
        var snapshots = vectorRetrievalSnapshots(trace, ignored -> null);
        if (snapshots == null || snapshots.size() != rows.size()) return null;
        var distinct = new LinkedHashMap<String, Map<String, Integer>>();
        for (var row : snapshots) {
            if (!Boolean.TRUE.equals(row.bindingVerified()) || row.executionId() == null
                    || !"UNKNOWN".equals(row.outcome()) || row.storeAttempts() == null
                    || row.storeResponses() == null || row.storeResponses() <= 0) return null;
            var counts = Map.of("attempts", row.storeAttempts(), "responses", row.storeResponses());
            var previous = distinct.putIfAbsent(row.executionId(), counts);
            if (previous != null && !previous.equals(counts)) return null;
        }
        return List.copyOf(distinct.values());
    }

    private static List<Map<String, Integer>> checkedStoreOperations(Object value) {
        if (!(value instanceof List<?> rows) || rows.isEmpty() || rows.size() > 32) return null;
        var checked = new ArrayList<Map<String, Integer>>();
        for (Object item : rows) {
            if (!(item instanceof Map<?, ?> row) || row.size() != 2
                    || !(row.get("attempts") instanceof Integer attempts) || attempts > 1_000_000
                    || !(row.get("responses") instanceof Integer responses) || responses <= 0
                    || responses > attempts) return null;
            checked.add(Map.of("attempts", attempts, "responses", responses));
        }
        return List.copyOf(checked);
    }

    private static Map<String, Object> fusionSummary(Object value) {
        // Persist only the same bounded counts and method as the live pipeline snapshot.
        if (!(value instanceof Map<?, ?> row)
                || !(row.get("method") instanceof String method)
                || !Set.of("RRF", "WEIGHTED_RRF", "SOFTMAX", "FLATTEN_FALLBACK").contains(method)
                || !(row.get("nonemptyInputs") instanceof Integer inputs) || inputs < 0 || inputs > 1_000_000
                || !(row.get("outputCount") instanceof Integer outputs) || outputs < 0 || outputs > 1_000_000
                || (inputs == 0 && outputs > 0)) return null;
        return Map.of("method", method, "nonemptyInputs", inputs, "outputCount", outputs);
    }

    private static Object safe(String key, Object value) {
        if ("rag.dynamic.agentCalls".equals(key)) {
            Long count = nonNegativeLong(value);
            return count != null && count <= 1 ? count : null;
        }
        if ("timeBudget.policy.routePath".equals(key)) {
            return value instanceof String rp && rp.matches("[a-z0-9_]{1,24}(?::[a-z0-9_]{1,24}){0,5}") ? rp : null;
        }
        if ("retrieval.order.executions".equals(key)) return retrievalOrderExecutions(value);
        if (VECTOR_STORE_OPERATIONS.equals(key)) return checkedStoreOperations(value);
        if ("retrieval.fusion.completed.v1".equals(key)) return fusionSummary(value);
        if ("factVerifier.comparisonTrust".equals(key)) return comparisonTrust(value);
        if ("factVerifier.entityCheck.first".equals(key) || "factVerifier.entityCheck.last".equals(key)) {
            return value instanceof String check && check.matches("(?:matched|missing_in_evidence)"
                    + ":[0-9]{1,3}:[0-9]{1,3}:[0-9]{1,3}:(?:none|(?:patch_label|release_label|branch_label|redacted)"
                    + "(?:_(?:patch_label|release_label|branch_label|redacted)){0,3})") ? check : null;
        }
        if ("factVerifier.entityCoverage".equals(key)) {
            return value instanceof String coverage && Set.of("PRESENT", "MISSING", "UNKNOWN").contains(coverage)
                    ? coverage : null;
        }
        if ("finalAnswer.memoryDenyReason".equals(key)) {
            return value instanceof String reason && Set.of("none", "answer_contract_hold", "write_disabled",
                    "verification_outcome_unknown", "verification_not_accepted", "memory_policy_denied",
                    "creative_result", "fallback_result", "weak_result", "sanitizer_fallback").contains(reason)
                    ? reason : null;
        }
        Set<String> dynamicRagLabels = DYNAMIC_RAG_LABELS.get(key);
        if (dynamicRagLabels != null) {
            return value instanceof String label && dynamicRagLabels.contains(label) ? label : null;
        }
        if ("relationReasoning.status".equals(key)) return "graph_prepared".equals(value) ? value : null;
        if ("relationReasoning.depth".equals(key)) return ChatRelationReasoning.validDepth(value) ? value : null;
        if ("relationReasoning.preparationMillis".equals(key) || "relationReasoning.searchMillis".equals(key)) {
            return nonNegativeLong(value);
        }
        if ("relationReasoning.supportSearch".equals(key) || "relationReasoning.refuteSearch".equals(key)) {
            return com.example.lms.service.rag.graph.reasoning.ChatRelationEvidenceStep.validSearchOutcome(value) ? value : null;
        }
        if (key.startsWith("relationReasoning.hypothesis")) {
            return ChatRelationReasoning.validHypothesis(value) ? value : null;
        }
        if ("relationReasoning.nodeCount".equals(key) || "relationReasoning.edgeCount".equals(key)) {
            Long count = nonNegativeLong(value);
            long limit = "relationReasoning.nodeCount".equals(key) ? ChatRelationReasoning.MAX_NODES : ChatRelationReasoning.MAX_EDGES;
            return count != null && count <= limit ? count : null;
        }
        if (key.startsWith("relationReasoning.connection")) {
            return ChatRelationReasoning.validConnection(value) ? value : null;
        }
        if (PROMOTION_REASON.equals(key) || INITIAL_PROMOTION_REASON.equals(key)) {
            return value instanceof String reason && PROMOTION_REASONS.contains(reason) ? reason : null;
        }
        if (CITE_RECOVERY_SKIP.equals(key)) {
            return value instanceof String reason && CITE_RECOVERY_SKIPS.contains(reason) ? reason : null;
        }
        if (CITE_RECOVERY_OUTCOME.equals(key)) {
            return value instanceof String outcome && CITE_RECOVERY_OUTCOMES.contains(outcome) ? outcome : null;
        }
        if ("prompt.outputDepth".equals(key)) {
            return value instanceof String depth && OUTPUT_DEPTHS.contains(depth) ? depth : null;
        }
        if ("selfask.safetyGate.detail".equals(key)) {
            return value instanceof String detail && SEARCH_GATE_DETAILS.contains(detail) ? detail : null;
        }
        if (ATTRIBUTED_REPAIR_STOP.equals(key)) {
            return value instanceof String reason && ATTRIBUTED_REPAIR_STOPS.contains(reason) ? reason : null;
        }
        if (STANDALONE_LEAD_STATUS.equals(key)) {
            return value instanceof String label && STANDALONE_LEAD_STATUSES.contains(label) ? label : null;
        }
        if (DEFINITION_IDENTITY_STATUS.equals(key)) {
            return value instanceof String label && DEFINITION_IDENTITY_STATUSES.contains(label) ? label : null;
        }
        if (JUDGMENT_INVALID_SHAPE.equals(key)) {
            return value instanceof String label && JUDGMENT_INVALID_SHAPES.contains(label) ? label : null;
        }
        if ("chat.search.light.reason".equals(key)) {
            return value instanceof String reason && Set.of("request_or_policy_blocked", "private_outgoing_query",
                    "executor_saturated", "subject_recovery_unavailable", "subject_evidence_gap",
                    "self_contained_chat_task", "self_contained_task", "general_concept_definition",
                    "session_context", "no_external_evidence_needed", "privacy-blocked", "budget_exhausted",
                    "cancelled", "light-no-admissible-results").contains(reason) ? reason : null;
        }
        if ("chat.search.subject.hash".equals(key) || "chat.search.originalQueryHash".equals(key)
                || "chat.search.transformedQueryHash".equals(key)) {
            return value instanceof String hash && hash.matches("hash:[a-f0-9]{12}") ? hash : null;
        }
        if ("rag.attribution.contributingLanes".equals(key)) {
            return value instanceof String lanes && lanes.matches("^[A-Z0-9_,]{1,120}$")
                    && java.util.Arrays.stream(lanes.split(",", -1)).allMatch(CONTRIBUTING_LANES::contains)
                    ? lanes : null;
        }
        if ("factVerifier.meta.status".equals(key)) {
            return value instanceof String status && Set.of("not_run", "CONSISTENT", "MISMATCH",
                    "INSUFFICIENT", "CONFLICTING", "malformed").contains(status) ? status : null;
        }
        if ("modelFailureCategory".equals(key)) {
            return value instanceof String cat && Set.of("AUTH_ERROR", "PROVIDER_RATE_LIMIT",
                    "MODEL_UNSUPPORTED", "LOCAL_EXECUTION_ERROR").contains(cat) ? cat : null;
        }
        if ("factVerifier.releaseMode".equals(key)) {
            if (!(value instanceof String mode)) return null;
            String upper = mode.trim().toUpperCase(java.util.Locale.ROOT);
            return Set.of("STANDARD_VERIFIED", "CONDITIONAL_TECHNICAL_FALLBACK", "REJECTED_SUBSTANTIVE").contains(upper)
                    ? upper : null;
        }
        if ("chatgpt.oauth.generation.effortRequested".equals(key)) {
            return value instanceof String effort && Set.of("low", "medium").contains(effort) ? effort : null;
        }
        if ("chatgpt.oauth.generation.effortSent".equals(key)) {
            return value instanceof String effort && Set.of("low", "medium", "none_sent").contains(effort) ? effort : null;
        }
        if ("chatgpt.oauth.generation.effortEchoed".equals(key) || "rag.dynamic.comparisonEvidenceRecovered".equals(key)) {
            return value instanceof Boolean flag ? flag : null;
        }
        if ("httpStatus".equals(key) || "rerank.api.httpStatus".equals(key)) {
            Long status = nonNegativeLong(value);
            return status != null && status >= 100L && status <= 599L ? status : null;
        }
        if (SEARCH_COUNT_FIELDS.contains(key)) return nonNegativeLong(value);
        if (SEARCH_ROWS_OMITTED.equals(key)) return nonNegativeLong(value);
        if (SEARCH_ROWS_COMPACTED.equals(key)) return value instanceof Boolean flag ? flag : null;
        if (TYPED_BOOLEAN_FACTS.contains(key)) return value instanceof Boolean flag ? flag : null;
        if (TYPED_LONG_FACTS.contains(key) || PHASE_METRICS.contains(key)) return nonNegativeLong(value);
        if (TYPED_LABEL_FACTS.contains(key) && !(value instanceof String)) return null;
        if (value instanceof Boolean flag) return flag;
        Long count = nonNegativeLong(value);
        if (count != null) return count;
        if (!(value instanceof String label)) return null;
        String labelForRedaction = MODELS.contains(key) ? label.replaceAll("[/+@]", ".") : label;
        if (!labelForRedaction.equals(SafeRedactor.traceLabel(labelForRedaction))) return null;
        if ("queryHash".equals(key) || key.endsWith("providerQueryHash")) {
            if (label.matches("[a-f0-9]{12}")) return "hash:" + label;
            return label.matches("hash:[a-f0-9]{12}") ? label : null;
        }
        if (SEARCH_HASH_FIELDS.contains(key)) {
            return label.matches("hash:[a-f0-9]{12}") ? label : null;
        }
        if ("nativeModel".equals(key)) {
            return label.matches("gpt-5\\.6-luna(?:-\\d{4}-\\d{2}-\\d{2})?") ? label : null;
        }
        return label.matches(MODELS.contains(key) ? "[A-Za-z0-9][A-Za-z0-9_.:/+@-]{0,79}"
                : "[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}") ? label : null;
    }

    public String encode() {
        try {
            byte[] bytes = MAPPER.writeValueAsBytes(this);
            return bytes.length <= MAX_BYTES ? Base64.getUrlEncoder().withoutPadding().encodeToString(bytes) : null;
        } catch (Exception invalid) {
            return null;
        }
    }

    public static AnswerExecutionTrace decode(String encoded) {
        if (encoded == null || encoded.length() > 10_923 || !encoded.matches("[A-Za-z0-9_-]+")) return null;
        try {
            byte[] bytes = Base64.getUrlDecoder().decode(encoded);
            if (bytes.length > MAX_BYTES) return null;
            Map<String, Object> root = MAPPER.readValue(bytes, new TypeReference<>() {});
            if (!(root.get("facts") instanceof Map<?, ?> raw)) return null;
            var facts = publicFacts(raw);
            if (!facts.containsKey("serverElapsedMs")) return null;
            var trace = new AnswerExecutionTrace(facts, rows(root.get("stages"), STAGE_FIELDS, 20),
                    rows(root.get("searches"), SEARCH_FIELDS, SEARCH_ROW_LIMIT), rows(root.get("tools"), TOOL_FIELDS, 8),
                    rows(root.get("modelAttempts"), MODEL_ATTEMPT_FIELDS, 8),
                    executionEventRows(root.get("executionEvents")));
            return MAPPER.writeValueAsBytes(trace).length <= MAX_BYTES ? trace : null;
        } catch (Exception invalid) {
            return null;
        }
    }
}
