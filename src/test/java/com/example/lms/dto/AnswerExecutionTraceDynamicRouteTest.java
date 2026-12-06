package com.example.lms.dto;

import java.util.Base64;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.Map;
import org.junit.jupiter.api.Test;

import static org.assertj.core.api.Assertions.assertThat;

class AnswerExecutionTraceDynamicRouteTest {
    @Test
    void capturesOnlyBoundedAgentOrchestrationFacts() {
        var facts = AnswerExecutionTrace.capture(Map.of(
                "rag.dynamic.agentCalls", 1,
                "chat.agentOrch.executedAgents", "nova-core",
                "chat.agentOrch.stage", "defense_verify",
                "chat.agentOrch.verifyVerdict", "PARTIAL",
                "chat.agentOrch.synergyApplied", true,
                "chat.agentOrch.roleSwapReason", "limited_evidence",
                "chat.agentOrch.draft", "private draft"), null, false, 0).facts();
        assertThat(facts).containsEntry("rag.dynamic.agentCalls", 1L)
                .containsEntry("chat.agentOrch.executedAgents", "nova-core")
                .containsEntry("chat.agentOrch.stage", "defense_verify")
                .containsEntry("chat.agentOrch.verifyVerdict", "PARTIAL")
                .containsEntry("chat.agentOrch.synergyApplied", true)
                .containsEntry("chat.agentOrch.roleSwapReason", "limited_evidence")
                .doesNotContainKey("chat.agentOrch.draft");
        assertThat(AnswerExecutionTrace.capture(Map.of(
                "rag.dynamic.agentCalls", 2,
                "chat.agentOrch.executedAgents", "prompt-helper",
                "chat.agentOrch.stage", "private stage",
                "chat.agentOrch.verifyVerdict", "invented",
                "chat.agentOrch.cooldownNonRetryable", "true",
                "chat.agentOrch.roleSwapReason", "private reason"), null, false, 0).facts())
                .containsOnlyKeys("ragUsed", "serverElapsedMs");
    }

    @Test
    void preservesCanonicalSubsystemAndRedactedSearchObservations() {
        var facts = Map.<String, Object>ofEntries(
                Map.entry("chat.subsystem.overallState", "PARTIAL_WITH_RESIDUAL_FAILURE"),
                Map.entry("chat.subsystem.legacyWebState", "EXECUTION_FAILED"),
                Map.entry("chat.subsystem.codexWebState", "VERIFIED_OK"),
                Map.entry("chat.subsystem.vectorRagState", "SKIPPED_BY_POLICY"),
                Map.entry("chat.subsystem.graphRagState", "EXECUTED_NO_EVIDENCE"),
                Map.entry("chat.subsystem.agentOrchState", "RECOVERED_BY_FALLBACK"),
                Map.entry("chat.subsystem.novaAnalyzeTimedOut", true),
                Map.entry("web.codex.control", "live"), Map.entry("web.codex.mode", "cached"),
                Map.entry("web.codex.enabled", true), Map.entry("web.codex.invoked", false),
                Map.entry("web.codex.searchCallObserved", false), Map.entry("web.codex.sourcesCount", 2L),
                Map.entry("web.codex.latencyMs", 14L), Map.entry("web.codex.rescuedLegacyFailure", true),
                Map.entry("chat.search.originalQueryHash", "hash:123456abcdef"),
                Map.entry("chat.search.originalQueryLen", 11L),
                Map.entry("chat.search.transformedQueryHash", "hash:abcdef123456"),
                Map.entry("chat.search.transformedQueryLen", 17L),
                Map.entry("chat.search.transformReason", "query_rewrite"),
                Map.entry("rag.attribution.contributingLanes", "CODEX_WEB,VECTOR_RAG"));
        var trace = AnswerExecutionTrace.capture(facts, null, true, 5);
        assertThat(AnswerExecutionTrace.decode(trace.encode()).facts()).containsAllEntriesOf(facts);
        assertThat(AnswerExecutionTrace.capture(Map.of("chat.subsystem.agentOrchState", "AUTH_OR_QUOTA_LIMITED"),
                null, false, 0).facts()).containsEntry("chat.subsystem.agentOrchState", "AUTH_OR_QUOTA_LIMITED");
    }

    @Test
    void rejectsUnknownStatesRawQueryTextAndInvalidLanes() {
        var trace = AnswerExecutionTrace.capture(Map.of(
                "chat.subsystem.overallState", "unknown-state",
                "web.codex.control", "unrecognized",
                "web.codex.mode", "arbitrary",
                "web.codex.invoked", "true",
                "web.codex.sourcesCount", -1,
                "chat.search.originalQueryHash", "raw synthetic query",
                "chat.search.transformedQueryHash", "hash:not_a_digest",
                "chat.search.transformReason", "raw_reason_text",
                "rag.attribution.contributingLanes", "CODEX_WEB,UNRECOGNIZED"), null, false, 0);
        assertThat(trace.facts()).containsOnlyKeys("ragUsed", "serverElapsedMs");
    }

    @Test
    void preservesObservedValuesAcrossLiveAndSavedReceipts() {
        var facts = Map.<String, Object>ofEntries(
                Map.entry("rag.dynamic.route", "WEB_SEARCH_RAG"),
                Map.entry("rag.dynamic.routeReason", "bounded_factual_lookup"),
                Map.entry("rag.dynamic.escalated", true),
                Map.entry("rag.dynamic.escalationReason", "lite_evidence_insufficient"),
                Map.entry("rag.dynamic.kgActivated", false),
                Map.entry("rag.dynamic.kgReason", "disabled_by_request"),
                Map.entry("rag.dynamic.earlyStopped", false),
                Map.entry("rag.dynamic.dedupedCount", 2L),
                Map.entry("rag.dynamic.reuseOutcome", "staleness_requires_fresh_evidence"),
                Map.entry("rag.dynamic.searchCalls", 0L),
                Map.entry("rag.dynamic.duplicateSearchSuppressed", true));
        var live = AnswerExecutionTrace.capture(facts, null, true, 19);
        assertThat(live.facts()).containsAllEntriesOf(facts);
        assertThat(AnswerExecutionTrace.decode(live.encode())).isEqualTo(live);
    }

    @Test
    void rejectsUnsupportedLabelsValuesAndExtraFacts() {
        var facts = Map.<String, Object>ofEntries(
                Map.entry("rag.dynamic.route", "FAKE_ROUTE"),
                Map.entry("rag.dynamic.routeReason", "private_value"),
                Map.entry("rag.dynamic.escalated", "true"),
                Map.entry("rag.dynamic.escalationReason", 3L),
                Map.entry("rag.dynamic.kgActivated", 1L),
                Map.entry("rag.dynamic.kgReason", "private_graph"),
                Map.entry("rag.dynamic.earlyStopped", "false"),
                Map.entry("rag.dynamic.dedupedCount", 1_000_000_001L),
                Map.entry("rag.dynamic.reuseOutcome", "raw query"),
                Map.entry("rag.dynamic.searchCalls", -1L),
                Map.entry("rag.dynamic.duplicateSearchSuppressed", 0L),
                Map.entry("rag.dynamic.query", "synthetic private text"));
        var live = AnswerExecutionTrace.capture(facts, null, false, 0);
        assertThat(live.facts()).doesNotContainKeys(facts.keySet().toArray(String[]::new));
    }

    @Test
    void keepsRouteSummaryWhenLargeReceiptsReachTheByteBudget() {
        String label = "observed_step_label_for_synthetic_receipt";
        var search = Map.<String, Object>ofEntries(
                Map.entry("engine", label), Map.entry("provider", label),
                Map.entry("stage", label), Map.entry("step", label), Map.entry("cause", label),
                Map.entry("outcome", label), Map.entry("failureReason", label),
                Map.entry("fallbackReason", label), Map.entry("delegationReason", label),
                Map.entry("queryHash", "123456789abc"), Map.entry("latencyMs", 1000L));
        var source = new LinkedHashMap<String, Object>();
        for (String key : new String[] {"web.codex.runs", "web.await.events", "web.brave.attempt.runs",
                "web.naver.filter.runs", "web.exa.runs"}) {
            source.put(key, Collections.nCopies(8, search));
        }
        source.put("rag.dynamic.route", "HYBRID_AGENTIC_RAG");
        source.put("rag.dynamic.routeReason", "bounded_factual_lookup");
        source.put("rag.dynamic.escalated", true);
        source.put("rag.dynamic.escalationReason", "web_evidence_insufficient");
        source.put("rag.dynamic.kgActivated", true);
        source.put("chat.subsystem.overallState", "PARTIAL_WITH_RESIDUAL_FAILURE");
        source.put("chat.subsystem.legacyWebState", "EXECUTION_FAILED");
        source.put("rag.attribution.contributingLanes", "CODEX_WEB");

        var trace = AnswerExecutionTrace.capture(source, null, true, 2000);
        assertThat(trace.encode()).isNotNull();
        assertThat(Base64.getUrlDecoder().decode(trace.encode()).length).isLessThanOrEqualTo(8192);
        assertThat(AnswerExecutionTrace.decode(trace.encode()).facts())
                .containsEntry("rag.dynamic.route", "HYBRID_AGENTIC_RAG")
                .containsEntry("rag.dynamic.routeReason", "bounded_factual_lookup")
                .containsEntry("rag.dynamic.kgActivated", true)
                .containsEntry("chat.subsystem.overallState", "PARTIAL_WITH_RESIDUAL_FAILURE")
                .containsEntry("chat.subsystem.legacyWebState", "EXECUTION_FAILED")
                .containsEntry("rag.attribution.contributingLanes", "CODEX_WEB")
                .containsEntry("rag.dynamic.escalationReason", "web_evidence_insufficient");
    }
}
