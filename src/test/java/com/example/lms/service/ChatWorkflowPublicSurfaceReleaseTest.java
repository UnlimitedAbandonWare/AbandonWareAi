package com.example.lms.service;

import com.example.lms.dto.ChatRequestDto;
import com.example.lms.dto.RagEvidenceMetadata;
import com.example.lms.gptsearch.decision.DynamicRagRoutePolicy.DynamicRagRoute;
import com.example.lms.gptsearch.decision.SearchDecisionService;
import com.example.lms.gptsearch.dto.SearchMode;
import com.example.lms.rag.model.QueryDomain;
import com.example.lms.search.TraceStore;
import com.example.lms.service.guard.CitationGate;
import com.example.lms.service.rag.RagEvidenceAttributionService;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;

import java.util.List;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertSame;
import static org.junit.jupiter.api.Assertions.assertTrue;

class ChatWorkflowPublicSurfaceReleaseTest {

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @Test
    void autoAmbiguousTermPreservesGeneralExplanationWithoutDurableWrite() {
        var adaptive = new ChatWorkflow.FinalVerificationReleaseDecision(
                "로스트는 미국 드라마 Lost, 고기를 굽는 조리법 roast, 분실을 뜻하는 lost 등 여러 의미로 쓰입니다.",
                "UNVERIFIED",
                "evidence_unverified_release",
                true,
                false,
                false);

        var strictLegacy = ChatWorkflow.applyUnresolvedIdentityRelease(adaptive, "로스트", false, false);
        assertEquals("unresolved_identity_clarification_required", strictLegacy.reasonCode());
        assertFalse(strictLegacy.content().contains("조리법"));

        var autoReleased = ChatWorkflow.applyUnresolvedIdentityRelease(adaptive, "로스트", false, false, true);
        assertTrue(autoReleased.releaseAllowed());
        assertEquals("UNVERIFIED", autoReleased.releaseStatus());
        assertEquals("unresolved_identity_conditional_release", autoReleased.reasonCode());
        assertFalse(autoReleased.knowledgeWriteAllowed());
        assertFalse(autoReleased.evidencePolicyApplied());
        assertTrue(autoReleased.content().contains("미국 드라마 Lost"));
        assertTrue(autoReleased.content().contains("미확인"));

        var insufficient = new ChatWorkflow.FinalVerificationReleaseDecision(
                "[검증 미완료 · 확인 범위 안내]",
                "UNVERIFIED",
                "verification_insufficient_guidance",
                true,
                false,
                false);
        var conditionalFallback = ChatWorkflow.applyUnresolvedIdentityRelease(
                insufficient, "로스트", false, false, true);
        assertTrue(conditionalFallback.releaseAllowed());
        assertEquals("unresolved_identity_conditional_release", conditionalFallback.reasonCode());
        assertFalse(conditionalFallback.knowledgeWriteAllowed());
        assertTrue(conditionalFallback.content().contains("로스트"));
        assertFalse(conditionalFallback.content().contains("검증 미완료"));

        var req = ChatRequestDto.builder()
                .message("로스트가 뭐야?")
                .searchMode(SearchMode.AUTO)
                .useWebSearch(true)
                .build();
        assertTrue(NoEvidenceChatFallback.allowsNonBlockingAutoConceptRelease(req, "로스트가 뭐야?", false, false));
        assertFalse(NoEvidenceChatFallback.allowsNonBlockingAutoConceptRelease(req, "로스트가 뭐야?", true, false));
    }

    @Test
    void groundedWebUnverifiedReleaseEnforcesUsedOnlyCitationsAndFreshnessGuard() {
        var citation1 = new RagEvidenceMetadata(
                "W1", "WEB", "Humidity sensor guide", "https://example.org/sensor", null, null, null, 1, 0.9, "test");
        var citation2 = new RagEvidenceMetadata(
                "W2", "WEB", "Unused telemetry blog", "https://example.org/unused", null, null, null, 2, 0.8, "test");
        var evidence = List.of(citation1, citation2);
        var promotion = new RagEvidenceAttributionService.PromotionResult(
                RagEvidenceAttributionService.PromotionStatus.PROMOTED,
                RagEvidenceAttributionService.PromotionReason.PROMOTED,
                evidence, 2, 2, 0, 0, 0, 0);
        var attribution = new RagEvidenceAttributionService(null, new CitationGate(false), null);
        var hold = new ChatWorkflow.FinalVerificationReleaseDecision(
                "Claim binding unresolved", "HOLD", "claim_source_binding_unresolved", false, false, false);
        var insufficient = new ChatWorkflow.FinalVerificationReleaseDecision(
                "Scope guidance", "UNVERIFIED", "verification_insufficient_guidance", true, false, false);

        String citedDraft = "The sensor measures humidity using a capacitive element [W1].";
        var usedOnlyRelease = ChatWorkflow.applyGroundedWebUnverifiedRelease(
                hold, citedDraft, "ALL_ROUNDER", QueryDomain.GENERAL,
                "How does the sensor work?", promotion, evidence, attribution);
        assertEquals("grounded_web_unverified_release", usedOnlyRelease.reasonCode());
        assertEquals(List.of(citation1), usedOnlyRelease.releasedEvidence());
        assertTrue(usedOnlyRelease.content().contains("https://example.org/sensor"));
        assertFalse(usedOnlyRelease.content().contains("https://example.org/unused"));

        String uncitedDraft = "The sensor measures humidity using a capacitive element without citations.";
        assertSame(hold, ChatWorkflow.applyGroundedWebUnverifiedRelease(
                hold, uncitedDraft, "ALL_ROUNDER", QueryDomain.GENERAL,
                "How does the sensor work?", promotion, evidence, attribution));

        String volatileDraft = "FeatureX is available today according to announcement notes [W1].";
        assertSame(hold, ChatWorkflow.applyGroundedWebUnverifiedRelease(
                hold, volatileDraft, "ALL_ROUNDER", QueryDomain.GENERAL,
                "Is FeatureX available today?", promotion, evidence, attribution));

        var archivedDoc = new RagEvidenceMetadata(
                "W1", "WEB", "Archived v1 release notes", "https://example.org/archived/v1", null, null, null, 1, 0.9, "test");
        var archivedPromo = new RagEvidenceAttributionService.PromotionResult(
                RagEvidenceAttributionService.PromotionStatus.PROMOTED,
                RagEvidenceAttributionService.PromotionReason.PROMOTED,
                List.of(archivedDoc), 1, 1, 0, 0, 0, 0);
        assertSame(insufficient, ChatWorkflow.applyGroundedWebUnverifiedRelease(
                insufficient, "Foo v1 is the current release [W1].", "ALL_ROUNDER", QueryDomain.GENERAL,
                "What is the latest release of Foo?", archivedPromo, List.of(archivedDoc), attribution));
    }

    @Test
    void providerErrorReceiptClassifiesFailedAndAddsExplicitUnverifiedNotice() {
        var req = ChatRequestDto.builder()
                .message("쿠버네티스 Ingress란?")
                .searchMode(SearchMode.AUTO)
                .useWebSearch(true)
                .useRag(false)
                .build();
        var contract = new ChatWorkflow.RetrievalReleaseContract(true, true, false, true, false, false);

        TraceStore.put("webSearch.resultState", "empty");
        TraceStore.put("webSearch.failureClass", "provider_error");
        var failedReceipts = ChatWorkflow.currentRetrievalLaneReceipts(req, contract, List.of());
        assertEquals(ChatWorkflow.LaneOutcome.FAILED, failedReceipts.web());

        TraceStore.put("webSearch.failureClass", "provider_empty");
        var emptyReceipts = ChatWorkflow.currentRetrievalLaneReceipts(req, contract, List.of());
        assertEquals(ChatWorkflow.LaneOutcome.CONFIRMED_EMPTY, emptyReceipts.web());

        var promotionEmpty = new RagEvidenceAttributionService.PromotionResult(
                RagEvidenceAttributionService.PromotionStatus.CONFIRMED_EMPTY,
                RagEvidenceAttributionService.PromotionReason.NO_CITABLE_LOCATOR,
                List.of(), 0, 0, 0, 0, 0, 0);
        var base = new ChatWorkflow.FinalVerificationReleaseDecision(
                "Ingress는 클러스터 외부 HTTP 트래픽을 내부 서비스로 라우팅합니다.",
                "APPROVE",
                "final_answer",
                true,
                true,
                true);

        var failedRelease = ChatWorkflow.applyEvidenceReleasePolicy(
                base, ChatWorkflow.EvidenceReleaseState.CONFIRMED_EMPTY,
                false, false, false, promotionEmpty, contract, failedReceipts, List.of());
        assertTrue(failedRelease.releaseAllowed());
        assertEquals("evidence_unverified_release", failedRelease.reasonCode());
        assertFalse(failedRelease.knowledgeWriteAllowed());
        assertTrue(failedRelease.content().contains("웹 검색 미확인"));
        assertTrue(failedRelease.content().contains("Ingress는 클러스터"));

        var healthyEmptyRelease = ChatWorkflow.applyEvidenceReleasePolicy(
                base, ChatWorkflow.EvidenceReleaseState.CONFIRMED_EMPTY,
                false, false, false, promotionEmpty, contract, emptyReceipts, List.of());
        assertEquals(base.content(), healthyEmptyRelease.content());
    }

    @Test
    void defaultPublicLightSearchAdmitsGeneralConceptsAndRespectsExplicitOff() {
        var decisionService = (SearchDecisionService) ReflectionTestUtils.getField(
                ChatWorkflow.class, "DEFAULT_SEARCH_DECISION_SERVICE");
        var concept = decisionService.decideForPublicChatSurfaceWithBase(
                "재귀 함수가 뭐야?", SearchMode.AUTO, 3);
        assertEquals(DynamicRagRoute.DIRECT_ANSWER, concept.baseRoute());
        assertEquals(DynamicRagRoute.DIRECT_ANSWER, concept.effective().route());
        assertFalse(concept.effective().shouldSearch());
        assertEquals("stable_general_knowledge", concept.effective().reason());

        var unfamiliarConcept = decisionService.decideForPublicChatSurface(
                "헤비가 뭐야?", SearchMode.AUTO, 3);
        assertEquals(DynamicRagRoute.LITE_RAG, unfamiliarConcept.route());
        assertTrue(unfamiliarConcept.shouldSearch());

        var officialSources = decisionService.decideForPublicChatSurface(
                "재귀 함수를 공식 출처와 함께 설명해 줘.", SearchMode.AUTO, 3);
        assertTrue(officialSources.shouldSearch());

        var greeting = decisionService.decideForPublicChatSurface(
                "안녕하세요", SearchMode.AUTO, 3);
        assertFalse(greeting.shouldSearch());

        var math = decisionService.decideForPublicChatSurface(
                "17 곱하기 24는?", SearchMode.AUTO, 3);
        assertFalse(math.shouldSearch());

        var optOut = decisionService.decideForPublicChatSurface(
                "웹 검색하지 마. 재귀 함수가 뭐야?", SearchMode.AUTO, 3);
        assertFalse(optOut.shouldSearch());

        var offMode = decisionService.decideForPublicChatSurface(
                "재귀 함수가 뭐야?", SearchMode.OFF, 3);
        assertFalse(offMode.shouldSearch());

        var offWithRag = ChatRequestDto.builder()
                .message("Vector gap check")
                .searchMode(SearchMode.OFF)
                .useRag(true)
                .build();
        assertTrue(ChatWorkflow.explicitWebSearchOff(offWithRag, null, null));

        var explicitFalseWeb = ChatRequestDto.builder()
                .message("User unchecked web")
                .searchMode(SearchMode.AUTO)
                .useWebSearch(false)
                .useRag(true)
                .retrievalRequestIntent(new ChatRequestDto.RetrievalRequestIntent(false, true))
                .build();
        assertTrue(ChatWorkflow.explicitWebSearchOff(explicitFalseWeb, explicitFalseWeb.getRetrievalRequestIntent(), null));

        var autoDeferredIntent = ChatRequestDto.builder()
                .message("AUTO skipped upfront web")
                .searchMode(SearchMode.AUTO)
                .useWebSearch(false)
                .useRag(false)
                .retrievalRequestIntent(new ChatRequestDto.RetrievalRequestIntent(null, false))
                .build();
        assertFalse(ChatWorkflow.explicitWebSearchOff(autoDeferredIntent, autoDeferredIntent.getRetrievalRequestIntent(), null));
    }

    @Test
    void filterVerifierBlockingEntitiesDropsOrdinaryKoreanProseWhileKeepingSpecificEntities() {
        var missing = java.util.List.of(
                "경로", "이벤트", "방식", "공고",
                "Snapdragon 888", "Nova Catalog", "3.3.14", "한빛");
        var filtered = com.example.lms.service.verification.NamedEntityValidator.filterVerifierBlockingEntities(
                "한빛 vs Claude 비교 결과를 알려줘",
                "행사 방식과 경로 안내에서 Snapdragon 888, Nova Catalog, 3.3.14 버전 및 한빛 vs Claude 비교 결과를 정리합니다.",
                missing);

        assertFalse(filtered.contains("경로"));
        assertFalse(filtered.contains("이벤트"));
        assertFalse(filtered.contains("방식"));
        assertFalse(filtered.contains("공고"));
        assertTrue(filtered.contains("Snapdragon 888"));
        assertTrue(filtered.contains("Nova Catalog"));
        assertTrue(filtered.contains("3.3.14"));
        assertTrue(filtered.contains("한빛"));
    }

    @Test
    void factVerifierVerifiesOrdinaryKoreanDraftInsteadOfEntityValidationReject() {
        com.example.lms.search.TraceStore.installContext(new java.util.concurrent.ConcurrentHashMap<>());
        com.example.lms.service.guard.GuardContextHolder.clear();
        com.abandonware.ai.addons.budget.TimeBudgetContext.set(new com.abandonware.ai.addons.budget.TimeBudget(5_000));
        try {
            String question = "국내 RAG 채용 공고 동향을 설명해 줘";
            String context = "[W1] https://example.org/jobs\n국내 AI 및 RAG 엔지니어 채용 공고에서는 검색 파이프라인과 평가 방식을 중시합니다.";
            String draft = "최근 RAG 채용 공고에서는 검색 파이프라인과 평가 방식의 비중이 높아지고 있습니다. [W1]";

            dev.langchain4j.model.chat.ChatModel meta = new dev.langchain4j.model.chat.ChatModel() {
                @Override
                public dev.langchain4j.model.chat.response.ChatResponse chat(
                        java.util.List<dev.langchain4j.data.message.ChatMessage> messages) {
                    return dev.langchain4j.model.chat.response.ChatResponse.builder()
                            .aiMessage(dev.langchain4j.data.message.AiMessage.from("CONSISTENT"))
                            .build();
                }
            };
            var classifier = org.mockito.Mockito.mock(com.example.lms.service.verification.FactStatusClassifier.class);
            org.mockito.Mockito.when(classifier.classify(
                            org.mockito.ArgumentMatchers.anyString(),
                            org.mockito.ArgumentMatchers.anyString(),
                            org.mockito.ArgumentMatchers.anyString(),
                            org.mockito.ArgumentMatchers.anyString()))
                    .thenReturn(com.example.lms.service.verification.FactVerificationStatus.PASS);
            var claims = org.mockito.Mockito.mock(com.example.lms.service.verification.ClaimVerifierService.class);
            org.mockito.Mockito.when(claims.verifyClaims(
                            org.mockito.ArgumentMatchers.anyString(),
                            org.mockito.ArgumentMatchers.anyString(),
                            org.mockito.ArgumentMatchers.anyString()))
                    .thenReturn(new com.example.lms.service.verification.ClaimVerifierService.VerificationResult(
                            draft, java.util.List.of(), true, true));
            var evidence = org.mockito.Mockito.mock(com.example.lms.service.rag.guard.EvidenceGate.class);
            org.mockito.Mockito.when(evidence.hasSufficientCoverage(
                            org.mockito.ArgumentMatchers.anyString(),
                            org.mockito.ArgumentMatchers.any(),
                            org.mockito.ArgumentMatchers.any(),
                            org.mockito.ArgumentMatchers.any(),
                            org.mockito.ArgumentMatchers.anyBoolean()))
                    .thenReturn(true);
            var prompts = org.mockito.Mockito.mock(com.example.lms.prompt.PromptBuilder.class);
            org.mockito.Mockito.when(prompts.build(org.mockito.ArgumentMatchers.any(com.example.lms.prompt.PromptContext.class)))
                    .thenAnswer(inv -> ((com.example.lms.prompt.PromptContext) inv.getArgument(0)).userQuery());
            var sources = org.mockito.Mockito.mock(com.example.lms.service.verification.SourceAnalyzerService.class);

            var service = new com.example.lms.service.FactVerifierService(
                    meta, classifier, sources, claims, evidence, prompts);
            org.springframework.test.util.ReflectionTestUtils.setField(
                    service, "namedEntityValidator", new com.example.lms.service.verification.NamedEntityValidator());

            var result = service.verifyDetailed(question, context, "", draft, "gpt-6.2-sol", false);

            assertFalse(result.releaseBlocked());
            assertEquals("pass", result.status());
            assertEquals(draft, result.answer());
        } finally {
            com.abandonware.ai.addons.budget.TimeBudgetContext.clear();
            com.example.lms.service.guard.GuardContextHolder.clear();
            com.example.lms.search.TraceStore.clear();
        }
    }

    @Test
    void ragEvidenceAttributionPromotesSingleAttachmentWithExactTechnicalIdentifier() {
        com.example.lms.search.TraceStore.installContext(new java.util.concurrent.ConcurrentHashMap<>());
        com.example.lms.service.guard.GuardContextHolder.clear();
        try {
            var gate = new com.example.lms.service.rag.guard.EvidenceGate(0.95, 0.95, 0.60, 0.80, false);
            var profile = new com.example.lms.guard.GuardProfileProps();
            profile.setProfile("PROFILE_HEX");
            org.springframework.test.util.ReflectionTestUtils.setField(gate, "guardProfileProps", profile);
            var service = new com.example.lms.service.rag.RagEvidenceAttributionService(
                    gate, new com.example.lms.service.guard.CitationGate(false), null);

            var doc = dev.langchain4j.data.document.Document.from(
                    "ERR_HYBRID_TOKEN_9421 occurs when hybrid index merging stalls.",
                    dev.langchain4j.data.document.Metadata.from(java.util.Map.of(
                            "source", "attachment",
                            "sourceId", "attachment:00000000-0000-0000-0000-000000000001",
                            "sourceRevision", 1L,
                            "displayName", "synth-bm25-vector-note.txt",
                            "documentRole", "reference",
                            "locator", "line 1")));

            var promotion = service.promoteForPromptDetailed(
                    "첨부 문서에서 ERR_HYBRID_TOKEN_9421 원인과 복구 방법을 한국어로 요약해 주세요",
                    java.util.List.of(),
                    java.util.List.of(),
                    java.util.List.of(doc),
                    com.example.lms.rag.model.QueryDomain.GENERAL,
                    false,
                    true);

            assertEquals(com.example.lms.service.rag.RagEvidenceAttributionService.PromotionStatus.PROMOTED,
                    promotion.status(), () -> "reason=" + promotion.reason()
                            + " localCand=" + promotion.localCandidateCount()
                            + " localCitable=" + promotion.localCitableLocatorCount());
            assertEquals(1, promotion.evidence().size());
        } finally {
            com.example.lms.service.guard.GuardContextHolder.clear();
            com.example.lms.search.TraceStore.clear();
        }
    }

    @Test
    void unresolvedConceptInsufficiencyAllowsUnconflictedDefaultLightRejection() {
        com.example.lms.search.TraceStore.clear();
        try {
            var guidance = new ChatWorkflow.FinalVerificationReleaseDecision(
                    "hold", "HOLD", "verification_insufficient_guidance", false, true, false);
            com.example.lms.search.TraceStore.put("factVerifier.terminalStage", "meta_check");
            com.example.lms.search.TraceStore.put("factVerifier.meta.status", "INSUFFICIENT");
            assertTrue(ChatWorkflow.isUnresolvedConceptInsufficiency(guidance, "insufficient"));

            com.example.lms.search.TraceStore.clear();
            var rejected = new ChatWorkflow.FinalVerificationReleaseDecision(
                    "hold", "HOLD", "verification_rejected", false, true, false);
            assertFalse(ChatWorkflow.isUnresolvedConceptInsufficiency(rejected, "rejected"));

            com.example.lms.search.TraceStore.put("chat.search.defaultLightAdmitted", true);
            assertTrue(ChatWorkflow.isUnresolvedConceptInsufficiency(rejected, "rejected"));

            com.example.lms.search.TraceStore.put("factVerifier.meta.status", "CONFLICTING");
            assertFalse(ChatWorkflow.isUnresolvedConceptInsufficiency(rejected, "rejected"));
        } finally {
            com.example.lms.search.TraceStore.clear();
        }
    }

    @Test
    void factVerifierStage0FilterDropsGenericAsciiAcronymsAndQuestionEchoInStrictMode() {
        var missing = java.util.List.of(
                "RAG", "LLM", "AI", "Markdown", "GraphRAG",
                "릴리스", "LangChain4j", "호환", "방식",
                "Snapdragon 888", "Nova Catalog", "3.3.14", "ERR_CODE_999");
        var filtered = com.example.lms.service.FactVerifierService.filterStage0BlockingEntities(
                "LangChain4j 1.0.1 공식 릴리스 연동 시 주의할 점",
                "RAG와 LLM 환경에서 Markdown 기반 LangChain4j 공식 릴리스 호환 방식을 설명하며 Snapdragon 888, Nova Catalog, 3.3.14, ERR_CODE_999를 언급합니다.",
                missing,
                true);

        assertFalse(filtered.contains("RAG"));
        assertFalse(filtered.contains("LLM"));
        assertFalse(filtered.contains("AI"));
        assertFalse(filtered.contains("Markdown"));
        assertFalse(filtered.contains("GraphRAG"));
        assertFalse(filtered.contains("릴리스"));
        assertFalse(filtered.contains("LangChain4j"));
        assertFalse(filtered.contains("호환"));
        assertFalse(filtered.contains("방식"));
        assertTrue(filtered.contains("Snapdragon 888"));
        assertTrue(filtered.contains("Nova Catalog"));
        assertTrue(filtered.contains("3.3.14"));
        assertTrue(filtered.contains("ERR_CODE_999"));
    }

    @Test
    void ragEvidenceAttributionPromotesUnscopedSingleAttachmentInStudyDomainWithTechnicalId() {
        com.example.lms.search.TraceStore.installContext(new java.util.concurrent.ConcurrentHashMap<>());
        com.example.lms.service.guard.GuardContextHolder.clear();
        try {
            var gate = new com.example.lms.service.rag.guard.EvidenceGate(0.95, 0.95, 0.60, 0.80, false);
            var profile = new com.example.lms.guard.GuardProfileProps();
            profile.setProfile("PROFILE_HEX");
            org.springframework.test.util.ReflectionTestUtils.setField(gate, "guardProfileProps", profile);
            var service = new com.example.lms.service.rag.RagEvidenceAttributionService(
                    gate, new com.example.lms.service.guard.CitationGate(false), null);

            var doc = dev.langchain4j.data.document.Document.from(
                    "ERR_HYBRID_TOKEN_9421 originates from dual-index lexical merge backlog.",
                    dev.langchain4j.data.document.Metadata.from(java.util.Map.of(
                            "source", "attachment",
                            "sourceId", "attachment:00000000-0000-0000-0000-000000000002",
                            "sourceRevision", 1L,
                            "displayName", "synth-bm25-vector-note.txt",
                            "documentRole", "reference",
                            "locator", "line 1")));

            var promotion = service.promoteForPromptDetailed(
                    "첨부 문서 기준으로 정확 식별자 ERR_HYBRID_TOKEN_9421의 출처와 RRF 기반 희소·밀집 결합이 필요한 이유를 설명해 주세요.",
                    java.util.List.of(),
                    java.util.List.of(),
                    java.util.List.of(doc),
                    com.example.lms.rag.model.QueryDomain.STUDY,
                    false,
                    false);

            assertEquals(com.example.lms.service.rag.RagEvidenceAttributionService.PromotionStatus.PROMOTED,
                    promotion.status(), () -> "reason=" + promotion.reason()
                            + " localCand=" + promotion.localCandidateCount()
                            + " localCitable=" + promotion.localCitableLocatorCount());
            assertEquals(1, promotion.evidence().size());
        } finally {
            com.example.lms.service.guard.GuardContextHolder.clear();
            com.example.lms.search.TraceStore.clear();
        }
    }

    @Test
    void factVerifierRecoversSupportedLocalAttachmentClaimsWhenMetaCheckIsInsufficient() {
        com.example.lms.search.TraceStore.installContext(new java.util.concurrent.ConcurrentHashMap<>());
        com.example.lms.service.guard.GuardContextHolder.clear();
        com.abandonware.ai.addons.budget.TimeBudgetContext.set(new com.abandonware.ai.addons.budget.TimeBudget(5_000));
        try {
            String question = "첨부 문서 기준으로 정확 식별자 ERR_HYBRID_TOKEN_9421의 출처와 RRF 결합 이유를 설명해 주세요.";
            String context = "### LOCAL DOCUMENTS\n[D1] (attachment=synth-bm25-vector-note.txt)\nERR_HYBRID_TOKEN_9421 is emitted by the hybrid index merger.";
            String draft = "ERR_HYBRID_TOKEN_9421는 hybrid index merger에서 발생합니다. [D1]\n\n일반 RRF 설명입니다.";
            String supportedOnly = "ERR_HYBRID_TOKEN_9421는 hybrid index merger에서 발생합니다. [D1]";

            dev.langchain4j.model.chat.ChatModel meta = new dev.langchain4j.model.chat.ChatModel() {
                @Override
                public dev.langchain4j.model.chat.response.ChatResponse chat(
                        java.util.List<dev.langchain4j.data.message.ChatMessage> messages) {
                    return dev.langchain4j.model.chat.response.ChatResponse.builder()
                            .aiMessage(dev.langchain4j.data.message.AiMessage.from("INSUFFICIENT"))
                            .build();
                }
            };
            var classifier = org.mockito.Mockito.mock(com.example.lms.service.verification.FactStatusClassifier.class);
            var claims = org.mockito.Mockito.mock(com.example.lms.service.verification.ClaimVerifierService.class);
            org.mockito.Mockito.when(claims.verifyClaims(
                            org.mockito.ArgumentMatchers.anyString(),
                            org.mockito.ArgumentMatchers.eq(draft),
                            org.mockito.ArgumentMatchers.anyString()))
                    .thenReturn(new com.example.lms.service.verification.ClaimVerifierService.VerificationResult(
                            supportedOnly, java.util.List.of("일반 RRF 설명입니다."), true, false, false, true));
            var evidence = org.mockito.Mockito.mock(com.example.lms.service.rag.guard.EvidenceGate.class);
            org.mockito.Mockito.when(evidence.hasSufficientCoverage(
                            org.mockito.ArgumentMatchers.anyString(),
                            org.mockito.ArgumentMatchers.any(),
                            org.mockito.ArgumentMatchers.any(),
                            org.mockito.ArgumentMatchers.any(),
                            org.mockito.ArgumentMatchers.anyBoolean()))
                    .thenReturn(true);
            var prompts = org.mockito.Mockito.mock(com.example.lms.prompt.PromptBuilder.class);
            org.mockito.Mockito.when(prompts.build(org.mockito.ArgumentMatchers.any(com.example.lms.prompt.PromptContext.class)))
                    .thenAnswer(inv -> ((com.example.lms.prompt.PromptContext) inv.getArgument(0)).userQuery());
            var sources = org.mockito.Mockito.mock(com.example.lms.service.verification.SourceAnalyzerService.class);

            var service = new com.example.lms.service.FactVerifierService(
                    meta, classifier, sources, claims, evidence, prompts);
            var result = service.verifyDetailed(question, context, "", draft, "gpt-6.2-sol", false);

            assertFalse(result.releaseBlocked());
            assertEquals("partial", result.status());
            assertTrue(result.attributedRepairAccepted());
            assertEquals(supportedOnly, result.answer());
            assertEquals("partial_verified", com.example.lms.search.TraceStore.get("factVerifier.localAttachmentSubset"));
        } finally {
            com.abandonware.ai.addons.budget.TimeBudgetContext.clear();
            com.example.lms.service.guard.GuardContextHolder.clear();
            com.example.lms.search.TraceStore.clear();
        }
    }

    @Test
    void factVerifierRecoversSupportedLocalAttachmentClaimsAfterEntityRepair() {
        com.example.lms.search.TraceStore.installContext(new java.util.concurrent.ConcurrentHashMap<>());
        com.example.lms.service.guard.GuardContextHolder.clear();
        com.abandonware.ai.addons.budget.TimeBudgetContext.set(new com.abandonware.ai.addons.budget.TimeBudget(10_000));
        try {
            String question = "첨부 문서 기준으로 정확 식별자 ERR_HYBRID_TOKEN_9421의 출처와 RRF 결합 이유를 설명해 주세요.";
            String context = "### LOCAL DOCUMENTS\n[D1] (attachment=synth-bm25-vector-note.txt)\nERR_HYBRID_TOKEN_9421 is emitted by the hybrid index merger.";
            String initialDraft = "ERR_HYBRID_TOKEN_9421는 UnknownPipelineToken에서 발생합니다. [D1]";
            String repairedDraft = "ERR_HYBRID_TOKEN_9421는 hybrid index merger에서 발생합니다. [D1]\n\n일반 RRF 설명입니다.";
            String supportedOnly = "ERR_HYBRID_TOKEN_9421는 hybrid index merger에서 발생합니다. [D1]";

            dev.langchain4j.model.chat.ChatModel judge = new dev.langchain4j.model.chat.ChatModel() {
                @Override
                public dev.langchain4j.model.chat.response.ChatResponse chat(
                        java.util.List<dev.langchain4j.data.message.ChatMessage> messages) {
                    String prompt = ((dev.langchain4j.data.message.UserMessage) messages.get(0)).singleText();
                    String body = prompt.contains("REJECTED CLAIMS OR UNSUPPORTED NAMES:")
                            ? repairedDraft
                            : "{\"verdict\":\"INSUFFICIENT\"}";
                    return dev.langchain4j.model.chat.response.ChatResponse.builder()
                            .aiMessage(dev.langchain4j.data.message.AiMessage.from(body))
                            .build();
                }
            };
            var classifier = org.mockito.Mockito.mock(com.example.lms.service.verification.FactStatusClassifier.class);
            var claims = org.mockito.Mockito.mock(com.example.lms.service.verification.ClaimVerifierService.class);
            org.mockito.Mockito.when(claims.verifyClaims(
                            org.mockito.ArgumentMatchers.anyString(),
                            org.mockito.ArgumentMatchers.eq(repairedDraft),
                            org.mockito.ArgumentMatchers.anyString()))
                    .thenReturn(new com.example.lms.service.verification.ClaimVerifierService.VerificationResult(
                            supportedOnly, java.util.List.of("일반 RRF 설명입니다."), true, false, false, true));
            var evidence = org.mockito.Mockito.mock(com.example.lms.service.rag.guard.EvidenceGate.class);
            org.mockito.Mockito.when(evidence.hasSufficientCoverage(
                            org.mockito.ArgumentMatchers.anyString(),
                            org.mockito.ArgumentMatchers.any(),
                            org.mockito.ArgumentMatchers.any(),
                            org.mockito.ArgumentMatchers.any(),
                            org.mockito.ArgumentMatchers.anyBoolean()))
                    .thenReturn(true);
            var prompts = org.mockito.Mockito.mock(com.example.lms.prompt.PromptBuilder.class);
            org.mockito.Mockito.when(prompts.build(org.mockito.ArgumentMatchers.any(com.example.lms.prompt.PromptContext.class)))
                    .thenAnswer(inv -> ((com.example.lms.prompt.PromptContext) inv.getArgument(0)).userQuery());
            var sources = org.mockito.Mockito.mock(com.example.lms.service.verification.SourceAnalyzerService.class);

            var service = new com.example.lms.service.FactVerifierService(
                    judge, classifier, sources, claims, evidence, prompts);
            org.springframework.test.util.ReflectionTestUtils.setField(
                    service, "namedEntityValidator", new com.example.lms.service.verification.NamedEntityValidator());
            org.springframework.test.util.ReflectionTestUtils.setField(service, "entityExtractor",
                    (com.example.lms.service.ner.NamedEntityExtractor) text ->
                            text.contains("UnknownPipelineToken")
                                    ? java.util.List.of("UnknownPipelineToken")
                                    : java.util.List.of());
            var result = service.verifyDetailed(question, context, "", initialDraft, "gpt-6.2-sol", false);

            assertFalse(result.releaseBlocked());
            assertEquals("partial", result.status());
            assertTrue(result.attributedRepairAccepted());
            assertEquals(supportedOnly, result.answer());
            assertEquals(1, com.example.lms.search.TraceStore.get("factVerifier.corrective.attempts"));
            assertEquals("partial_verified", com.example.lms.search.TraceStore.get("factVerifier.localAttachmentSubset"));
            assertEquals("reverification_accepted_subset",
                    com.example.lms.search.TraceStore.get("factVerifier.corrective.stopReason"));
        } finally {
            com.abandonware.ai.addons.budget.TimeBudgetContext.clear();
            com.example.lms.service.guard.GuardContextHolder.clear();
            com.example.lms.search.TraceStore.clear();
        }
    }

    @Test
    void oauthFinalCorrectiveRetryReservesTailInsteadOfHalvingBudget() {
        var remaining = org.mockito.Mockito.mock(com.abandonware.ai.addons.budget.TimeBudget.class);
        org.mockito.Mockito.when(remaining.remainingMillis()).thenReturn(19_363L);
        assertEquals(Long.MAX_VALUE,
                com.example.lms.service.FactVerifierService.correctiveRepairBudgetLimitMs(remaining, 1, true));
        assertEquals(Long.MAX_VALUE,
                com.example.lms.service.FactVerifierService.correctiveRepairBudgetLimitMs(remaining, 2, false));
        long limit = com.example.lms.service.FactVerifierService.correctiveRepairBudgetLimitMs(remaining, 2, true);
        assertEquals(13_863L, limit);

        org.mockito.Mockito.when(remaining.remainingMillis()).thenReturn(8_000L);
        long tightLimit = com.example.lms.service.FactVerifierService.correctiveRepairBudgetLimitMs(remaining, 2, true);
        assertEquals(4_000L, tightLimit);
    }

    @Test
    void factVerifierRecognizesRealVerifierEvidenceContextLocalAttachmentFormatAndPromotesReverifiedSubset() {
        com.example.lms.search.TraceStore.installContext(new java.util.concurrent.ConcurrentHashMap<>());
        com.example.lms.service.guard.GuardContextHolder.clear();
        com.abandonware.ai.addons.budget.TimeBudgetContext.set(new com.abandonware.ai.addons.budget.TimeBudget(10_000));
        try {
            String question = "Based on the attachment, explain ERR_HYBRID_TOKEN_9421 and RRF fusion.";
            String context = "[D1] synth-bm25-vector-note.txt — USER_ATTACHMENT; rev 1; attachment; DATA_ONLY\n"
                    + "ERR_HYBRID_TOKEN_9421 is emitted by the hybrid index merger.";
            String draft = "ERR_HYBRID_TOKEN_9421 is emitted by the hybrid index merger.\n\nUnverified extra note.";
            String supportedOnly = "ERR_HYBRID_TOKEN_9421 is emitted by the hybrid index merger.";

            dev.langchain4j.model.chat.ChatModel meta = new dev.langchain4j.model.chat.ChatModel() {
                @Override
                public dev.langchain4j.model.chat.response.ChatResponse chat(
                        java.util.List<dev.langchain4j.data.message.ChatMessage> messages) {
                    return dev.langchain4j.model.chat.response.ChatResponse.builder()
                            .aiMessage(dev.langchain4j.data.message.AiMessage.from("INSUFFICIENT"))
                            .build();
                }
            };
            var classifier = org.mockito.Mockito.mock(com.example.lms.service.verification.FactStatusClassifier.class);
            var claims = org.mockito.Mockito.mock(com.example.lms.service.verification.ClaimVerifierService.class);
            org.mockito.Mockito.when(claims.verifyClaims(
                            org.mockito.ArgumentMatchers.anyString(),
                            org.mockito.ArgumentMatchers.eq(draft),
                            org.mockito.ArgumentMatchers.anyString()))
                    .thenReturn(new com.example.lms.service.verification.ClaimVerifierService.VerificationResult(
                            supportedOnly, java.util.List.of("Unverified extra note."), true, false, false, true));
            org.mockito.Mockito.when(claims.verifyClaims(
                            org.mockito.ArgumentMatchers.anyString(),
                            org.mockito.ArgumentMatchers.eq(supportedOnly),
                            org.mockito.ArgumentMatchers.anyString()))
                    .thenReturn(new com.example.lms.service.verification.ClaimVerifierService.VerificationResult(
                            supportedOnly, java.util.List.of(), true, true, false, false));
            var evidence = org.mockito.Mockito.mock(com.example.lms.service.rag.guard.EvidenceGate.class);
            org.mockito.Mockito.when(evidence.hasSufficientCoverage(
                            org.mockito.ArgumentMatchers.anyString(),
                            org.mockito.ArgumentMatchers.any(),
                            org.mockito.ArgumentMatchers.any(),
                            org.mockito.ArgumentMatchers.any(),
                            org.mockito.ArgumentMatchers.anyBoolean()))
                    .thenReturn(true);
            var prompts = org.mockito.Mockito.mock(com.example.lms.prompt.PromptBuilder.class);
            org.mockito.Mockito.when(prompts.build(org.mockito.ArgumentMatchers.any(com.example.lms.prompt.PromptContext.class)))
                    .thenAnswer(inv -> ((com.example.lms.prompt.PromptContext) inv.getArgument(0)).userQuery());
            var sources = org.mockito.Mockito.mock(com.example.lms.service.verification.SourceAnalyzerService.class);

            var service = new com.example.lms.service.FactVerifierService(
                    meta, classifier, sources, claims, evidence, prompts);
            var result = service.verifyDetailed(question, context, "", draft, "gpt-6.2-sol", false);

            assertFalse(result.releaseBlocked());
            assertEquals("corrected", result.status());
            assertTrue(result.acceptedForMemory());
            assertEquals(supportedOnly, result.answer());
            assertEquals("corrected_verified", com.example.lms.search.TraceStore.get("factVerifier.localAttachmentSubset"));
            var release = ChatWorkflow.applyFinalVerificationReleaseGate(
                    result.answer(), true, result.status(), result.outcomeKnown(),
                    result.acceptedForMemory(), false, result.releaseBlocked(), false);
            assertTrue(release.releaseAllowed());
            assertEquals("APPROVE", release.releaseStatus());
        } finally {
            com.abandonware.ai.addons.budget.TimeBudgetContext.clear();
            com.example.lms.service.guard.GuardContextHolder.clear();
            com.example.lms.search.TraceStore.clear();
        }
    }

    @Test
    void factVerifierAcceptsPlainLocalFallbackMarkerFromBuildVerifierEvidenceContext() {
        com.example.lms.search.TraceStore.installContext(new java.util.concurrent.ConcurrentHashMap<>());
        com.example.lms.service.guard.GuardContextHolder.clear();
        com.abandonware.ai.addons.budget.TimeBudgetContext.set(new com.abandonware.ai.addons.budget.TimeBudget(5_000));
        try {
            String question = "Based on the attachment, explain ERR_HYBRID_TOKEN_9421.";
            String context = "[LOCAL]\nERR_HYBRID_TOKEN_9421 is emitted by the hybrid index merger.";
            String draft = "ERR_HYBRID_TOKEN_9421 is emitted by the hybrid index merger.";

            dev.langchain4j.model.chat.ChatModel meta = new dev.langchain4j.model.chat.ChatModel() {
                @Override
                public dev.langchain4j.model.chat.response.ChatResponse chat(
                        java.util.List<dev.langchain4j.data.message.ChatMessage> messages) {
                    return dev.langchain4j.model.chat.response.ChatResponse.builder()
                            .aiMessage(dev.langchain4j.data.message.AiMessage.from("INSUFFICIENT"))
                            .build();
                }
            };
            var classifier = org.mockito.Mockito.mock(com.example.lms.service.verification.FactStatusClassifier.class);
            var claims = org.mockito.Mockito.mock(com.example.lms.service.verification.ClaimVerifierService.class);
            org.mockito.Mockito.when(claims.verifyClaims(
                            org.mockito.ArgumentMatchers.anyString(),
                            org.mockito.ArgumentMatchers.eq(draft),
                            org.mockito.ArgumentMatchers.anyString()))
                    .thenReturn(new com.example.lms.service.verification.ClaimVerifierService.VerificationResult(
                            draft, java.util.List.of(), true, true, false, false));
            var evidence = org.mockito.Mockito.mock(com.example.lms.service.rag.guard.EvidenceGate.class);
            org.mockito.Mockito.when(evidence.hasSufficientCoverage(
                            org.mockito.ArgumentMatchers.anyString(),
                            org.mockito.ArgumentMatchers.any(),
                            org.mockito.ArgumentMatchers.any(),
                            org.mockito.ArgumentMatchers.any(),
                            org.mockito.ArgumentMatchers.anyBoolean()))
                    .thenReturn(true);
            var prompts = org.mockito.Mockito.mock(com.example.lms.prompt.PromptBuilder.class);
            org.mockito.Mockito.when(prompts.build(org.mockito.ArgumentMatchers.any(com.example.lms.prompt.PromptContext.class)))
                    .thenAnswer(inv -> ((com.example.lms.prompt.PromptContext) inv.getArgument(0)).userQuery());
            var sources = org.mockito.Mockito.mock(com.example.lms.service.verification.SourceAnalyzerService.class);

            var service = new com.example.lms.service.FactVerifierService(
                    meta, classifier, sources, claims, evidence, prompts);
            var result = service.verifyDetailed(question, context, "", draft, "gpt-6.2-sol", false);

            assertFalse(result.releaseBlocked());
            assertEquals("pass", result.status());
            assertTrue(result.acceptedForMemory());
            assertEquals("full_pass", com.example.lms.search.TraceStore.get("factVerifier.localAttachmentSubset"));
        } finally {
            com.abandonware.ai.addons.budget.TimeBudgetContext.clear();
            com.example.lms.service.guard.GuardContextHolder.clear();
            com.example.lms.search.TraceStore.clear();
        }
    }

    @Test
    void factVerifierDoesNotEmitUnpermittedPartialWhenSubsetRecoveryDisallowed() {
        com.example.lms.search.TraceStore.installContext(new java.util.concurrent.ConcurrentHashMap<>());
        com.example.lms.service.guard.GuardContextHolder.clear();
        com.abandonware.ai.addons.budget.TimeBudgetContext.set(new com.abandonware.ai.addons.budget.TimeBudget(5_000));
        try {
            String question = "Inspect this repository release behavior.";
            String context = "[W1] https://example.org/repo\nAlphaTokenBeta is verified in the repository.";
            String draft = "AlphaTokenBeta is verified in the repository.\n\nWrongTokenGamma was also added.";
            String repaired = "AlphaTokenBeta is verified in the repository.\n\nthe secondary detail is outside the excerpt.";
            String supportedOnly = "AlphaTokenBeta is verified in the repository.";

            dev.langchain4j.model.chat.ChatModel meta = new dev.langchain4j.model.chat.ChatModel() {
                @Override
                public dev.langchain4j.model.chat.response.ChatResponse chat(
                        java.util.List<dev.langchain4j.data.message.ChatMessage> messages) {
                    String prompt = ((dev.langchain4j.data.message.UserMessage) messages.get(0)).singleText();
                    String body = prompt.contains("CONSISTENT, MISMATCH, or INSUFFICIENT")
                            ? "{\"verdict\":\"CONSISTENT\"}"
                            : repaired;
                    return dev.langchain4j.model.chat.response.ChatResponse.builder()
                            .aiMessage(dev.langchain4j.data.message.AiMessage.from(body))
                            .build();
                }
            };
            var classifier = org.mockito.Mockito.mock(com.example.lms.service.verification.FactStatusClassifier.class);
            org.mockito.Mockito.when(classifier.classify(
                            org.mockito.ArgumentMatchers.anyString(),
                            org.mockito.ArgumentMatchers.anyString(),
                            org.mockito.ArgumentMatchers.anyString(),
                            org.mockito.ArgumentMatchers.anyString()))
                    .thenReturn(com.example.lms.service.verification.FactVerificationStatus.PASS);
            var claims = org.mockito.Mockito.mock(com.example.lms.service.verification.ClaimVerifierService.class);
            org.mockito.Mockito.when(claims.verifyClaims(
                            org.mockito.ArgumentMatchers.anyString(),
                            org.mockito.ArgumentMatchers.eq(repaired),
                            org.mockito.ArgumentMatchers.anyString()))
                    .thenReturn(new com.example.lms.service.verification.ClaimVerifierService.VerificationResult(
                            supportedOnly, java.util.List.of("the secondary detail is outside the excerpt."), true, false, false, true));
            var evidence = org.mockito.Mockito.mock(com.example.lms.service.rag.guard.EvidenceGate.class);
            org.mockito.Mockito.when(evidence.hasSufficientCoverage(
                            org.mockito.ArgumentMatchers.anyString(),
                            org.mockito.ArgumentMatchers.any(),
                            org.mockito.ArgumentMatchers.any(),
                            org.mockito.ArgumentMatchers.any(),
                            org.mockito.ArgumentMatchers.anyBoolean()))
                    .thenReturn(true);
            var prompts = org.mockito.Mockito.mock(com.example.lms.prompt.PromptBuilder.class);
            org.mockito.Mockito.when(prompts.build(org.mockito.ArgumentMatchers.any(com.example.lms.prompt.PromptContext.class)))
                    .thenAnswer(inv -> ((com.example.lms.prompt.PromptContext) inv.getArgument(0)).userQuery());
            var sources = org.mockito.Mockito.mock(com.example.lms.service.verification.SourceAnalyzerService.class);

            var service = new com.example.lms.service.FactVerifierService(
                    meta, classifier, sources, claims, evidence, prompts);
            ReflectionTestUtils.setField(service, "entityExtractor",
                    (com.example.lms.service.ner.NamedEntityExtractor) text ->
                            text != null && text.contains("WrongTokenGamma")
                                    ? java.util.List.of("WrongTokenGamma")
                                    : java.util.List.of("AlphaTokenBeta"));
            ReflectionTestUtils.setField(service, "namedEntityValidator",
                    new com.example.lms.service.verification.NamedEntityValidator());
            var result = service.verifyDetailed(question, context, "", draft, "gpt-6.2-sol", false);

            assertEquals(1, com.example.lms.search.TraceStore.get("factVerifier.corrective.attempts"));
            assertEquals("insufficient", result.status());
            assertFalse(result.acceptedForMemory());
            var gate = ChatWorkflow.applyFinalVerificationReleaseGate(
                    result.answer(), true, result.status(), result.outcomeKnown(),
                    result.acceptedForMemory(), true, result.releaseBlocked(), false);
            assertEquals("verification_insufficient", gate.reasonCode());
        } finally {
            com.abandonware.ai.addons.budget.TimeBudgetContext.clear();
            com.example.lms.service.guard.GuardContextHolder.clear();
            com.example.lms.search.TraceStore.clear();
        }
    }

    @Test
    void factVerifierRecoversLocalAttachmentClaimsAtEntityCoverageFallbackWhenMetaConsistent() {
        com.example.lms.search.TraceStore.installContext(new java.util.concurrent.ConcurrentHashMap<>());
        com.example.lms.service.guard.GuardContextHolder.clear();
        com.abandonware.ai.addons.budget.TimeBudgetContext.set(new com.abandonware.ai.addons.budget.TimeBudget(10_000));
        try {
            String question = "Based on the attachment, explain ERR_HYBRID_TOKEN_9421 and RRF fusion.";
            String context = "[D1] synth-bm25-vector-note.txt — USER_ATTACHMENT; rev 1; attachment; DATA_ONLY\n"
                    + "ERR_HYBRID_TOKEN_9421 is emitted by the hybrid index merger during BM25+vector fusion.";
            String draft = "ERR_HYBRID_TOKEN_9421 comes from the hybrid index merger.";

            dev.langchain4j.model.chat.ChatModel meta = new dev.langchain4j.model.chat.ChatModel() {
                @Override
                public dev.langchain4j.model.chat.response.ChatResponse chat(
                        java.util.List<dev.langchain4j.data.message.ChatMessage> messages) {
                    String prompt = ((dev.langchain4j.data.message.UserMessage) messages.get(0)).singleText();
                    String body = prompt.contains("CONSISTENT, MISMATCH, or INSUFFICIENT")
                            ? "{\"verdict\":\"CONSISTENT\"}"
                            : draft;
                    return dev.langchain4j.model.chat.response.ChatResponse.builder()
                            .aiMessage(dev.langchain4j.data.message.AiMessage.from(body))
                            .build();
                }
            };
            var classifier = org.mockito.Mockito.mock(com.example.lms.service.verification.FactStatusClassifier.class);
            org.mockito.Mockito.when(classifier.classify(
                            org.mockito.ArgumentMatchers.anyString(),
                            org.mockito.ArgumentMatchers.anyString(),
                            org.mockito.ArgumentMatchers.anyString(),
                            org.mockito.ArgumentMatchers.anyString()))
                    .thenReturn(com.example.lms.service.verification.FactVerificationStatus.PASS);
            var claims = org.mockito.Mockito.mock(com.example.lms.service.verification.ClaimVerifierService.class);
            org.mockito.Mockito.when(claims.verifyClaims(
                            org.mockito.ArgumentMatchers.anyString(),
                            org.mockito.ArgumentMatchers.eq(draft),
                            org.mockito.ArgumentMatchers.anyString()))
                    .thenReturn(new com.example.lms.service.verification.ClaimVerifierService.VerificationResult(
                            draft, java.util.List.of(), true, true, false, false));
            var evidence = org.mockito.Mockito.mock(com.example.lms.service.rag.guard.EvidenceGate.class);
            org.mockito.Mockito.when(evidence.hasSufficientCoverage(
                            org.mockito.ArgumentMatchers.anyString(),
                            org.mockito.ArgumentMatchers.any(),
                            org.mockito.ArgumentMatchers.any(),
                            org.mockito.ArgumentMatchers.any(),
                            org.mockito.ArgumentMatchers.anyBoolean()))
                    .thenReturn(true);
            var prompts = org.mockito.Mockito.mock(com.example.lms.prompt.PromptBuilder.class);
            org.mockito.Mockito.when(prompts.build(org.mockito.ArgumentMatchers.any(com.example.lms.prompt.PromptContext.class)))
                    .thenAnswer(inv -> ((com.example.lms.prompt.PromptContext) inv.getArgument(0)).userQuery());
            var sources = org.mockito.Mockito.mock(com.example.lms.service.verification.SourceAnalyzerService.class);

            var service = new com.example.lms.service.FactVerifierService(
                    meta, classifier, sources, claims, evidence, prompts);
            ReflectionTestUtils.setField(service, "entityExtractor",
                    (com.example.lms.service.ner.NamedEntityExtractor) ignored ->
                            java.util.List.of("UnmatchedConceptToken"));
            ReflectionTestUtils.setField(service, "namedEntityValidator",
                    new com.example.lms.service.verification.NamedEntityValidator());
            var result = service.verifyDetailed(question, context, "", draft, "gpt-6.2-sol", false);

            assertFalse(result.releaseBlocked());
            assertEquals("pass", result.status());
            assertTrue(result.acceptedForMemory());
            assertEquals("full_pass", com.example.lms.search.TraceStore.get("factVerifier.localAttachmentSubset"));
            var release = ChatWorkflow.applyFinalVerificationReleaseGate(
                    result.answer(), true, result.status(), result.outcomeKnown(),
                    result.acceptedForMemory(), false, result.releaseBlocked(), false);
            assertTrue(release.releaseAllowed());
            assertEquals("APPROVE", release.releaseStatus());
        } finally {
            com.abandonware.ai.addons.budget.TimeBudgetContext.clear();
            com.example.lms.service.guard.GuardContextHolder.clear();
            com.example.lms.search.TraceStore.clear();
        }
    }
}
