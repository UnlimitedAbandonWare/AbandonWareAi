package com.example.lms.dto;

import org.junit.jupiter.api.Test;

import java.util.Base64;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

class AnswerExecutionTracePolicyFieldsTest {
    @Test
    void restoresOnlyTheValidatedFusionSummary() {
        String key = "retrieval.fusion.completed.v1";
        for (String method : java.util.List.of("RRF", "WEIGHTED_RRF", "SOFTMAX", "FLATTEN_FALLBACK")) {
            var trace = AnswerExecutionTrace.capture(Map.of(key, Map.of("method", method, "nonemptyInputs", 1,
                    "outputCount", 4, "scoreBreakdown", "private", "rawText", "private")), null, true, 5L);
            var expected = Map.of("method", method, "nonemptyInputs", 1, "outputCount", 4);
            assertEquals(expected, trace.facts().get(key));
            assertEquals(expected, AnswerExecutionTrace.decode(trace.encode()).facts().get(key));
        }
        for (var invalid : java.util.List.of(
                Map.of("method", "unknown", "nonemptyInputs", 1, "outputCount", 1),
                Map.of("method", "RRF", "nonemptyInputs", 0, "outputCount", 1),
                Map.of("method", "RRF", "nonemptyInputs", -1, "outputCount", 0),
                Map.of("method", "RRF", "nonemptyInputs", "1", "outputCount", 0),
                Map.of("method", "RRF", "nonemptyInputs", 1, "outputCount", 1_000_001))) {
            var trace = AnswerExecutionTrace.capture(Map.of(key, invalid), null, true, 5L);
            assertFalse(trace.facts().containsKey(key));
        }
    }

    @Test
    void restoresOnlyAllowlistedDefinitionIdentityOutcomes() {
        String key = "claimVerifier.definition.identityStatus";
        for (String label : java.util.List.of("not_evaluated", "resolved", "unresolved", "judgment_unknown")) {
            var trace = AnswerExecutionTrace.capture(Map.of(key, label), null, true, 5L);
            assertEquals(label, AnswerExecutionTrace.decode(trace.encode()).facts().get(key));
        }
        var rejected = AnswerExecutionTrace.capture(Map.of(key, "https://example.invalid/private"), null, true, 5L);
        assertFalse(rejected.facts().containsKey(key));
    }

    @Test
    void restoresComparisonTrustCountsAndRejectsPrivateOrInconsistentDetails() {
        String key = "factVerifier.comparisonTrust";
        String gap = "rag.dynamic.comparisonGapSearch";
        String authority = "rag.dynamic.comparisonAuthorityGap";
        String provider = "rag.dynamic.comparisonAuthorityProvider";
        String methodObserved = "rag.dynamic.comparisonAuthorityProviderMethodObserved";
        String outcome = "rag.dynamic.comparisonAuthorityProviderOutcome";
        var trace = AnswerExecutionTrace.capture(Map.of(key, "evidence:8:6:4:2:0",
                gap, "authority_not_found", authority, true, provider, "brave",
                methodObserved, false, outcome, "CACHE_HIT"), null, true, 5L);
        assertEquals("evidence:8:6:4:2:0", trace.facts().get(key));
        assertEquals("authority_not_found", trace.facts().get(gap));
        assertEquals(true, trace.facts().get(authority));
        assertEquals("brave", trace.facts().get(provider));
        assertEquals(false, trace.facts().get(methodObserved));
        assertEquals("CACHE_HIT", trace.facts().get(outcome));
        assertEquals(trace.facts(), AnswerExecutionTrace.decode(trace.encode()).facts());
        for (String unavailable : java.util.List.of("profile_unavailable", "analysis_unavailable")) {
            var noCounts = AnswerExecutionTrace.capture(Map.of(key, unavailable), null, true, 5L);
            assertEquals(unavailable, noCounts.facts().get(key));
        }
        for (String invalid : java.util.List.of("evidence:8:6:4:2:3", "evidence:8:6:4:-2:0",
                "evidence:2000:6:4:2:0", "https://example.invalid/private")) {
            var rejected = AnswerExecutionTrace.capture(Map.of(key, invalid, gap, invalid, authority, "true",
                    provider, invalid, methodObserved, "false", outcome, invalid), null, true, 5L);
            for (String field : java.util.List.of(key, gap, authority, provider, methodObserved, outcome)) {
                assertFalse(rejected.facts().containsKey(field), field);
            }
        }
    }

    @Test
    void restoresOnlyBoundedEntityAndMemoryDecisions() {
        String first = "factVerifier.entityCheck.first";
        String last = "factVerifier.entityCheck.last";
        String memory = "finalAnswer.memoryDenyReason";
        var observed = Map.<String, Object>of(first, "missing_in_evidence:5:2:1:patch_label_redacted",
                last, "matched:3:3:1:none", memory, "verification_not_accepted",
                "factVerifier.entityCoverage", "MISSING");
        var trace = AnswerExecutionTrace.capture(observed, null, true, 5L);
        observed.forEach((key, value) -> assertEquals(value, trace.facts().get(key), key));
        assertEquals(trace.facts(), AnswerExecutionTrace.decode(trace.encode()).facts());
        var rejected = AnswerExecutionTrace.capture(Map.of(first, "missing_in_evidence:5:2:1:PrivateName",
                last, "matched:2000:2000:1:none", memory, "private_policy_value"), null, true, 5L);
        observed.keySet().forEach(key -> assertFalse(rejected.facts().containsKey(key), key));
    }

    @Test
    void preservesObservedPolicyFactsAcrossCaptureAndRestoreWithinTheByteCap() {
        Map<String, Object> expected = Map.ofEntries(
                Map.entry("chat.llm.authOnly", true),
                Map.entry("embed.apiLane.attempts", 2L),
                Map.entry("embed.apiLane.fallbackUsed", true),
                Map.entry("embed.apiLane.fallbackCategory", "transient"),
                Map.entry("embed.apiLane.fallbackReason", "rate_limited"),
                Map.entry("embed.apiLane.fallbackEntryMs", 19L),
                Map.entry("embed.apiLane.servingProvider", "local"),
                Map.entry("rerank.api.attempted", true),
                Map.entry("rerank.api.model", "catalog/reranker-v1"),
                Map.entry("rerank.chain.backend", "local"),
                Map.entry("rerank.api.disabledReason", "http_429"),
                Map.entry("rerank.api.httpStatus", 429L),
                Map.entry("rerank.api.elapsedMs", 41L),
                Map.entry("rerank.local.elapsedMs", 28L),
                Map.entry("rerank.cutoff.dropped", 3L),
                Map.entry("chat.citableAlias.initialPromotionReason", "evidence_gate_blocked"),
                Map.entry("chat.citableAlias.attempted", true),
                Map.entry("chat.citableAlias.repromotions", 1L),
                Map.entry("chat.citableAlias.lastOutcome", "committed"),
                Map.entry("rag.evidence.appendix.dedupedCount", 0L));

        var trace = AnswerExecutionTrace.capture(expected, null, true, 120L);
        expected.forEach((key, value) -> assertEquals(value, trace.facts().get(key), key));
        String encoded = trace.encode();
        assertNotNull(encoded);
        assertTrue(Base64.getUrlDecoder().decode(encoded).length <= 8_192);
        var restored = AnswerExecutionTrace.decode(encoded);
        assertNotNull(restored);
        assertEquals(trace.facts(), restored.facts());
    }

    @Test
    void rejectsUnboundedAndMistypedValuesAndKeepsObservedFalseAndZero() {
        Map<String, Object> raw = Map.ofEntries(
                Map.entry("embed.apiLane.attempts", 0),
                Map.entry("embed.apiLane.fallbackUsed", false),
                Map.entry("embed.apiLane.fallbackCategory", true),
                Map.entry("embed.apiLane.fallbackReason", "x".repeat(65)),
                Map.entry("embed.apiLane.servingProvider", "https://example.invalid/private"),
                Map.entry("embed.apiLane.fallbackEntryMs", -1),
                Map.entry("rerank.api.attempted", "false"),
                Map.entry("rerank.api.httpStatus", 600),
                Map.entry("rerank.api.elapsedMs", 1_000_000_001L),
                Map.entry("rerank.cutoff.dropped", "7"),
                Map.entry("chat.citableAlias.initialPromotionReason", "unverified_reason"),
                Map.entry("chat.citableAlias.lastSkipReason", "https://example.invalid/private"),
                Map.entry("chat.citableAlias.lastOutcome", "unverified_outcome"),
                Map.entry("chat.citableAlias.attempted", "true"),
                Map.entry("chat.citableAlias.repromotions", -1),
                Map.entry("chat.citableAlias.aliasHash", "raw_alias_not_public"),
                Map.entry("rag.evidence.appendix.dedupedCount", false),
                Map.entry("rerank.api.unlisted", true));
        var trace = AnswerExecutionTrace.capture(raw, null, false, 5L);

        assertEquals(0L, trace.facts().get("embed.apiLane.attempts"));
        assertEquals(false, trace.facts().get("embed.apiLane.fallbackUsed"));
        raw.keySet().stream()
                .filter(key -> !key.equals("embed.apiLane.attempts") && !key.equals("embed.apiLane.fallbackUsed"))
                .forEach(key -> assertFalse(trace.facts().containsKey(key), key));
    }
}
