package com.example.lms.service.rag;

import com.example.lms.domain.enums.RerankSourceCredibility;
import com.example.lms.search.TraceStore;
import com.example.lms.service.guard.GuardContext;
import com.example.lms.service.guard.GuardContextHolder;
import com.example.lms.service.rag.auth.AuthorityScorer;
import com.example.lms.service.rag.energy.ContradictionScorer;
import com.example.lms.service.rag.handler.OrchestrationGate;
import com.example.lms.service.rag.overdrive.OverdriveGuard;
import com.nova.protocol.fusion.BodeClamp;
import dev.langchain4j.data.document.Metadata;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.rag.content.Content;
import dev.langchain4j.rag.query.Query;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.mockito.Mockito;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.concurrent.atomic.AtomicInteger;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.when;

class ConditionalGuardAndSelfAskTest {

    @Test
    void lateBaseLookupIsNotAnExecutedExpansion() {
        var budget = SelfAskSearchBudget.beginRequest(com.example.lms.domain.enums.ExecutionMode.SELF_ASK);
        assertTrue(budget.tryDistinctExpansion("base", "extra"));
        assertTrue(SelfAskSearchBudget.tryReserveHttp(TraceStore.context(), "base"));
        assertEquals("AUTO", TraceStore.get("executionMode.effective"));
        assertEquals(false, TraceStore.get("executionMode.expanded"));
        assertTrue(SelfAskSearchBudget.tryReserveHttp(TraceStore.context(), "extra"));
        assertEquals("SELF_ASK", TraceStore.get("executionMode.effective"));
    }

    @Test
    void additionalModeRequiresExecutionNotMerelyAdmission() {
        var budget = SelfAskSearchBudget.beginRequest(com.example.lms.domain.enums.ExecutionMode.SELF_ASK);
        assertTrue(budget.tryQuery("base"));
        assertTrue(budget.tryDistinctExpansion("base", "extra"));
        assertTrue(SelfAskSearchBudget.tryQueryAlias("extra", "extra normalized"));
        assertEquals(2, TraceStore.get("executionMode.queryCount"));
        assertEquals("AUTO", TraceStore.get("executionMode.effective"));
        assertEquals(false, TraceStore.get("executionMode.expanded"));
        assertTrue(SelfAskSearchBudget.tryReserveHttp(TraceStore.context(), "base"));
        assertEquals("AUTO", TraceStore.get("executionMode.effective"));
        assertTrue(SelfAskSearchBudget.tryReserveHttp(TraceStore.context(), "extra normalized"));
        assertEquals("SELF_ASK", TraceStore.get("executionMode.effective"));
        assertEquals(true, TraceStore.get("executionMode.expanded"));
        assertEquals(2, TraceStore.get("executionMode.httpAttempts"));
    }

    @AfterEach
    void tearDown() {
        GuardContextHolder.clear();
        TraceStore.clear();
    }

    @Test
    void nativeCompletionAndFailedExpansionRemainDistinctAcrossTraceRestore() {
        var budget = SelfAskSearchBudget.beginRequest(com.example.lms.domain.enums.ExecutionMode.SELF_ASK);
        assertTrue(budget.tryDistinctExpansion("base", "extra"));
        String extra = SelfAskSearchBudget.queryHash("extra");
        budget.observeNativeLookup("unrelated", extra);
        assertEquals(false, TraceStore.get("executionMode.expanded"));
        budget.observeNativeLookup("extra", SelfAskSearchBudget.queryHash(" BASE "));
        assertEquals(false, TraceStore.get("executionMode.expanded"));
        budget.observeNativeLookup("extra", extra);
        assertEquals("SELF_ASK", TraceStore.get("executionMode.effective"));
        budget.fallbackToMatchedPrefetch();
        SelfAskSearchBudget.restore(budget);
        assertEquals("AUTO", TraceStore.get("executionMode.effective"));
        assertEquals("SELF_ASK", TraceStore.get("executionMode.requested"));
        assertEquals(true, TraceStore.get("executionMode.expanded"));
        assertEquals(0, TraceStore.get("executionMode.httpAttempts"));
    }

    private static AuthorityScorer mockAuthority(double decay, List<String> seenUrls) {
        AuthorityScorer authority = Mockito.mock(AuthorityScorer.class);
        when(authority.getSourceCredibility(anyString())).thenAnswer(inv -> {
            if (seenUrls != null) {
                seenUrls.add(inv.getArgument(0, String.class));
            }
            return RerankSourceCredibility.OFFICIAL;
        });
        when(authority.decayFor(any())).thenReturn(decay);
        return authority;
    }

    @Test
    void overdriveGuardShortCircuitsTrustedLocalPoolAndRejectsUntrustedIndexOnlyMetadata() {
        TraceStore.clear();
        AtomicInteger contradictionCalls = new AtomicInteger(0);
        AuthorityScorer authority = mockAuthority(0.90d, null);
        ContradictionScorer countingContradiction = new ContradictionScorer() {
            @Override
            public double score(String a, String b) {
                contradictionCalls.incrementAndGet();
                return 0.95d;
            }
        };
        OverdriveGuard guard = new OverdriveGuard(authority, countingContradiction);

        List<Content> trustedLocalDocs = List.of(
                localContent("doc-1", "Spring Boot graceful shutdown preserves active requests."),
                localContent("doc-2", "H2 file database persists chat sessions cleanly."),
                localContent("doc-3", "Caddy gateway terminates TLS without restart."),
                localContent("doc-4", "Ollama embedding endpoint listens on 11435.")
        );

        boolean activated = guard.shouldActivate("graceful shutdown policy", trustedLocalDocs);
        assertFalse(activated);
        assertEquals(0, contradictionCalls.get());
        assertEquals("unreachable_threshold", TraceStore.get("overdrive.contradictionSkipped"));
        assertEquals(Boolean.FALSE, TraceStore.get("overdrive.contradictionEvaluated"));
        assertEquals(Boolean.FALSE, TraceStore.get("overdrive.trigger.lowAuth"));

        // Counterexample: indexName="external-cache" without trusted/source_type=local must NOT be trusted
        TraceStore.clear();
        Content untrustedCache = Content.from(TextSegment.from(
                "Cached external snippet without provenance",
                Metadata.from(Map.of("indexName", "external-cache"))
        ));
        assertFalse(guard.shouldActivate("cache lookup", List.of(untrustedCache, untrustedCache, untrustedCache, untrustedCache)));
        assertEquals(Boolean.TRUE, TraceStore.get("overdrive.trigger.lowAuth"));
        assertEquals(0.25d, (Double) TraceStore.get("overdrive.authorityMean"), 1.0e-4d);
    }

    @Test
    void overdriveGuardPrefersMetadataUrlAndHandlesAlreadyActivatedBoundaryAndClampedContradiction() {
        TraceStore.clear();
        List<String> seenUrls = new ArrayList<>();
        AtomicInteger contradictionCalls = new AtomicInteger(0);
        AuthorityScorer authority = mockAuthority(0.10d, seenUrls);
        ContradictionScorer oversizedContradiction = new ContradictionScorer() {
            @Override
            public double score(String a, String b) {
                contradictionCalls.incrementAndGet();
                return 1.50d; // Intentionally > 1.0 to verify [0, 1] clamping
            }
        };
        OverdriveGuard guard = new OverdriveGuard(authority, oversizedContradiction);

        // Metadata URL must take precedence over body-cited URL (1 doc, decay=0.10 => baseScore=0.6205 >= 0.55)
        Content docWithBothUrls = Content.from(TextSegment.from(
                "Body cites https://untrusted-forum.example.org/thread/1 for comparison.",
                Metadata.from(Map.of("url", "https://docs.spring.io/spring-boot/reference"))
        ));
        assertTrue(guard.shouldActivate("spring boot", List.of(docWithBothUrls)));
        assertEquals(List.of("https://docs.spring.io/spring-boot/reference"), seenUrls);
        assertEquals("insufficient_candidates", TraceStore.get("overdrive.contradictionSkipped"));

        // Multi-candidate already_activated (2 low-auth docs + zeroResults => score > 0.55 before contradiction)
        TraceStore.clear();
        TraceStore.put("web.naver.zeroResults", true);
        assertTrue(guard.shouldActivate("sparse low auth", List.of(docWithBothUrls, docWithBothUrls)));
        assertEquals(0, contradictionCalls.get());
        assertEquals("already_activated", TraceStore.get("overdrive.contradictionSkipped"));

        // Boundary 1: 3 low-auth docs (baseScore ~0.3705 in [0.35, 0.55)) evaluates contradiction and clamps 1.5 -> 1.0 (+0.20)
        TraceStore.clear();
        assertTrue(guard.shouldActivate("borderline pool", List.of(docWithBothUrls, docWithBothUrls, docWithBothUrls)));
        assertTrue(contradictionCalls.get() > 0);
        assertEquals("none", TraceStore.get("overdrive.contradictionSkipped"));
        assertEquals(Boolean.TRUE, TraceStore.get("overdrive.contradictionEvaluated"));
        assertEquals(1.0d, (Double) TraceStore.get("overdrive.trigger.contradictionScore"), 1.0e-4d);

        // Boundary 2: near-boundary baseScore ~0.3482 (2 docs, decay=0.37 => 0.25 + 0.0982 = 0.3482 < 0.35)
        // Unforced skips as unreachable_threshold; forced with ContradictionScorer=1.50 clamps to +0.20 => 0.5482 < 0.55 (still false!)
        AuthorityScorer nearBoundaryAuth = mockAuthority(0.37d, null);
        OverdriveGuard nearGuard = new OverdriveGuard(nearBoundaryAuth, oversizedContradiction);
        TraceStore.clear();
        contradictionCalls.set(0);
        List<Content> twoNearDocs = List.of(docWithBothUrls, docWithBothUrls);
        assertFalse(nearGuard.shouldActivate("near boundary unforced", twoNearDocs));
        assertEquals(0, contradictionCalls.get());
        assertEquals("unreachable_threshold", TraceStore.get("overdrive.contradictionSkipped"));

        TraceStore.clear();
        GuardContext forcedCtx = new GuardContext();
        forcedCtx.putPlanOverride("overdrive.forceContradictionTrace", true);
        GuardContextHolder.set(forcedCtx);
        assertFalse(nearGuard.shouldActivate("near boundary forced invariance", twoNearDocs));
        assertEquals(1, contradictionCalls.get());
        assertEquals("none", TraceStore.get("overdrive.contradictionSkipped"));
        assertEquals(1.0d, (Double) TraceStore.get("overdrive.trigger.contradictionScore"), 1.0e-4d);

        // Counterexample: forced contradiction trace with <2 candidates executes 0 pairs => contradictionEvaluated MUST remain false
        TraceStore.clear();
        contradictionCalls.set(0);
        assertFalse(nearGuard.shouldActivate("single doc forced", List.of(docWithBothUrls)));
        assertEquals(0, contradictionCalls.get());
        assertEquals(Boolean.FALSE, TraceStore.get("overdrive.contradictionEvaluated"));
        assertEquals("insufficient_candidates", TraceStore.get("overdrive.contradictionSkipped"));
    }

    @Test
    void orchestrationGatePrioritizesConflictAndSafetyRailsCorrectly() {
        OrchestrationGate gate = new OrchestrationGate(null);

        Query simpleClear = QueryUtils.buildQuery("안녕", Map.of("complexity", "SIMPLE"));
        assertFalse(gate.allowSelfAsk(simpleClear));

        Query explicitNoNeed = QueryUtils.buildQuery("단순 조회", Map.of("selfAskNeeded", false));
        assertFalse(gate.allowSelfAsk(explicitNoNeed));

        // Counterexample: SIMPLE + contradiction=true + selfAskNeeded=false MUST still allow Self-Ask
        Query simpleConflictWithNoNeed = QueryUtils.buildQuery("버전 상충 확인",
                Map.of("complexity", "SIMPLE", "contradiction", true, "selfAskNeeded", false));
        assertTrue(gate.allowSelfAsk(simpleConflictWithNoNeed));

        Query simpleForced = QueryUtils.buildQuery("강제 검증",
                Map.of("complexity", "SIMPLE", "selfAskNeeded", false, "forceSelfAsk", true));
        assertTrue(gate.allowSelfAsk(simpleForced));

        // Safety rails must still override forceSelfAsk=true
        Query forcedButDisabled = QueryUtils.buildQuery("강제지만 비활성",
                Map.of("forceSelfAsk", true, "enableSelfAsk", false));
        assertFalse(gate.allowSelfAsk(forcedButDisabled));

        Query forcedButNoWeb = QueryUtils.buildQuery("강제지만 웹차단",
                Map.of("forceSelfAsk", true, "allowWeb", false));
        assertFalse(gate.allowSelfAsk(forcedButNoWeb));

        Query defaultComplex = QueryUtils.buildQuery("복합 아키텍처 교차검증", Map.of("complexity", "COMPLEX"));
        assertTrue(gate.allowSelfAsk(defaultComplex));
    }

    @Test
    void bodeClampApplyConditionalPreservesDeadbandBoundaryAndUpdatesBypassedOnNaN() {
        TraceStore.clear();
        double exactBoundary = BodeClamp.applyConditional(0.05d, 4.0d, 0.05d, "test.clamp");
        assertEquals(0.05d, exactBoundary, 1.0e-9d);
        assertEquals(Boolean.TRUE, TraceStore.get("test.clamp.bodeClamp.bypassed"));

        double outlier = BodeClamp.applyConditional(0.80d, 4.0d, 0.05d, "test.clamp");
        assertTrue(outlier < 0.80d && outlier > 0.0d);
        assertEquals(Boolean.FALSE, TraceStore.get("test.clamp.bodeClamp.bypassed"));
        assertEquals(outlier, (Double) TraceStore.get("test.clamp.bodeClamp.result"), 1.0e-9d);

        // Counterexample: subsequent NaN on the same prefix must overwrite bypassed=false -> true
        double nanVal = BodeClamp.applyConditional(Double.NaN, 4.0d, 0.05d, "test.clamp");
        assertEquals(0.0d, nanVal, 1.0e-9d);
        assertEquals(Boolean.TRUE, TraceStore.get("test.clamp.bodeClamp.bypassed"));
    }

    private static Content localContent(String id, String body) {
        Metadata md = Metadata.from(Map.of("indexName", "demo1-docs", "doc_id", id, "source_type", "local"));
        return Content.from(TextSegment.from(body, md));
    }
}
