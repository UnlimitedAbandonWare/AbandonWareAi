package com.example.lms.service;

import ai.abandonware.nova.orch.adapters.NovaAnalyzeWebSearchRetriever;
import com.example.lms.domain.enums.ExecutionMode;
import com.example.lms.search.TraceStore;
import com.example.lms.search.policy.SearchPolicyEngine;
import com.example.lms.search.provider.WebSearchProvider;
import com.example.lms.service.rag.QueryUtils;
import com.example.lms.service.rag.pre.QueryContextPreprocessor;
import com.example.lms.service.routing.plan.RoutingPlanService;
import org.apache.lucene.analysis.Analyzer;
import com.example.lms.dto.ChatRequestDto;
import com.example.lms.dto.RagEvidenceMetadata;
import com.example.lms.gptsearch.decision.DynamicRagRoutePolicy.DynamicRagRoute;
import com.example.lms.gptsearch.dto.SearchMode;
import com.example.lms.rag.model.QueryDomain;
import com.example.lms.service.chat.ChatRunExecutionContext;
import com.example.lms.service.chat.ChatRunRegistry.PriorWebEvidence;
import com.example.lms.service.rag.RagEvidenceAttributionService;
import com.example.lms.util.HashUtil;
import dev.langchain4j.data.document.Metadata;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.rag.content.Content;
import java.util.List;
import java.util.Map;
import java.util.concurrent.Executors;
import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

class ChatWorkflowDynamicRagRoutingTest {
    @Test
    void reusesOnlyMatchingPreparedPrefetchAndPreservesTheLocator() {
        String query = "synthetic sensor comparison";
        var metadata = Map.<String, Object>of(
                "prefetch.web.query", query, "web.chatWorkflowPreparedQueryHash", HashUtil.sha256(query),
                "prefetch.web.snippets", List.of("<a href=\"https://example.org/spec\">Sensor specifications</a>"));
        var docs = ChatWebRetrievalStep.matchingPrefetchedWebContents(metadata, query, 3);
        assertEquals(1, docs.size());
        assertEquals("https://example.org/spec", RagEvidenceAttributionService.publicContentSourceUrl(docs.get(0)));
        assertTrue(ChatWebRetrievalStep.matchingPrefetchedWebContents(metadata, query + " site:example.net", 3).isEmpty());
    }

    @Test
    void novaDoesNotReplanAnExactPreparedBranch() {
        String first = "sensor operating limits";
        String second = "sensor calibration limits";
        var planner = mock(RoutingPlanService.class);
        var preprocessor = mock(QueryContextPreprocessor.class);
        var executor = Executors.newSingleThreadExecutor();
        try {
            var retriever = new NovaAnalyzeWebSearchRetriever(mock(Analyzer.class), mock(WebSearchProvider.class),
                    preprocessor, planner, new SearchPolicyEngine(), executor, null);
            retriever.retrieve(QueryUtils.buildQuery(second, Map.of(
                    "web.chatWorkflowPreparedQueryHash", HashUtil.sha256(first),
                    "web.chatWorkflowPreparedQueryHashes", List.of(HashUtil.sha256(first), HashUtil.sha256(second)))));
            assertEquals(Boolean.TRUE, TraceStore.get("chat.search.queryPlanReused"));
            verifyNoInteractions(planner, preprocessor);
        } finally {
            executor.shutdownNow();
            TraceStore.clear();
        }
    }

    @Test
    void singleAttributedPriorPassageRequiresRelevantAttributeAndExactRun() {
        var request = attributeRequest("아까 검색한 모델의 배터리 용량은?");
        var stale = attributeRequest("아까 검색한 모델의 배터리 용량, 지금도 맞아?");
        var passage = Content.from(TextSegment.from("Battery capacity: 4400 mAh",
                Metadata.from(Map.of("url", "https://example.org/spec"))));
        var unrelated = Content.from(TextSegment.from("Available in blue",
                Metadata.from(Map.of("url", "https://example.org/spec"))));
        var retained = List.of(passage);
        var captured = ChatWorkflow.priorWebEvidenceSupplier(retained);
        assertTrue(ChatWorkflow.hasReusablePriorWebEvidence(retained, request));
        assertTrue(ChatWorkflow.useDynamicDirectAnswer(DynamicRagRoute.DIRECT_ANSWER, true, false, request));
        assertFalse(ChatWorkflow.useDynamicDirectAnswer(DynamicRagRoute.DIRECT_ANSWER, true, true, request));
        assertFalse(ChatWorkflow.hasReusablePriorWebEvidence(List.of(unrelated), request));
        assertFalse(ChatWorkflow.hasReusablePriorWebEvidence(retained, stale));
        assertEquals(PriorWebEvidence.EMPTY, ChatWorkflow.resolvePriorWebEvidence(request, null, captured));

        var owner = AttachmentOwnerIdentity.forActor("dynamic-routing-fixture", null);
        request.bindVerifiedRequestOwner(owner);
        var run = mock(ChatRunExecutionContext.class);
        assertEquals(PriorWebEvidence.EMPTY, ChatWorkflow.resolvePriorWebEvidence(request, run, captured));
        when(run.belongsToSession(37L)).thenReturn(true);
        var owned = new PriorWebEvidence(retained, 19L);
        when(run.priorWebEvidenceSnapshot(owner.hash())).thenReturn(owned, PriorWebEvidence.EMPTY);
        assertEquals(owned, ChatWorkflow.resolvePriorWebEvidence(request, run, captured));
        assertEquals(PriorWebEvidence.EMPTY, ChatWorkflow.resolvePriorWebEvidence(request, run, captured));
    }

    @Test
    void releasesGroundedDraftWithCitationsAndWithoutKnowledgeWrites() {
        var citation = source();
        var evidence = List.of(citation);
        var promotion = new RagEvidenceAttributionService.PromotionResult(
                RagEvidenceAttributionService.PromotionStatus.PROMOTED,
                RagEvidenceAttributionService.PromotionReason.PROMOTED, evidence, 1, 1, 0, 0, 0, 0);
        var attribution = new RagEvidenceAttributionService(null, null, null);
        var insufficient = new ChatWorkflow.FinalVerificationReleaseDecision("Scope guidance", "UNVERIFIED",
                "verification_insufficient_guidance", true, false, false);
        var hold = new ChatWorkflow.FinalVerificationReleaseDecision("Claim binding unresolved", "HOLD",
                "claim_source_binding_unresolved", false, false, false);
        String draft = "The sensor measures humidity using a capacitive element that changes with moisture.";
        String question = "How does the sensor work?";
        try {
            for (var base : List.of(insufficient, hold)) {
                var release = ChatWorkflow.applyGroundedWebUnverifiedRelease(base, draft, "ALL_ROUNDER",
                        QueryDomain.GENERAL, question, promotion, evidence, attribution);
                assertEquals("grounded_web_unverified_release", release.reasonCode());
                assertEquals("UNVERIFIED", release.releaseStatus());
                assertTrue(release.releaseAllowed());
                assertFalse(release.knowledgeWriteAllowed());
                assertTrue(release.content().startsWith(draft));
                assertTrue(release.content().contains(citation.source()));
                assertEquals(evidence, release.releasedEvidence());
                for (String mode : List.of("FACT", "STRICT")) {
                    assertSame(base, ChatWorkflow.applyGroundedWebUnverifiedRelease(base, draft, mode,
                            QueryDomain.GENERAL, question, promotion, evidence, attribution));
                }
                assertSame(base, ChatWorkflow.applyGroundedWebUnverifiedRelease(base, draft, "ALL_ROUNDER",
                        QueryDomain.SENSITIVE, question, promotion, evidence, attribution));
                assertSame(base, ChatWorkflow.applyGroundedWebUnverifiedRelease(base, draft, "ALL_ROUNDER",
                        QueryDomain.GENERAL, question, promotion, List.of(), attribution));
            }
        } finally {
            TraceStore.clear();
        }
    }

    @Test
    void codexRescueKeepsLegacyFailureVisibleAlongsideTheReleasedAnswer() {
        var release = new ChatWorkflow.FinalVerificationReleaseDecision("Answer", "UNVERIFIED",
                "grounded_web_unverified_release", true, false, false);
        var citation = source();
        var web = Content.from(TextSegment.from("Sensor manual",
                Metadata.from(Map.of("url", citation.source(), "provider", "codex_auth"))));
        try {
            TraceStore.put("web.codex.runs", List.of(Map.of("outcome", "ok", "nativeMode", "live",
                    "nativeSearchCompleted", true, "resultCount", 1, "contributionCount", 1)));
            TraceStore.put("chat.subsystem.legacyWebState", "EXECUTION_FAILED");
            TraceStore.put("web.codex.rescuedLegacyFailure", true);
            TraceStore.put("rag.dynamic.kgActivated", true);
            ChatWorkflow.recordAnswerSubsystemStates(true, false, List.of(), List.of(), List.of(web),
                    true, List.of(citation), release, false, false, true);
            assertEquals("VERIFIED_OK", TraceStore.get("chat.subsystem.codexWebState"));
            assertEquals("EXECUTION_FAILED", TraceStore.get("chat.subsystem.legacyWebState"));
            assertEquals("SKIPPED_BY_POLICY", TraceStore.get("chat.subsystem.vectorRagState"));
            assertEquals("EXECUTED_NO_EVIDENCE", TraceStore.get("chat.subsystem.graphRagState"));
            assertEquals("VERIFIED_OK", TraceStore.get("chat.subsystem.agentOrchState"));
            assertEquals("PARTIAL_WITH_RESIDUAL_FAILURE", TraceStore.get("chat.subsystem.overallState"));
            assertEquals("CODEX_WEB", TraceStore.get("rag.attribution.contributingLanes"));
            assertEquals(true, TraceStore.get("web.codex.searchCallObserved"));
        } finally {
            TraceStore.clear();
        }
    }

    @Test
    void novaTimeoutFallbackAndTerminalAuthFailureRemainDistinct() {
        var release = new ChatWorkflow.FinalVerificationReleaseDecision("Answer", "APPROVE",
                "verification_passed", true, false, true);
        try {
            TraceStore.put("chat.subsystem.legacyWebState", "VERIFIED_OK");
            TraceStore.put("chat.subsystem.novaAnalyzeTimedOut", true);
            ChatWorkflow.recordAnswerSubsystemStates(true, false, List.of(), List.of(), List.of(),
                    true, List.of(), release, false, true, true);
            assertEquals("PARTIAL_WITH_RESIDUAL_FAILURE", TraceStore.get("chat.subsystem.overallState"));

            TraceStore.clear();
            ChatWorkflow.recordAnswerSubsystemStates(false, false, List.of(), List.of(), List.of(),
                    false, List.of(), release, false, true, false);
            assertEquals("RECOVERED_BY_FALLBACK", TraceStore.get("chat.subsystem.overallState"));

            TraceStore.clear();
            TraceStore.put("tool.invoke.receipts", List.of(Map.of("status", "FAIL", "reason", "rate_limit")));
            var blocked = new ChatWorkflow.FinalVerificationReleaseDecision("Unavailable", "HOLD",
                    "claim_source_binding_unresolved", false, false, false);
            ChatWorkflow.recordAnswerSubsystemStates(false, false, List.of(), List.of(), List.of(),
                    false, List.of(), blocked, true, false, false);
            assertEquals("AUTH_OR_QUOTA_LIMITED", TraceStore.get("chat.subsystem.agentOrchState"));
            assertEquals("AUTH_OR_QUOTA_LIMITED", TraceStore.get("chat.subsystem.overallState"));
            assertNull(TraceStore.get("rag.attribution.contributingLanes"));
        } finally {
            TraceStore.clear();
        }
    }

    private static RagEvidenceMetadata source() {
        return new RagEvidenceMetadata("W1", "WEB", "Sensor manual",
                "https://example.org/spec", null, null, null, 1, null, null);
    }

    private static ChatRequestDto attributeRequest(String query) {
        return ChatRequestDto.builder().message(query).sessionId(37L).searchMode(SearchMode.AUTO)
                .executionMode(ExecutionMode.AUTO).useWebSearch(true).build();
    }
}
