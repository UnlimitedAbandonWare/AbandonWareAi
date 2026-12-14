package com.example.lms.service;

import com.example.lms.dto.AnswerExecutionTrace;
import com.example.lms.dto.ChatRequestDto;
import com.example.lms.dto.RagEvidenceMetadata;
import com.example.lms.gptsearch.decision.DynamicRagRoutePolicy.DynamicRagRoute;
import com.example.lms.gptsearch.decision.SearchDecisionService;
import com.example.lms.gptsearch.dto.SearchMode;
import com.example.lms.llm.ChatGptOAuthRegistration;
import com.example.lms.search.TraceStore;
import com.example.lms.search.provider.CodexWebSearchService;
import com.example.lms.search.provider.ExaWebSearchService;
import com.example.lms.search.provider.HybridWebSearchProvider;
import com.example.lms.service.guard.GuardContext;
import com.example.lms.service.guard.GuardContextHolder;
import com.example.lms.service.rag.RagEvidenceAttributionService;
import com.example.lms.service.web.BraveSearchResult;
import com.example.lms.service.web.BraveSearchService;
import dev.langchain4j.data.document.Metadata;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.rag.content.Content;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;

import java.time.Duration;
import java.util.List;
import java.util.Map;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyInt;
import static org.mockito.ArgumentMatchers.anyLong;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;

/**
 * Six-mode comparative matrix verifying User Section 6 isolation, non-masking subsystem states,
 * and coexistence of Dynamic RAG, Vector RAG, Graph RAG, legacy web search, and Codex live search.
 */
class ChatSixWayOrchestrationComparisonTest {

    private NaverSearchService naver;
    private BraveSearchService brave;
    private ExaWebSearchService exa;
    private CodexWebSearchService codex;
    private HybridWebSearchProvider webProvider;
    private SearchDecisionService decisions;
    private RagEvidenceAttributionService attribution;

    @BeforeEach
    void setUp() {
        naver = mock(NaverSearchService.class);
        brave = mock(BraveSearchService.class);
        exa = mock(ExaWebSearchService.class);
        codex = mock(CodexWebSearchService.class);
        webProvider = new HybridWebSearchProvider(naver, brave);
        ReflectionTestUtils.setField(webProvider, "exaWebSearchService", exa);
        ReflectionTestUtils.setField(webProvider, "codexWebSearchService", codex);
        decisions = new SearchDecisionService();
        attribution = new RagEvidenceAttributionService(null, null, null);
        when(naver.isEnabled()).thenReturn(true);
        when(brave.isEnabled()).thenReturn(true);
    }

    @AfterEach
    void cleanUp() {
        GuardContextHolder.clear();
        TraceStore.clear();
    }

    @Test
    void mode1LegacyOrchestrationOnlyKeepsCodexSkippedByPolicy() {
        TraceStore.putInternal("web.publicLight", true);
        TraceStore.putInternal("web.codex.control", "off");
        var naverTrace = new NaverSearchService.SearchTrace();
        naverTrace.outcomeClass = "NONE";
        String legacySnippet = "Title: 헤비 소개\n헤비 개요 설명 자료\nURL: https://example.org/hebi-legacy";
        when(naver.searchWithTraceSync(eq("헤비 소개"), anyInt(), any(Duration.class)))
                .thenReturn(new NaverSearchService.SearchResult(List.of(legacySnippet), naverTrace));
        when(brave.searchWithMeta(anyString(), anyInt()))
                .thenReturn(BraveSearchResult.ok(List.of(), 0));
        when(exa.search(anyString(), anyInt(), eq(false), anyLong()))
                .thenReturn(new ExaWebSearchService.SearchResult(List.of(), "TRUE_ZERO", 200, 0, true, false));

        var decision = decisions.decide("헤비가 뭐야?", SearchMode.AUTO, null, 5);
        assertThat(decision.route()).isEqualTo(DynamicRagRoute.LITE_RAG);

        var snippets = webProvider.searchWithTrace("헤비 소개", 4).snippets();
        assertThat(snippets).containsExactly(legacySnippet);

        var release = new ChatWorkflow.FinalVerificationReleaseDecision("헤비 설명", "UNVERIFIED",
                "grounded_web_unverified_release", true, false, false);
        var evidence = List.of(new RagEvidenceMetadata("W1", "WEB", "헤비 개요",
                "https://example.org/hebi-legacy", null, null, null, 1, null, null));
        var webDocs = List.of(Content.from(TextSegment.from("헤비 설명 자료",
                Metadata.from(Map.of("url", "https://example.org/hebi-legacy")))));
        ChatWorkflow.recordAnswerSubsystemStates(true, false, List.of(), List.of(), webDocs,
                true, evidence, release, false, false, true);

        var trace = AnswerExecutionTrace.capture(TraceStore.context(), "chatgpt-oauth:gpt-6.2-sol", true, 50L);
        assertThat(trace.facts())
                .containsEntry("web.codex.control", "off")
                .containsEntry("chat.subsystem.codexWebState", "SKIPPED_BY_POLICY")
                .containsEntry("chat.subsystem.legacyWebState", "VERIFIED_OK")
                .containsEntry("chat.subsystem.overallState", "VERIFIED_OK")
                .containsEntry("rag.attribution.contributingLanes", "LEGACY_WEB");
    }

    @Test
    void mode2LegacyOrchestrationPlusCodexWebSearchCombinesAndPreservesDraft() {
        TraceStore.putInternal("web.publicLight", true);
        TraceStore.putInternal("web.codex.control", "live");
        var naverTrace = new NaverSearchService.SearchTrace();
        naverTrace.outcomeClass = "NONE";
        String legacySnippet = "Title: 헤비\n헤비 개요 설명 자료\nURL: https://example.org/hebi-legacy";
        String codexSnippet = "Title: Hebi Guide\n헤비 버튜버/아티스트 활동 정보\nURL: https://example.net/hebi-live";
        when(naver.searchWithTraceSync(anyString(), anyInt(), any(Duration.class)))
                .thenReturn(new NaverSearchService.SearchResult(List.of(legacySnippet), naverTrace));
        when(brave.searchWithMeta(anyString(), anyInt()))
                .thenReturn(BraveSearchResult.ok(List.of(), 0));
        when(exa.search(anyString(), anyInt(), eq(false), anyLong()))
                .thenReturn(new ExaWebSearchService.SearchResult(List.of(), "TRUE_ZERO", 200, 0, true, false));
        long deadline = System.nanoTime() + java.util.concurrent.TimeUnit.SECONDS.toNanos(15);
        when(codex.deadline(anyString())).thenReturn(deadline);
        when(codex.search(anyString(), any(), anyInt(), eq(deadline), eq(true)))
                .thenReturn(CodexWebSearchService.Attempt.liveResultForVerification(codexSnippet));

        var bounded = webProvider.searchWithTrace("헤비 소개", 4);
        assertThat(bounded.snippets()).containsExactly(legacySnippet, codexSnippet);

        var legacyCitation = new RagEvidenceMetadata("W1", "WEB", "헤비 개요",
                "https://example.org/hebi-legacy", null, null, null, 1, null, null);
        var codexCitation = new RagEvidenceMetadata("W2", "WEB", "Hebi Guide",
                "https://example.net/hebi-live", null, null, null, 2, null, null);
        var evidence = List.of(legacyCitation, codexCitation);
        var promotion = new RagEvidenceAttributionService.PromotionResult(
                RagEvidenceAttributionService.PromotionStatus.PROMOTED,
                RagEvidenceAttributionService.PromotionReason.PROMOTED, evidence, 2, 2, 0, 0, 0, 0);
        var insufficient = new ChatWorkflow.FinalVerificationReleaseDecision("insufficient", "UNVERIFIED",
                "verification_insufficient_guidance", true, false, false);
        var released = ChatWorkflow.applyGroundedWebUnverifiedRelease(insufficient,
                "헤비는 여러 맥락에서 버튜버/아티스트 또는 팀 포트리스2 병과 등을 가리킵니다 [W1] [W2].",
                "ALL_ROUNDER", com.example.lms.rag.model.QueryDomain.GENERAL, "헤비가 뭐야?",
                promotion, evidence, attribution);
        assertThat(released.releaseAllowed()).isTrue();
        assertThat(released.reasonCode()).isEqualTo("grounded_web_unverified_release");
        assertThat(released.content()).contains("버튜버/아티스트");

        var webDocs = List.of(
                Content.from(TextSegment.from(bounded.snippets().get(0),
                        Metadata.from(Map.of("url", legacyCitation.source())))),
                Content.from(TextSegment.from(bounded.snippets().get(1),
                        Metadata.from(Map.of("url", codexCitation.source())))));
        ChatWorkflow.recordAnswerSubsystemStates(true, true, List.of(), List.of(), webDocs,
                true, evidence, released, false, false, true);

        var trace = AnswerExecutionTrace.capture(TraceStore.context(), "chatgpt-oauth:gpt-6.2-sol", true, 80L);
        assertThat(trace.facts())
                .containsEntry("chat.subsystem.codexWebState", "VERIFIED_OK")
                .containsEntry("chat.subsystem.legacyWebState", "VERIFIED_OK")
                .containsEntry("chat.subsystem.overallState", "VERIFIED_OK")
                .containsEntry("web.codex.searchCallObserved", true)
                .containsEntry("rag.attribution.contributingLanes", "LEGACY_WEB,CODEX_WEB");
    }

    @Test
    void mode3DirectCodexOnlySkipsLegacyProvidersCleanly() {
        TraceStore.putInternal("web.publicLight", true);
        TraceStore.putInternal("web.codex.control", "only");

        var registration = mock(ChatGptOAuthRegistration.class);
        when(registration.isChatOAuthSearchAdmitted("owner")).thenReturn(true);
        assertThat(registration.isChatOAuthSearchAdmitted("owner")).isTrue();

        var guard = GuardContext.defaultContext();
        guard.setUserQuery("헤비가 뭐야?");
        GuardContextHolder.set(guard);

        String codexSnippet = "Title: Hebi Direct\n버튜버 헤비 정보\nURL: https://example.net/hebi-only";
        long deadline = System.nanoTime() + java.util.concurrent.TimeUnit.SECONDS.toNanos(15);
        when(codex.deadline(anyString())).thenReturn(deadline);
        when(codex.search(eq("헤비가 뭐야?"), any(), anyInt(), eq(deadline), eq(true)))
                .thenReturn(CodexWebSearchService.Attempt.liveResultForVerification(codexSnippet));

        var bounded = webProvider.searchWithTrace("헤비 소개", 3);
        assertThat(bounded.snippets()).containsExactly(codexSnippet);
        verifyNoInteractions(naver, brave, exa);
        assertThat(TraceStore.get("chat.subsystem.legacyWebState")).isEqualTo("SKIPPED_BY_POLICY");
        assertThat(TraceStore.get("chat.subsystem.codexWebState")).isEqualTo("VERIFIED_OK");

        var citation = new RagEvidenceMetadata("W1", "WEB", "Hebi Direct",
                "https://example.net/hebi-only", null, null, null, 1, null, null);
        var webDoc = Content.from(TextSegment.from("버튜버 헤비 정보",
                Metadata.from(Map.of("url", citation.source()))));
        var release = new ChatWorkflow.FinalVerificationReleaseDecision("헤비 설명 [W1]", "UNVERIFIED",
                "grounded_web_unverified_release", true, false, false);
        ChatWorkflow.recordAnswerSubsystemStates(true, false, List.of(), List.of(), List.of(webDoc),
                true, List.of(citation), release, false, false, true);

        var trace = AnswerExecutionTrace.capture(TraceStore.context(), "chatgpt-oauth:gpt-6.2-sol", true, 70L);
        assertThat(trace.facts())
                .containsEntry("chat.subsystem.legacyWebState", "SKIPPED_BY_POLICY")
                .containsEntry("chat.subsystem.codexWebState", "VERIFIED_OK")
                .containsEntry("rag.attribution.contributingLanes", "CODEX_WEB");
    }

    @Test
    void mode4InternalVectorAndGraphRagVerifyIndependentlyWithoutWeb() {
        var decision = decisions.decide("이 프로젝트의 파이프라인 모듈 간 의존 관계를 설명해줘", SearchMode.AUTO, null, 8);
        assertThat(decision.route().usesGraph()).isTrue();

        var vectorDoc = Content.from(TextSegment.from("ChatWorkflow coordinates RAG and prompts.",
                Metadata.from(Map.of("url", "local://doc/1"))));
        var graphDoc = Content.from(TextSegment.from("ChatWorkflow -> StandardPromptBuilder",
                Metadata.from(Map.of("url", "local://kg/1", "graphPath", "ChatWorkflow -> StandardPromptBuilder"))));
        TraceStore.put("rag.dynamic.kgActivated", true);

        var release = new ChatWorkflow.FinalVerificationReleaseDecision("의존 관계 설명", "APPROVE",
                "verification_passed", true, false, true);
        ChatWorkflow.recordAnswerSubsystemStates(false, true, List.of(vectorDoc), List.of(graphDoc), List.of(),
                false, List.of(), release, false, false, true);

        var trace = AnswerExecutionTrace.capture(TraceStore.context(), null, true, 40L);
        assertThat(trace.facts())
                .containsEntry("chat.subsystem.legacyWebState", "SKIPPED_BY_POLICY")
                .containsEntry("chat.subsystem.codexWebState", "SKIPPED_BY_POLICY")
                .containsEntry("chat.subsystem.vectorRagState", "VERIFIED_OK")
                .containsEntry("chat.subsystem.graphRagState", "VERIFIED_OK")
                .containsEntry("chat.subsystem.overallState", "VERIFIED_OK");
    }

    @Test
    void mode5LegacyWebProvidersIsolatedTrackFailureWithoutCodexMasking() {
        TraceStore.putInternal("web.publicLight", true);
        TraceStore.putInternal("web.codex.control", "off");
        var naverTrace = new NaverSearchService.SearchTrace();
        naverTrace.outcomeClass = "TIMEOUT_OR_BUDGET";
        when(naver.searchWithTraceSync(anyString(), anyInt(), any(Duration.class)))
                .thenReturn(new NaverSearchService.SearchResult(List.of(), naverTrace));
        when(brave.searchWithMeta(anyString(), anyInt()))
                .thenReturn(new BraveSearchResult(List.of(), BraveSearchResult.Status.HTTP_429, 429, 0, "HTTP 429", 0));
        when(exa.search(anyString(), anyInt(), eq(false), anyLong()))
                .thenReturn(new ExaWebSearchService.SearchResult(List.of(), "TRUE_ZERO", 200, 0, true, false));

        assertThat(webProvider.searchWithTrace("테스트 질의", 3).snippets()).isEmpty();
        assertThat(TraceStore.get("chat.subsystem.legacyWebState")).isEqualTo("EXECUTION_FAILED");
        assertThat(TraceStore.get("chat.subsystem.codexWebState")).isEqualTo("SKIPPED_BY_POLICY");
    }

    @Test
    void mode6DynamicRoutingAndFallbackExposesResidualLegacyFailureInTrace() {
        var decision = decisions.decideForPublicChat("헤비가 뭐야?", 5);
        assertThat(decision.route()).isEqualTo(DynamicRagRoute.LITE_RAG);
        TraceStore.put("rag.dynamic.route", decision.route().name());
        TraceStore.putInternal("web.publicLight", true);
        TraceStore.putInternal("web.codex.control", "auto");
        var naverTrace = new NaverSearchService.SearchTrace();
        naverTrace.outcomeClass = "TIMEOUT_OR_BUDGET";
        when(naver.searchWithTraceSync(anyString(), anyInt(), any(Duration.class)))
                .thenReturn(new NaverSearchService.SearchResult(List.of(), naverTrace));
        when(brave.searchWithMeta(anyString(), anyInt()))
                .thenReturn(new BraveSearchResult(List.of(), BraveSearchResult.Status.HTTP_503, 503, 0, "HTTP 503", 0));
        when(exa.search(anyString(), anyInt(), eq(false), anyLong()))
                .thenReturn(new ExaWebSearchService.SearchResult(List.of(), "TRUE_ZERO", 200, 0, true, false));
        String codexSnippet = "Title: Hebi Live Result\n헤비 버추얼 아티스트 live grounded result\nURL: https://example.org/codex-live";
        long deadline = System.nanoTime() + java.util.concurrent.TimeUnit.SECONDS.toNanos(15);
        when(codex.deadline(anyString())).thenReturn(deadline);
        when(codex.search(anyString(), any(), anyInt(), eq(deadline), eq(true)))
                .thenReturn(CodexWebSearchService.Attempt.liveResultForVerification(codexSnippet));

        var bounded = webProvider.searchWithTrace("헤비 소개", 4);
        assertThat(bounded.snippets()).containsExactly(codexSnippet);
        assertThat(TraceStore.get("web.codex.rescuedLegacyFailure")).isEqualTo(true);

        var citation = new RagEvidenceMetadata("W1", "WEB", "Codex Live Result",
                "https://example.org/codex-live", null, null, null, 1, null, null);
        var webDoc = Content.from(TextSegment.from("Live grounded result",
                Metadata.from(Map.of("url", citation.source()))));
        var release = new ChatWorkflow.FinalVerificationReleaseDecision("응답 본문 [W1]", "UNVERIFIED",
                "grounded_web_unverified_release", true, false, false);

        ChatWorkflow.recordAnswerSubsystemStates(true, false, List.of(), List.of(), List.of(webDoc),
                true, List.of(citation), release, false, false, true);

        var trace = AnswerExecutionTrace.capture(TraceStore.context(), "chatgpt-oauth:gpt-6.2-sol", true, 90L);
        assertThat(trace.facts())
                .containsEntry("chat.subsystem.legacyWebState", "EXECUTION_FAILED")
                .containsEntry("chat.subsystem.codexWebState", "VERIFIED_OK")
                .containsEntry("chat.subsystem.overallState", "PARTIAL_WITH_RESIDUAL_FAILURE")
                .containsEntry("web.codex.rescuedLegacyFailure", true)
                .containsEntry("rag.attribution.contributingLanes", "CODEX_WEB");
    }

    @Test
    void vectorSeparatesSkippedUnobservedAndCompletedEmpty() {
        var release = new ChatWorkflow.FinalVerificationReleaseDecision("답변", "APPROVE",
                "verification_passed", true, false, true);
        for (var test : Map.of("NOT_RUN", "SKIPPED_BY_POLICY", "ZERO", "EXECUTED_NO_EVIDENCE",
                "FILTER_ZERO", "EXECUTED_NO_EVIDENCE", "UNKNOWN", "", "missing", "").entrySet()) {
            String outcome = test.getKey();
            var receipt = new java.util.LinkedHashMap<String, Object>();
            receipt.put("outcome", outcome);
            receipt.put("storeAttempts", "NOT_RUN".equals(outcome) ? 0 : 1);
            receipt.put("storeResponses", "NOT_RUN".equals(outcome) || "UNKNOWN".equals(outcome) ? 0 : 1);
            if ("ZERO".equals(outcome) || "FILTER_ZERO".equals(outcome)) {
                receipt.put("rawMatchCount", "ZERO".equals(outcome) ? 0 : 3);
                receipt.put("keptCount", 0);
            }
            TraceStore.put("vector.retrieval.executions.v1", "missing".equals(outcome) ? null : List.of(receipt));
            ChatWorkflow.recordAnswerSubsystemStates(false, true, List.of(), List.of(), List.of(),
                    false, List.of(), release, false, false, true);
            assertThat(TraceStore.get("chat.subsystem.vectorRagState")).as(outcome)
                    .isEqualTo(test.getValue().isEmpty() ? null : test.getValue());
        }
    }

    @Test
    void vectorErrorFollowedByOkExposesPartialWithResidualFailure() {
        TraceStore.put("vector.retrieval.executions.v1", List.of(
                Map.of("outcome", "ERROR"),
                Map.of("outcome", "OK")
        ));
        var vectorDoc = Content.from(TextSegment.from("Recovered internal doc",
                Metadata.from(Map.of("url", "local://doc/1"))));
        var release = new ChatWorkflow.FinalVerificationReleaseDecision("답변", "APPROVE",
                "verification_passed", true, false, true);

        ChatWorkflow.recordAnswerSubsystemStates(false, true, List.of(vectorDoc), List.of(vectorDoc), List.of(),
                false, List.of(), release, false, false, true);

        var trace = AnswerExecutionTrace.capture(TraceStore.context(), null, true, 30L);
        assertThat(trace.facts())
                .containsEntry("chat.subsystem.vectorRagState", "PARTIAL_WITH_RESIDUAL_FAILURE")
                .containsEntry("chat.subsystem.overallState", "PARTIAL_WITH_RESIDUAL_FAILURE");
    }

    @Test
    void failedToolReceiptWithFallbackExposesPartialWithResidualFailureInsteadOfMasking() {
        TraceStore.put("tool.invoke.receipts", List.of(
                Map.of("tool", "web_lookup", "status", "EXECUTION_FAILED", "durationMs", 25L, "reason", "timeout")
        ));
        var release = new ChatWorkflow.FinalVerificationReleaseDecision("복구된 답변", "UNVERIFIED",
                "evidence_unverified_release", true, false, false);

        ChatWorkflow.recordAnswerSubsystemStates(false, false, List.of(), List.of(), List.of(),
                false, List.of(), release, false, true, true);

        var trace = AnswerExecutionTrace.capture(TraceStore.context(), null, false, 45L);
        assertThat(trace.facts())
                .containsEntry("chat.subsystem.agentOrchState", "PARTIAL_WITH_RESIDUAL_FAILURE")
                .containsEntry("chat.subsystem.overallState", "PARTIAL_WITH_RESIDUAL_FAILURE");
    }

    @Test
    void novaAnalyzeNonTimeoutErrorSetsLegacyFailedWithoutTimeoutFlag() {
        TraceStore.put("chat.subsystem.novaAnalyzeFailed", true);
        var release = new ChatWorkflow.FinalVerificationReleaseDecision("응답 [W1]", "UNVERIFIED",
                "grounded_web_unverified_release", true, false, false);

        ChatWorkflow.recordAnswerSubsystemStates(true, false, List.of(), List.of(), List.of(),
                true, List.of(), release, false, false, true);

        var trace = AnswerExecutionTrace.capture(TraceStore.context(), null, false, 50L);
        assertThat(trace.facts())
                .containsEntry("chat.subsystem.legacyWebState", "EXECUTION_FAILED")
                .containsEntry("chat.subsystem.overallState", "PARTIAL_WITH_RESIDUAL_FAILURE")
                .doesNotContainKey("chat.subsystem.novaAnalyzeTimedOut");
    }

    @Test
    void counterexampleUnrelatedCodexSnippetIsRejectedAndNotPromoted() {
        TraceStore.putInternal("web.publicLight", true);
        TraceStore.putInternal("web.codex.control", "only");
        String unrelatedKo = "Title: 서울 오늘 날씨\n서울 지역 맑음 최고 기온 12도\nURL: https://example.net/weather";
        long deadline = System.nanoTime() + java.util.concurrent.TimeUnit.SECONDS.toNanos(15);
        when(codex.deadline(anyString())).thenReturn(deadline);
        when(codex.search(eq("스텔라이브 헤비가 누구야?"), any(), anyInt(), eq(deadline), eq(true)))
                .thenReturn(CodexWebSearchService.Attempt.liveResultForVerification(unrelatedKo));

        var bounded = webProvider.searchWithTrace("스텔라이브 헤비가 누구야?", 4);
        assertThat(bounded.snippets()).isEmpty();
        assertThat(TraceStore.get("chat.subsystem.codexWebState")).isEqualTo("EXECUTED_NO_EVIDENCE");

        TraceStore.clear();
        TraceStore.putInternal("web.publicLight", true);
        TraceStore.putInternal("web.codex.control", "only");
        String unrelatedEn = "Title: London Weather\nSunny 18C forecast tomorrow\nURL: https://example.net/london-weather";
        when(codex.deadline(anyString())).thenReturn(deadline);
        when(codex.search(eq("헤비가 뭐야?"), any(), anyInt(), eq(deadline), eq(true)))
                .thenReturn(CodexWebSearchService.Attempt.liveResultForVerification(unrelatedEn));
        assertThat(webProvider.searchWithTrace("헤비가 뭐야?", 3).snippets()).isEmpty();
        assertThat(TraceStore.get("chat.subsystem.codexWebState")).isEqualTo("EXECUTED_NO_EVIDENCE");

        TraceStore.clear();
        TraceStore.putInternal("web.publicLight", true);
        TraceStore.putInternal("web.codex.control", "only");
        String cambridgeHeavy = "Title: Heavy - Cambridge Dictionary\nHeavy means weighing a lot.\nURL: https://dictionary.cambridge.org/dictionary/english/heavy";
        when(codex.deadline(anyString())).thenReturn(deadline);
        when(codex.search(eq("헤비가 뭐야?"), any(), anyInt(), eq(deadline), eq(true)))
                .thenReturn(CodexWebSearchService.Attempt.liveResultForVerification(cambridgeHeavy));
        assertThat(webProvider.searchWithTrace("헤비가 뭐야?", 3).snippets()).containsExactly(cambridgeHeavy);
        assertThat(TraceStore.get("chat.subsystem.codexWebState")).isEqualTo("VERIFIED_OK");
    }

    @Test
    void codexWithoutObservedSearchCallNeverReportsVerifiedOk() {
        TraceStore.putInternal("web.publicLight", true);
        TraceStore.putInternal("web.codex.control", "live");
        var naverTrace = new NaverSearchService.SearchTrace();
        naverTrace.outcomeClass = "TIMEOUT_OR_BUDGET";
        when(naver.searchWithTraceSync(anyString(), anyInt(), any(Duration.class)))
                .thenReturn(new NaverSearchService.SearchResult(List.of(), naverTrace));
        when(brave.searchWithMeta(anyString(), anyInt()))
                .thenReturn(new BraveSearchResult(List.of(), BraveSearchResult.Status.HTTP_503, 503, 0, "HTTP 503", 0));
        when(exa.search(anyString(), anyInt(), eq(false), anyLong()))
                .thenReturn(new ExaWebSearchService.SearchResult(List.of(), "TRUE_ZERO", 200, 0, true, false));
        var attempt = CodexWebSearchService.Attempt.liveResultWithoutSearchCallForVerification(
                "Title: 헤비\n헤비 정보\nURL: https://example.net/hebi");
        long deadline = System.nanoTime() + java.util.concurrent.TimeUnit.SECONDS.toNanos(15);
        when(codex.deadline(anyString())).thenReturn(deadline);
        when(codex.search(eq("헤비가 뭐야?"), any(), anyInt(), eq(deadline), eq(true))).thenReturn(attempt);

        var bounded = webProvider.searchWithTrace("헤비가 뭐야?", 3);
        assertThat(bounded.snippets()).isEmpty();
        assertThat(TraceStore.get("chat.subsystem.codexWebState")).isEqualTo("EXECUTED_NO_EVIDENCE");
        assertThat(TraceStore.get("web.codex.rescuedLegacyFailure")).isNull();

        TraceStore.put("chat.subsystem.codexWebState", "VERIFIED_OK");
        TraceStore.put("web.codex.searchCallObserved", false);
        var release = new ChatWorkflow.FinalVerificationReleaseDecision("헤비 설명", "UNVERIFIED",
                "grounded_web_unverified_release", true, false, false);
        ChatWorkflow.recordAnswerSubsystemStates(true, false, List.of(), List.of(), List.of(),
                false, List.of(), release, false, false, true);
        assertThat(TraceStore.get("chat.subsystem.codexWebState")).isEqualTo("EXECUTED_NO_EVIDENCE");
    }

    @Test
    void clientCancellationAndSecondaryBudgetCutoffDoNotMasqueradeAsProviderFailure() {
        TraceStore.putInternal("web.publicLight", true);
        TraceStore.putInternal("web.codex.control", "off");
        var cancelledTrace = new NaverSearchService.SearchTrace();
        cancelledTrace.outcomeClass = "CLIENT_CANCELLED";
        when(naver.searchWithTraceSync(anyString(), anyInt(), any(Duration.class)))
                .thenReturn(new NaverSearchService.SearchResult(List.of(), cancelledTrace));
        when(brave.searchWithMeta(anyString(), anyInt()))
                .thenReturn(BraveSearchResult.ok(List.of(), 0));
        when(exa.search(anyString(), anyInt(), eq(false), anyLong()))
                .thenReturn(new ExaWebSearchService.SearchResult(List.of(), "TRUE_ZERO", 200, 0, true, false));

        webProvider.searchWithTrace("취소 테스트", 3);
        assertThat(TraceStore.get("chat.subsystem.legacyWebState")).isEqualTo("SKIPPED_BY_POLICY");

        TraceStore.clear();
        TraceStore.putInternal("web.publicLight", true);
        TraceStore.putInternal("web.codex.control", "off");
        String okSnippet = "Title: 헤비\n헤비 개요\nURL: https://example.org/hebi";
        var budgetCutoffTrace = new NaverSearchService.SearchTrace();
        budgetCutoffTrace.outcomeClass = "TIMEOUT_OR_BUDGET";
        when(naver.searchWithTraceSync(anyString(), anyInt(), any(Duration.class)))
                .thenReturn(new NaverSearchService.SearchResult(List.of(okSnippet), budgetCutoffTrace));
        when(brave.searchWithMeta(anyString(), anyInt()))
                .thenReturn(BraveSearchResult.ok(List.of(), 0));
        when(exa.search(anyString(), anyInt(), eq(false), anyLong()))
                .thenReturn(new ExaWebSearchService.SearchResult(List.of(), "TRUE_ZERO", 200, 0, true, false));

        assertThat(webProvider.searchWithTrace("헤비", 3).snippets()).containsExactly(okSnippet);
        assertThat(TraceStore.get("chat.subsystem.legacyWebState")).isEqualTo("VERIFIED_OK");
    }

    @Test
    void userDisabledWebSearchForcesCodexControlOffDespiteHeaderOverride() {
        var req = new org.springframework.mock.web.MockHttpServletRequest();
        req.addHeader("X-Awx-Codex-Web-Search", "only");
        var disabledFlag = new ChatRequestDto();
        disabledFlag.setUseWebSearch(false);
        var disabledMode = new ChatRequestDto();
        disabledMode.setSearchMode(SearchMode.OFF);
        var enabled = new ChatRequestDto();
        enabled.setUseWebSearch(true);
        enabled.setSearchMode(SearchMode.AUTO);

        String flagCtrl = ReflectionTestUtils.invokeMethod(
                com.example.lms.api.ChatApiController.class, "resolveCodexWebSearchControl", req, disabledFlag);
        String modeCtrl = ReflectionTestUtils.invokeMethod(
                com.example.lms.api.ChatApiController.class, "resolveCodexWebSearchControl", req, disabledMode);
        String enabledCtrl = ReflectionTestUtils.invokeMethod(
                com.example.lms.api.ChatApiController.class, "resolveCodexWebSearchControl", req, enabled);
        assertThat(flagCtrl).isEqualTo("off");
        assertThat(modeCtrl).isEqualTo("off");
        assertThat(enabledCtrl).isEqualTo("only");
    }

    @Test
    void groundedWebUnverifiedReleaseAllowsPromotedCitationUrlsAndRejectsUnpromotedUrls() {
        var evidence = List.of(new RagEvidenceMetadata("W1", "WEB", "헤비 개요",
                "https://example.org/hebi-legacy", null, null, null, 1, null, null));
        var promotion = new RagEvidenceAttributionService.PromotionResult(
                RagEvidenceAttributionService.PromotionStatus.PROMOTED,
                RagEvidenceAttributionService.PromotionReason.PROMOTED, evidence, 1, 1, 0, 0, 0, 0);
        var insufficient = new ChatWorkflow.FinalVerificationReleaseDecision("insufficient", "UNVERIFIED",
                "verification_insufficient_guidance", true, false, false);

        var released = ChatWorkflow.applyGroundedWebUnverifiedRelease(insufficient,
                "헤비는 여러 맥락에서 쓰입니다 ([W1](https://example.org/hebi-legacy)).",
                "ALL_ROUNDER", com.example.lms.rag.model.QueryDomain.GENERAL, "헤비가 뭐야?",
                promotion, evidence, attribution);
        assertThat(released.reasonCode()).isEqualTo("grounded_web_unverified_release");
        assertThat(released.content()).contains("https://example.org/hebi-legacy");

        var blocked = ChatWorkflow.applyGroundedWebUnverifiedRelease(insufficient,
                "헤비 설명 [미검증](https://unverified.example/fake).",
                "ALL_ROUNDER", com.example.lms.rag.model.QueryDomain.GENERAL, "헤비가 뭐야?",
                promotion, evidence, attribution);
        assertThat(blocked.reasonCode()).isEqualTo("verification_insufficient_guidance");
    }

    @Test
    void attributionPromotesRomanizedCodexDictionaryAndRejectsUnrelatedEnglish() {
        TraceStore.put("rag.dynamic.route", "LITE_RAG");
        TraceStore.put("web.codex.searchCallObserved", true);
        var heavyDoc = Content.from(TextSegment.from(
                "Title: Heavy - Cambridge Dictionary\nHeavy means weighing a lot.",
                Metadata.from(Map.of("url", "https://dictionary.cambridge.org/dictionary/english/heavy",
                        "title", "Heavy - Cambridge Dictionary"))));
        var weatherDoc = Content.from(TextSegment.from(
                "Title: London Weather\nSunny 18C forecast tomorrow.",
                Metadata.from(Map.of("url", "https://example.net/london-weather",
                        "title", "London Weather"))));

        var result = attribution.promoteForPromptDetailed("헤비가 뭐야?",
                List.of(heavyDoc, weatherDoc), List.of(), List.of(),
                com.example.lms.rag.model.QueryDomain.GENERAL, false, false);

        assertThat(result.status()).isEqualTo(RagEvidenceAttributionService.PromotionStatus.PROMOTED);
        assertThat(result.evidence()).extracting(RagEvidenceMetadata::source)
                .containsExactly("https://dictionary.cambridge.org/dictionary/english/heavy");
    }

    @Test
    void generalizedHangulLatinTransliterationCoversKafkaReactCodexHebiAndRejectsUnrelatedLatin() {
        assertThat(com.example.lms.service.rag.guard.EvidenceGate.matchesHangulLatinTransliteration("카프카", "kafka")).isTrue();
        assertThat(com.example.lms.service.rag.guard.EvidenceGate.matchesHangulLatinTransliteration("리액트", "react")).isTrue();
        assertThat(com.example.lms.service.rag.guard.EvidenceGate.matchesHangulLatinTransliteration("코덱스", "codex")).isTrue();
        assertThat(com.example.lms.service.rag.guard.EvidenceGate.matchesHangulLatinTransliteration("스텔라이브", "stellive")).isTrue();
        assertThat(com.example.lms.service.rag.guard.EvidenceGate.matchesHangulLatinTransliteration("헤비", "heavy")).isTrue();
        assertThat(com.example.lms.service.rag.guard.EvidenceGate.matchesHangulLatinTransliteration("헤비", "hebi")).isTrue();

        assertThat(com.example.lms.service.rag.guard.EvidenceGate.matchesHangulLatinTransliteration("카프카", "weather")).isFalse();
        assertThat(com.example.lms.service.rag.guard.EvidenceGate.matchesHangulLatinTransliteration("버스", "ba")).isFalse();
        assertThat(com.example.lms.service.rag.guard.EvidenceGate.matchesHangulLatinTransliteration("리액트", "postgres")).isFalse();
    }

    @Test
    void rowLevelRequestIdPropagatesAcrossSearchCorrelationAndTraceProjectionWhileExcludingUnboundRows() {
        String currentReq = "hash:121212121212";
        String retrievalId = "hash:343434343434";
        TraceStore.put("requestId", currentReq);
        var correlated = TraceStore.withSearchContext("retrievalExecutionId", () ->
                TraceStore.withSearchContext("searchExecutionId", () ->
                        TraceStore.searchCorrelation(TraceStore.context())));
        assertThat(correlated).containsEntry("requestId", currentReq);

        Map<String, Object> boundCodexRow = Map.ofEntries(
                Map.entry("provider", "codex_auth"),
                Map.entry("nativeMode", "live"),
                Map.entry("outcome", "ok"),
                Map.entry("nativeSearchCompleted", true),
                Map.entry("requestCount", 1),
                Map.entry("retrievalExecutionId", retrievalId),
                Map.entry("searchExecutionId", "hash:565656565656"),
                Map.entry("providerAttemptId", "hash:787878787878"),
                Map.entry("startedAtEpochMs", 1_000L),
                Map.entry("finishedAtEpochMs", 1_050L),
                Map.entry("resultCount", 2),
                Map.entry("afterFilterCount", 2),
                Map.entry("contributionCount", 2)
        );
        Map<String, Object> unboundLegacyRow = Map.of(
                "provider", "brave",
                "outcome", "OK",
                "clientAttemptObserved", true,
                "providerReceiptObserved", true,
                "httpStatus", 200
        );
        var input = new java.util.LinkedHashMap<String, Object>();
        input.put("requestId", currentReq);
        input.put("retrievalExecutionId", retrievalId);
        input.put("web.codex.runs", List.of(boundCodexRow));
        input.put("web.brave.attempt.runs", List.of(unboundLegacyRow));

        var captured = AnswerExecutionTrace.capture(input, "gpt-6.2-sol", true, 55L);
        assertThat(captured.searches()).anySatisfy(row -> assertThat(row)
                .containsEntry("provider", "codex_auth")
                .containsEntry("requestId", currentReq));
        assertThat(captured.searches()).anySatisfy(row -> {
            assertThat(row).containsEntry("receiptBinding", "unknown");
            assertThat(row).doesNotContainKey("requestId");
        });
    }

    @Test
    void codexModeIndexedIsSupportedAndStatusTaxonomySeparatesBusyAndBudgetExhausted() {
        var indexedCmd = CodexWebSearchService.command(java.nio.file.Path.of("codex.exe"),
                java.nio.file.Path.of("scratch"), CodexWebSearchService.Mode.INDEXED);
        assertThat(indexedCmd).contains("web_search=\"indexed\"");

        TraceStore.clear();
        TraceStore.put("web.codex.control", "auto");
        TraceStore.put("web.codex.runs", List.of(Map.of("provider", "codex_auth", "outcome", "busy")));
        ChatWorkflow.recordAnswerSubsystemStates(true, false, List.of(), List.of(), List.of(), false,
                List.of(), new ChatWorkflow.FinalVerificationReleaseDecision("ok", "APPROVE",
                        "verification_accepted", true, false, false),
                false, false, true);
        assertThat(TraceStore.get("chat.subsystem.codexWebState")).isEqualTo("PROVIDER_BUSY");
        assertThat(TraceStore.get("chat.subsystem.overallState")).isEqualTo("PARTIAL_WITH_RESIDUAL_FAILURE");

        TraceStore.clear();
        TraceStore.put("web.codex.control", "auto");
        TraceStore.put("web.codex.runs", List.of(Map.of("provider", "codex_auth", "outcome", "budget_exhausted")));
        ChatWorkflow.recordAnswerSubsystemStates(true, false, List.of(), List.of(), List.of(), false,
                List.of(), new ChatWorkflow.FinalVerificationReleaseDecision("ok", "APPROVE",
                        "verification_accepted", true, false, false),
                false, false, true);
        assertThat(TraceStore.get("chat.subsystem.codexWebState")).isEqualTo("BUDGET_EXHAUSTED");
        assertThat(TraceStore.get("chat.evidence.deliveryState")).isEqualTo("NOT_OBSERVED");
    }

    @Test
    void complementaryProviderRankingPrioritizesAuthoritativeSourcesOverLowTrustWikiAndGeneralizesLoanwords() {
        String wiki = "헤비 정보\nURL: https://namu.wiki/w/%ED%97%A4%EB%B9%84";
        String community = "헤비 잡담\nURL: https://gall.dcinside.com/board/lists?id=hebi";
        String dictionary = "heavy definition\nURL: https://dictionary.cambridge.org/dictionary/english/heavy";
        String official = "Hebi Official\nURL: https://hebi.co.kr/about";
        List<String> ranked = HybridWebSearchProvider.mergeAndRankComplementarySnippets(
                "헤비가 뭐야?", List.of(wiki, community), List.of(dictionary, official));
        assertThat(ranked).containsExactly(dictionary, official, wiki, community);

        String equalA = "Atlas Telescope overview\nURL: https://example.org/overview";
        String equalB = "Atlas Telescope specs\nURL: https://example.net/specs";
        assertThat(HybridWebSearchProvider.mergeAndRankComplementarySnippets(
                "Atlas Telescope", List.of(equalA), List.of(equalB))).containsExactly(equalA, equalB);

        assertThat(HybridWebSearchProvider.romanizedSubjectVariants("카프카")).contains("kafka");
        assertThat(HybridWebSearchProvider.romanizedSubjectVariants("코덱스")).contains("codex");
        assertThat(HybridWebSearchProvider.romanizedSubjectVariants("스텔라이브")).contains("stellive");
        assertThat(HybridWebSearchProvider.romanizedSubjectVariants("헤비")).contains("hebi", "heavy");
    }

    @Test
    void technicalCliAndFrameworkConfigQuestionsRouteToLiteRagWhileKeepingLocalAndConceptDirect() {
        var codexCli = decisions.decideForPublicChat(
                "Codex CLI의 web_search 설정 옵션(cached, indexed, live, disabled)은 각각 어떻게 동작해?", 5);
        assertThat(codexCli.route()).isEqualTo(DynamicRagRoute.LITE_RAG);
        assertThat(codexCli.shouldSearch()).isTrue();

        var springBoot = decisions.decideForPublicChat(
                "Spring Boot server.shutdown graceful 설정은 어떻게 동작해?", 5);
        assertThat(springBoot.route()).isEqualTo(DynamicRagRoute.LITE_RAG);
        assertThat(springBoot.shouldSearch()).isTrue();

        assertThat(decisions.decideForPublicChat("재귀 함수가 뭐야?", 5).route()).isEqualTo(DynamicRagRoute.DIRECT_ANSWER);
        assertThat(decisions.decideForPublicChat("웹과 RAG 상태를 로컬에서 설명해줘.", 5).shouldSearch()).isFalse();
        assertThat(decisions.decideForPublicChat("우리 프로젝트에서 ChatWorkflow가 StandardPromptBuilder를 어떻게 호출해?", 5)
                .shouldSearch()).isFalse();
    }
}
