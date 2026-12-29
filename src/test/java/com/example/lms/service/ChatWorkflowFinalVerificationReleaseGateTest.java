package com.example.lms.service;

import com.abandonware.ai.addons.budget.TimeBudgetContext;
import com.example.lms.debug.ai.ChatUsageLedger;
import com.example.lms.ensemble.EnsembleFinalAnswerService;
import com.example.lms.dto.AnswerExecutionTrace;
import com.example.lms.dto.ChatRequestDto;
import com.example.lms.dto.RagEvidenceMetadata;
import com.example.lms.gptsearch.dto.SearchMode;
import com.example.lms.guard.GuardProfileProps;
import com.example.lms.learning.gemini.LearningWriteInterceptor;
import com.example.lms.nlp.QueryDomainClassifier;
import com.example.lms.prompt.StandardPromptBuilder;
import com.example.lms.search.TraceStore;
import com.example.lms.service.guard.EvidenceAwareGuard;
import com.example.lms.service.guard.GuardContextHolder;
import com.example.lms.service.rag.RagEvidenceAttributionService;
import com.example.lms.service.rag.detector.UniversalDomainDetector;
import com.example.lms.service.rag.handler.MemoryHandler;
import com.example.lms.service.rag.handler.MemoryWriteInterceptor;
import com.example.lms.service.rag.pre.QueryContextPreprocessor;
import com.example.lms.service.rag.plan.PlanModelResolver;
import com.example.lms.service.chat.interceptor.UnderstandAndMemorizeInterceptor;
import com.example.lms.service.routing.ModelRouter;
import com.example.lms.service.strategy.DomainStrategyFactory;
import com.example.lms.service.subject.SubjectAnalysis;
import com.example.lms.service.subject.SubjectCategory;
import com.example.lms.service.subject.SubjectResolver;
import com.example.lms.service.postprocess.FinalAnswerPostProcessor;
import com.example.lms.service.postprocess.OutputSanitizer;
import com.example.lms.service.verbosity.SectionSpecGenerator;
import com.example.lms.service.verbosity.VerbosityDetector;
import dev.langchain4j.data.document.Document;
import dev.langchain4j.data.message.AiMessage;
import dev.langchain4j.data.message.ChatMessage;
import dev.langchain4j.data.message.ImageContent;
import dev.langchain4j.data.message.TextContent;
import dev.langchain4j.data.message.UserMessage;
import dev.langchain4j.model.chat.ChatModel;
import dev.langchain4j.model.chat.response.ChatResponse;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.mockito.ArgumentCaptor;
import org.springframework.mock.env.MockEnvironment;
import org.springframework.test.util.ReflectionTestUtils;

import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertInstanceOf;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNotEquals;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertSame;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.Answers.CALLS_REAL_METHODS;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyBoolean;
import static org.mockito.ArgumentMatchers.anyInt;
import static org.mockito.ArgumentMatchers.anyList;
import static org.mockito.ArgumentMatchers.anyMap;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.ArgumentMatchers.nullable;
import static org.mockito.Mockito.atLeastOnce;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;

class ChatWorkflowFinalVerificationReleaseGateTest {
    @Test
    void koreanCitationAdverbBindsToTheRequestedOfficialDocument() {
        assertTrue(ChatWorkflow.requestsAttributedVerificationRepair(
                "Java 21 TreeSet의 순서 규칙을 공식 API에서 찾아 근거 링크와 함께 간단히 설명해 줘."));
        assertTrue(ChatWorkflow.requestsAttributedVerificationRepair(
                "이 공식 문서에서 필드를 확인해 줘. 기본값을 출처와 함께 알려 줘."));
        assertFalse(ChatWorkflow.requestsAttributedVerificationRepair(
                "공식 페이지를 읽어 줘. 개인 블로그 출처와 함께 알려 줘."));
        assertFalse(ChatWorkflow.requestsAttributedVerificationRepair(
                "공식 API 문서에서 인용하지 마. 기본값을 링크와 함께 알려 줘."));
        assertFalse(ChatWorkflow.requestsAttributedVerificationRepair(
                "이 문장을 번역해 줘. ‘공식 자료를 출처와 함께 알려 줘.’"));
    }

    @Test
    void extractingOneLookupDoesNotDiscardAnOptOutFromAnotherClause() {
        String general = "토트백에 챙겨 갈 것 두 가지만 콕 집어 줘.";
        String current = "오늘 원주 해 지는 정확한 시각이랑 ";
        assertNotNull(ChatWorkflow.independentLookupClause(current + general));
        assertNull(ChatWorkflow.independentLookupClause("웹 없이 " + current + general));
        assertNull(ChatWorkflow.independentLookupClause(current + "웹 없이 " + general));
    }

    @Test
    void attachmentInstructionsDistinguishDerivedValuesFromMissingInputs() {
        String source = "attachment:00000000-0000-0000-0000-000000000019";
        var item = new RagEvidenceMetadata("D1", "LOCAL_DOC", "fees.txt", source, null, null, null, 1, 1.0,
                "test", new RagEvidenceMetadata.AttachmentProvenance(source, 1L, "fees.txt", "reference", "line 1"));
        var plain = com.example.lms.prompt.PromptContext.builder()
                .userQuery("첨부 요금표 기준으로 8회 이용 금액을 정수로 표시해 줘.").build();
        var builder = new StandardPromptBuilder();
        String rule = "derive a result only when";
        assertFalse(builder.buildInstructions(plain).contains(rule));
        var attached = plain.toBuilder().evidence(List.of(item)).build();
        assertTrue(builder.buildInstructions(attached).contains(rule));
        String brief = builder.buildInstructions(attached.toBuilder().verbosityHint("brief").minWordCount(0).build());
        assertTrue(brief.contains(rule));
        assertTrue(brief.contains("not specified"));
    }


    @ParameterizedTest
    @ValueSource(strings = {"fence", "inline", "math", "escaped", "appendix", "code-only", "both", "unknown"})
    void completedWebReplyPublishesOnlySourcesCitedInProse(String sample) {
        String first = "The sensor measures relative humidity through a capacitive element.";
        String second = "The controller uses a separate power supply.";
        String body = first + " [W1].";
        String draft = switch (sample) {
            case "fence" -> body + "\n\n" + "```text\n[W2]\n```";
            case "inline" -> body + " The syntax is `[W2]`.";
            case "math" -> body + " The notation is $x_{[W2]}$.";
            case "escaped" -> body + " The literal is \\[W2].";
            case "appendix" -> body + "\n\n### Sources\n- [W2] https://example.org/controller";
            case "code-only" -> first + "\n\n~~~text\n[W2]\n~~~";
            case "both" -> body + " " + second + " [W2].";
            case "unknown" -> first + " [W9].";
            default -> throw new AssertionError(sample);
        };
        var expected = switch (sample) {
            case "both" -> List.of("W1", "W2");
            case "code-only", "unknown" -> List.<String>of();
            default -> List.of("W1");
        };
        var fixture = memoryHoldFixture();
        ReflectionTestUtils.setField(fixture.workflow(), "disambiguationService",
                mock(com.example.lms.service.disambiguation.QueryDisambiguationService.class));
        var preprocessor = (QueryContextPreprocessor) ReflectionTestUtils.getField(fixture.workflow(), "qcPreprocessor");
        when(preprocessor.inferIntent(anyString())).thenReturn("GENERAL");
        ReflectionTestUtils.setField(fixture.workflow(), "hybridTopK", 2);
        for (String field : List.of("keepNBrief", "keepNStd", "keepNDeep", "keepNUltra")) {
            ReflectionTestUtils.setField(fixture.workflow(), field, 2);
        }
        var plate = mock(com.example.lms.artplate.ArtPlateSpec.class);
        when(plate.webTopK()).thenReturn(2);
        when(plate.webBudgetMs()).thenReturn(2_000);
        var plateGate = mock(com.example.lms.artplate.NineArtPlateGate.class);
        when(plateGate.decide(any())).thenReturn(plate);
        ReflectionTestUtils.setField(fixture.workflow(), "nineArtPlateGate", plateGate);
        ReflectionTestUtils.setField(fixture.workflow(), "rescueCount", new java.util.concurrent.atomic.AtomicLong());
        var evidence = List.of(evidence("W1", "WEB", "https://example.org/sensor", null),
                evidence("W2", "WEB", "https://example.org/controller", null));
        var rows = List.of(releaseDoc(evidence.get(0).source(), first), releaseDoc(evidence.get(1).source(), second));
        when(fixture.attribution().promoteForPromptDetailed(anyString(), nullable(List.class),
                nullable(List.class), anyList(), any(), anyBoolean()))
                .thenReturn(promoted(evidence, 2, 2, 0, 0, 0, 0));
        when(fixture.attribution().appendFinalEvidenceAppendix(anyString(), anyList()))
                .thenAnswer(invocation -> new RagEvidenceAttributionService(null, new com.example.lms.service.guard.CitationGate(false), null)
                        .appendFinalEvidenceAppendix(invocation.getArgument(0), invocation.getArgument(1)));
        when(fixture.model().chat(anyList())).thenReturn(recordedReply(draft));

        clearWorkflowState();
        try {
            var request = ChatRequestDto.builder().message("How does the humidity sensor work?")
                    .model("release-gate-recording-fake").maxTokens(256).mode("BALANCED")
                    .memoryMode("OFF").polish(false).searchMode(SearchMode.FORCE_LIGHT).useWebSearch(true)
                    .useRag(false).useVerification(false)
                    .retrievalRequestIntent(new ChatRequestDto.RetrievalRequestIntent(true, false)).build();
            ChatResult result = fixture.workflow().continueChat(request, (ChatWorkflow.WebEvidenceSupplier) ignored -> rows);
            assertTrue(result.content().contains(first), () -> "Release: " + TraceStore.get("finalAnswer.releaseReason"));
            if (List.of("fence", "inline", "math", "escaped", "code-only").contains(sample)) {
                assertTrue(result.content().contains("[W2]"), "literal W2 remains in the reply");
            }
            assertEquals(expected, result.evidenceMetadata().stream().map(RagEvidenceMetadata::marker).toList());
            verifyNoInteractions(fixture.learningWriteInterceptor(), fixture.memoryWriteInterceptor());
        } finally {
            clearWorkflowState();
        }
    }

    @Test
    void retrievalOffCanExplainAConceptButDoesNotReplaceExplicitEvidence() {
        String question = "What is a Bloom filter and when is it useful? Answer in English in two sentences.";
        var request = ChatRequestDto.builder().message(question).searchMode(SearchMode.OFF).useRag(false).build();
        assertTrue(ChatWorkflow.allowsRetrievalOffConceptExplanation(request, question));
        assertFalse(ChatWorkflow.allowsRetrievalOffConceptExplanation(request, "What is the current official price?"));
        assertFalse(ChatWorkflow.allowsRetrievalOffConceptExplanation(request, question + " Cite the official source."));
        assertFalse(ChatWorkflow.allowsRetrievalOffConceptExplanation(request.toBuilder().mode("STRICT").build(), question));
        assertFalse(ChatWorkflow.allowsRetrievalOffConceptExplanation(request.toBuilder().useVerification(true).build(), question));
        assertFalse(ChatWorkflow.allowsRetrievalOffConceptExplanation(request.toBuilder().useRag(true).build(), question));
    }

    @Test
    void keepsVerifiedSubsetAfterRemovingDiagnosticsWithoutAllowingClaimOrSourceChanges() {
        String source = "https://example.com/manual";
        var citation = new RagEvidenceMetadata("W1", "WEB", "Manual", source,
                null, null, null, 1, null, null);
        String body = "The supported limit is 40 [W1](" + source + ").";
        String verified = body + "\n\n[DIAG: internal note]";
        String rendered = new OutputSanitizer().sanitize(verified).content();
        assertEquals(body, rendered.strip());
        assertEquals(List.of(citation), ChatWorkflow.retainVerifiedSubsetCitations(verified, rendered, List.of(citation)));
        assertEquals(List.of(), ChatWorkflow.retainVerifiedSubsetCitations(verified, body.replace("40", "80"), List.of(citation)));
        assertEquals(List.of(), ChatWorkflow.retainVerifiedSubsetCitations(verified, body.replace("/manual", "/other"), List.of(citation)));
    }

    @org.junit.jupiter.api.Test
    void sessionMaterialRecallKeepsMixedAndExplicitEvidenceRequestsOnTheirExistingPath() {
        var recall = ChatRequestDto.builder().sessionId(41L).memoryMode("HYBRID")
                .message("방금 제공한 프로젝트 자료에서 코드명과 최대 전력을 알려 줘. 다른 내용은 생략해 줘.")
                .build();
        assertTrue(ChatWorkflow.isSessionMaterialRecall(recall));
        assertTrue(ChatWorkflow.isSessionMaterialRecall(recall.toBuilder()
                .message("아까 내가 보낸 회의 내용을 요약해 주세요.").build()));
        assertFalse(ChatWorkflow.isSessionMaterialRecall(recall.toBuilder().memoryMode("EPHEMERAL").build()));
        assertFalse(ChatWorkflow.isSessionMaterialRecall(recall.toBuilder().sessionId(null).build()));
        assertFalse(ChatWorkflow.isSessionMaterialRecall(recall.toBuilder().useVerification(true).build()));
        assertFalse(ChatWorkflow.isSessionMaterialRecall(recall.toBuilder().ragAnswerPolicy("evidence_only").build()));
        assertFalse(ChatWorkflow.isSessionMaterialRecall(recall.toBuilder()
                .searchMode(com.example.lms.gptsearch.dto.SearchMode.FORCE_LIGHT).build()));
        assertFalse(ChatWorkflow.isSessionMaterialRecall(recall.toBuilder()
                .message("방금 제공한 자료에서 코드명을 알려 줘. 최신 공식 버전도 검색해 줘.").build()));
        assertFalse(ChatWorkflow.isSessionMaterialRecall(recall.toBuilder()
                .message("방금 제공한 자료에서 코드명과 현재 공식 버전을 알려 줘.").build()));
        for (String mixed : List.of("코드명을 알려 주고 네이버에서 최대 전력을 찾아 알려 줘.",
                "코드명을 알려 줘; 네이버에서 전력값을 알아봐 줘.",
                "코드명을 알려 줘。네이버에서 전력을 알려 줘.",
                "코드명을 말해 주면서 업체 홈페이지에 접속해 최대 전력을 알려 줘.",
                "코드명과 업체 홈페이지를 읽고 최대 전력을 알려 줘.")) {
            assertFalse(ChatWorkflow.isSessionMaterialRecall(recall.toBuilder()
                    .message("방금 제공한 자료에서 " + mixed).build()), mixed);
        }
    }

    @org.junit.jupiter.api.Test
    void recommendationReleaseRequiresEvidenceAboutTheRequestedSubject() {
        var subject = new com.example.lms.util.QueryTypeHeuristics.ScopedEntity("원신", "베스나");
        var changed = new ChatWorkflow.FinalVerificationReleaseDecision(
                "바레사의 파티 조합은 이렇습니다.", "UNVERIFIED", "evidence_unverified_release", true, false, false);
        var guidance = ChatWorkflow.applyRecommendationSubjectRelease(changed, subject, false);
        org.junit.jupiter.api.Assertions.assertEquals("answer_subject_evidence_missing", guidance.reasonCode());
        org.junit.jupiter.api.Assertions.assertTrue(guidance.content().contains("베스나"));
        org.junit.jupiter.api.Assertions.assertFalse(guidance.content().contains("바레사"));
        org.junit.jupiter.api.Assertions.assertFalse(guidance.knowledgeWriteAllowed());

        for (String content : List.of("베스나(바레사)는 이 조합이 좋습니다.",
                "베스나라고 하셨지만 바레사를 기준으로 추천합니다.")) {
            var alias = new ChatWorkflow.FinalVerificationReleaseDecision(
                    content, "UNVERIFIED", "verification_unknown_release", true, false, false);
            org.junit.jupiter.api.Assertions.assertEquals("answer_subject_mismatch",
                    ChatWorkflow.applyRecommendationSubjectRelease(alias, subject, true).reasonCode());
        }

        var verified = new ChatWorkflow.FinalVerificationReleaseDecision(
                "베스나(바람 원소)의 조합은 이렇습니다.", "APPROVE", "verification_approved", true, false, true);
        org.junit.jupiter.api.Assertions.assertSame(verified,
                ChatWorkflow.applyRecommendationSubjectRelease(verified, subject, true));
        assertEquals("answer_subject_evidence_missing",
                ChatWorkflow.applyRecommendationSubjectRelease(verified, subject, false).reasonCode());
    }

    @Test
    void conditionalIdentitySubstitutionIsHeldEvenAfterVerificationApproval() {
        var subject = new com.example.lms.util.QueryTypeHeuristics.ScopedEntity("가상 게임", "네리아");
        for (String status : List.of("APPROVE", "UNVERIFIED", "NOT_REQUIRED")) {
            var substituted = new ChatWorkflow.FinalVerificationReleaseDecision(
                    "네리아가 알드린을 뜻한다면, 알드린 중심 파티를 추천합니다.",
                    status, "draft", true, false, true);
            assertEquals("answer_subject_mismatch",
                    ChatWorkflow.applyRecommendationSubjectRelease(substituted, subject, true).reasonCode());
            var quotedSubstitution = new ChatWorkflow.FinalVerificationReleaseDecision(
                    "‘네리아’가 ‘알드린’을 뜻한다면, 알드린 중심 파티를 추천합니다.",
                    status, "draft", true, false, true);
            assertEquals("answer_subject_mismatch",
                    ChatWorkflow.applyRecommendationSubjectRelease(quotedSubstitution, subject, true).reasonCode());
            for (String prefix : List.of("", "추천 조합: ")) {
                var incidentalMention = new ChatWorkflow.FinalVerificationReleaseDecision(
                        prefix + "알드린 중심 조합은 A·B·C입니다. 참고로 네리아도 플레이할 수 있어요.",
                        status, "draft", true, false, true);
                assertEquals("answer_subject_mismatch",
                        ChatWorkflow.applyRecommendationSubjectRelease(incidentalMention, subject, true).reasonCode());
            }
            for (String content : List.of("네리아(바람 원소)를 중심으로 알드린을 팀원으로 추천합니다.",
                    "우선 네리아 중심 조합은 A·B·C입니다.", "가상 게임 네리아 중심 조합은 A·B·C입니다.")) {
                var teammate = new ChatWorkflow.FinalVerificationReleaseDecision(
                        content, status, "draft", true, false, true);
                assertSame(teammate, ChatWorkflow.applyRecommendationSubjectRelease(teammate, subject, true));
            }
        }
    }

    @Test
    void withheldRecommendationNamesTheRequestedSubjectWithoutChangingReleaseOrMemoryPolicy() {
        var subject = new com.example.lms.util.QueryTypeHeuristics.ScopedEntity("모라", "리세나");
        var withheld = new ChatWorkflow.FinalVerificationReleaseDecision(
                "로베나를 추천합니다. [W1](https://example.org/unbound)", "HOLD",
                "claim_source_binding_unresolved", false, true, false);
        var result = ChatWorkflow.applyRecommendationSubjectRelease(withheld, subject, false);
        assertTrue(result.content().contains("리세나"));
        assertFalse(result.content().contains("로베나"));
        assertFalse(result.content().contains("[W1]"));
        assertEquals(withheld.reasonCode(), result.reasonCode());
        assertFalse(result.releaseAllowed());
        assertFalse(result.knowledgeWriteAllowed());
    }

    @Test
    void provisionalFeatureCriteriaDropUnverifiedVersionsAndPreserveReleaseRestrictions() {
        String query = "언리얼 엔진에서 우선순위별로 꽤 괜찮은 기능이 무엇인가요? 최근 나온 것으로요.";
        var original = ChatWorkflow.applyFinalVerificationReleaseGate("New in 9.87. [W1]", true, "unknown",
                false, false, true, true, false);
        var guidance = ChatWorkflow.provisionalFeatureRelease(original, query, "unknown", false, false);

        assertEquals("verification_provisional_answer", guidance.reasonCode());
        assertEquals("UNVERIFIED", guidance.releaseStatus());
        assertTrue(guidance.content().contains("미리보기"));
        assertFalse(guidance.content().contains("9.87"));
        assertTrue(guidance.releasedEvidence().isEmpty());
        assertFalse(guidance.knowledgeWriteAllowed());
        assertSame(original, ChatWorkflow.provisionalFeatureRelease(original, query, "rejected", false, false));
        assertSame(original, ChatWorkflow.provisionalFeatureRelease(original, "What is the current version?", "unknown", false, false));
        assertSame(original, ChatWorkflow.provisionalFeatureRelease(
                original, "기능 추천하지 마세요. 최신 버전은 무엇인가요?", "unknown", false, false));
    }

    @Test
    void provisionalFeatureCriteriaRequireObservedEmptyRetrievalWhenVerifierSkipped() {
        String query = "언리얼 엔진의 최근 기능 중 무엇을 우선 도입하는 게 좋나요?";
        var original = ChatWorkflow.applyFinalVerificationReleaseGate("New in 9.87.", false, "not_run",
                false, false, true);
        var held = ChatWorkflow.applyFinalVerificationReleaseGate("New in 9.87.", false, "not_run",
                false, false, true, true);

        assertEquals("verification_not_required", original.reasonCode());
        assertSame(held, ChatWorkflow.provisionalFeatureRelease(held, query, "not_run", false, true));
        assertSame(original, ChatWorkflow.provisionalFeatureRelease(original, query, "not_run", false, false));
        var guidance = ChatWorkflow.provisionalFeatureRelease(original, query, "not_run", false, true);
        assertEquals("verification_provisional_answer", guidance.reasonCode());
        assertTrue(guidance.content().contains("미리보기"));
        assertFalse(guidance.content().contains("9.87"));
        assertTrue(guidance.releasedEvidence().isEmpty());
        assertFalse(guidance.knowledgeWriteAllowed());
    }

    @Test
    void unavailableRecoveredVerificationCanReleaseIndependentFeatureCriteria() {
        String query = "언리얼 엔진에서 우선순위별로 꽤 괜찮은 기능이 무엇인가요? 최근 나온 것으로요.";
        var rejected = ChatWorkflow.applyFinalVerificationReleaseGate("New in 9.87. [W1]", true, "rejected",
                true, false, true);
        var bindingHold = ChatWorkflow.applyFinalVerificationReleaseGate("New in 9.87. [W1]", true, "rejected",
                true, false, true, true);

        assertSame(rejected, ChatWorkflow.provisionalFeatureRelease(rejected, query, "rejected", false, false, false));
        assertSame(bindingHold, ChatWorkflow.provisionalFeatureRelease(bindingHold, query, "rejected", false, false, true));
        var guidance = ChatWorkflow.provisionalFeatureRelease(rejected, query, "rejected", false, false, true);
        assertEquals("verification_provisional_answer", guidance.reasonCode());
        assertTrue(guidance.content().contains("미리보기"));
        assertFalse(guidance.content().contains("9.87"));
        assertFalse(guidance.content().contains("[W1]"));
        assertTrue(guidance.releasedEvidence().isEmpty());
        assertFalse(guidance.knowledgeWriteAllowed());
    }

    @Test
    void teamGuidanceReplacesBlockedDraftWithIndependentUnverifiedContent() {
        String request = "원신에서 가상별이랑 좋은 조합이 뭐냐?";
        String unsupportedDraft = "다른 캐릭터의 확인되지 않은 스킬 설명. [W1](https://example.org/unbound)";
        var original = ChatWorkflow.applyFinalVerificationReleaseGate(unsupportedDraft, true, "unknown",
                false, false, true, true, false);
        var candidate = ChatWorkflow.provisionalTeamRelease(original, request, null, "unknown", false, false);

        assertEquals("HOLD", original.releaseStatus());
        assertEquals("claim_source_binding_unresolved", original.reasonCode());
        assertEquals("UNVERIFIED", candidate.releaseStatus());
        assertEquals("verification_provisional_answer", candidate.reasonCode());
        assertTrue(candidate.releaseAllowed());
        assertFalse(candidate.knowledgeWriteAllowed());
        assertTrue(candidate.releasedEvidence().isEmpty());
        assertTrue(candidate.content().contains("지원 역할이라면"));
        assertTrue(candidate.content().contains("가상별"));
        assertTrue(FollowUpTopicCarryoverHelper.isFinalVerificationNotice(candidate.content()));
        assertFalse(candidate.content().contains("다른 캐릭터"));
        assertFalse(candidate.content().contains("https://"));
        var correctedSubject = new com.example.lms.util.QueryTypeHeuristics.ScopedEntity("", "새이름");
        var followup = ChatWorkflow.provisionalTeamRelease(original, "그럼 조합은?", correctedSubject,
                "unknown", false, false);
        assertTrue(followup.content().contains("새이름"));
        assertFalse(followup.content().contains("가상별"));

        assertSame(original, ChatWorkflow.provisionalTeamRelease(original, request, null, "rejected", false, false));
        assertSame(original, ChatWorkflow.provisionalTeamRelease(original, request, null, "pass", true, false));
        assertSame(original, ChatWorkflow.provisionalTeamRelease(original, "원신 가상별은 누구야?", null, "unknown", false, false));
    }

    @Test
    void teamGuidanceHandlesJudgeOutageAndInsufficientEvidence() {
        String question = "What is a good team for the fictional character Testwing?";
        var unavailable = ChatWorkflow.applyFinalVerificationReleaseGate("Failed draft", true, "fail_soft",
                false, false, true, false, false);
        var insufficient = ChatWorkflow.applyFinalVerificationReleaseGate("Failed draft", true, "insufficient",
                true, false, false, false, false);
        for (var original : List.of(unavailable, insufficient)) {
            String verdict = original == unavailable ? "fail_soft" : "insufficient";
            var candidate = ChatWorkflow.provisionalTeamRelease(original, question, null, verdict, false, false);
            assertEquals("verification_provisional_answer", candidate.reasonCode());
            assertTrue(candidate.content().startsWith("[Provisional answer"));
            assertFalse(candidate.content().contains("Failed draft"));
            assertFalse(candidate.knowledgeWriteAllowed());
        }
    }

    @Test
    void teamGuidanceForEmptyRetrievalNeedsAnExplicitNoEvidenceDecision() {
        String question = "원신에서 테스트별 추천 파티가 뭐야?";
        var notRun = ChatWorkflow.applyFinalVerificationReleaseGate("Unchecked alternate character details", false,
                "not_run", false, false, false, false, false);

        assertSame(notRun, ChatWorkflow.provisionalTeamRelease(notRun, question, null, "not_run", false, false));
        var emptyEvidence = ChatWorkflow.provisionalTeamRelease(notRun, question, null, "not_run", false, true);
        assertEquals("verification_provisional_answer", emptyEvidence.reasonCode());
        assertFalse(emptyEvidence.content().contains("alternate character"));
        assertFalse(emptyEvidence.knowledgeWriteAllowed());
    }

    @ParameterizedTest
    @org.junit.jupiter.params.provider.CsvSource({"false,false", "true,false", "true,true"})
    void workflowPublishesOnlyProvisionalGuidanceForTeamQueries(boolean hasRetrievedPassage, boolean strict) {
        MemoryHoldFixture fixture = memoryHoldFixture();
        ReflectionTestUtils.setField(fixture.workflow(), "env", new MockEnvironment());
        ReflectionTestUtils.setField(fixture.workflow(), "verificationEnabled", true);
        var preprocessor = (QueryContextPreprocessor) ReflectionTestUtils.getField(fixture.workflow(), "qcPreprocessor");
        when(preprocessor.inferIntent(anyString())).thenReturn("GENERAL");
        when(fixture.attribution().appendFinalEvidenceAppendix(anyString(), anyList()))
                .thenAnswer(invocation -> invocation.getArgument(0));
        String draft = "A draft with unsupported alternate character details.";
        when(fixture.model().chat(anyList())).thenReturn(ChatResponse.builder().aiMessage(AiMessage.from(draft)).build());
        when(fixture.verifier().verifyDetailed(anyString(), nullable(String.class), nullable(String.class),
                anyString(), anyString(), anyBoolean())).thenReturn(
                        new FactVerifierService.DetailedVerificationResult(draft, "unknown", false, false, false, true));
        when(fixture.verifier().verifyDetailed(anyString(), nullable(String.class), nullable(String.class),
                anyString(), anyString(), anyBoolean(), anyMap(), anyBoolean(), anyBoolean(), anyBoolean()))
                .thenReturn(new FactVerifierService.DetailedVerificationResult(draft, "unknown", false, false, false, true));
        var plate = mock(com.example.lms.artplate.ArtPlateSpec.class);
        when(plate.webTopK()).thenReturn(2);
        when(plate.webBudgetMs()).thenReturn(2_000);
        var plateGate = mock(com.example.lms.artplate.NineArtPlateGate.class);
        when(plateGate.decide(any())).thenReturn(plate);
        ReflectionTestUtils.setField(fixture.workflow(), "nineArtPlateGate", plateGate);
        ReflectionTestUtils.setField(fixture.workflow(), "rescueCount", new java.util.concurrent.atomic.AtomicLong());
        ReflectionTestUtils.setField(fixture.workflow(), "emptyTopDocsCount", new java.util.concurrent.atomic.AtomicLong());
        ReflectionTestUtils.setField(fixture.workflow(), "disambiguationService",
                mock(com.example.lms.service.disambiguation.QueryDisambiguationService.class));

        clearWorkflowState();
        try {
            String query = "원신에서 테스트별이랑 좋은 조합이 뭐냐?" + (strict ? " /strict" : "");
            var request = ChatRequestDto.builder().message(query)
                    .model("release-gate-recording-fake").maxTokens(256).mode("FACT").polish(false)
                    .memoryMode("FULL").executionMode(com.example.lms.domain.enums.ExecutionMode.AUTO)
                    .searchMode(SearchMode.FORCE_LIGHT).useWebSearch(true).useRag(false).useVerification(true).build();
            var docs = hasRetrievedPassage ? List.of(releaseDoc("https://example.org/character",
                    "Synthetic game source with no supported pair for the requested character."))
                    : List.<dev.langchain4j.rag.content.Content>of();
            ChatResult result = fixture.workflow().continueChat(request,
                    (ChatWorkflow.WebEvidenceSupplier) ignored -> docs);

            if (strict) {
                assertEquals("HOLD", TraceStore.get("finalAnswer.releaseStatus"));
                assertEquals("claim_source_binding_unresolved", TraceStore.get("finalAnswer.releaseReason"));
                assertFalse(NoEvidenceChatFallback.isProvisionalAnswer(result.content()));
                return;
            }
            assertEquals("UNVERIFIED", TraceStore.get("finalAnswer.releaseStatus"),
                    () -> String.valueOf(TraceStore.get("finalAnswer.releaseReason")));
            assertEquals("verification_provisional_answer", TraceStore.get("finalAnswer.releaseReason"));
            assertEquals(false, TraceStore.get("finalAnswer.memorySaveAllowed"));
            assertEquals(hasRetrievedPassage, TraceStore.get("finalAnswer.originalVerificationReleaseBlocked"));
            assertTrue(NoEvidenceChatFallback.isProvisionalAnswer(result.content()));
            assertTrue(result.content().contains("테스트별"));
            assertFalse(result.content().contains("alternate character"));
            assertTrue(result.evidenceMetadata().isEmpty());
            verifyNoInteractions(fixture.learningWriteInterceptor(), fixture.memoryWriteInterceptor());
        } finally {
            clearWorkflowState();
        }
    }

    @Test
    void attachmentRecallUsesOnlyContiguousUserAssignmentsAndKeepsAssistantExamplesOut() {
        String first = "프로젝트명은 테스트별이고 마감은 8월 2일이야. 첨부 메모에서 검수코드 값을 찾아줘.";
        String correction = "프로젝트명과 검수코드는 그대로, 마감만 8월 11일로 기억해줘.";
        String recall = "그 세 값을 같은 순서로 한 줄만 다시 말해줘.";
        var firstTurn = new ChatHistoryService.RecentHistoryTurn(1L, "user", first, 0);
        var correctionTurn = new ChatHistoryService.RecentHistoryTurn(2L, "user", correction, 1);
        var modelExample = new ChatHistoryService.RecentHistoryTurn(3L, "assistant",
                "Example:\nUser: 프로젝트명은 방해이고 마감은 8월 23일이야.", 2);
        var newTopic = new ChatHistoryService.RecentHistoryTurn(4L, "user", "Java record를 설명해줘.", 3);
        String recalled = ChatWorkflow.previousAttachmentFieldRequest(recall,
                List.of(firstTurn, correctionTurn, modelExample));
        assertEquals("프로젝트명은 테스트별이고 마감은 8월 11일입니다. 첨부에서 검수코드 값을 알려줘.", recalled);
        var deadlineField = (java.util.regex.Pattern) ReflectionTestUtils.getField(
                ChatWorkflow.class, "LOCAL_DEADLINE_ASSIGNMENT");
        assertEquals("8월 11일", ReflectionTestUtils.invokeMethod(
                ChatWorkflow.class, "capturedUserField", deadlineField, recalled));
        assertNull(ChatWorkflow.previousAttachmentFieldRequest(recall, List.of(firstTurn, correctionTurn, newTopic)));
        assertEquals(1, modelExample.formattedLine().lines().count());
    }

    @org.junit.jupiter.api.Test
    void selectsOnlyOneLiteralCodeFromRelevantAttachmentSpans() {
        var fieldQuery = "첨부된 문서에서 검수코드를 찾고 마감과 함께 알려줘";
        org.junit.jupiter.api.Assertions.assertEquals("GAMMA-302", ChatWorkflow.attachmentAcceptanceCode(
                fieldQuery, java.util.List.of("Synthetic fixture", "검수 코드: GAMMA-302")));
        org.junit.jupiter.api.Assertions.assertEquals("GAMMA-302", ChatWorkflow.attachmentAcceptanceCode(
                "첨부 파일에 적힌 검수 코드를 파일 내용만 보고 그대로 적어줘.",
                java.util.List.of("검수 코드: GAMMA-302")));
        org.junit.jupiter.api.Assertions.assertTrue(ChatWorkflow.attachmentAcceptanceCode(
                "검수 코드를 첨부 문서 내용만 보고 말하지 마.", java.util.List.of("검수 코드: GAMMA-302")).isBlank());
        org.junit.jupiter.api.Assertions.assertTrue(ChatWorkflow.attachmentAcceptanceCode(
                fieldQuery, java.util.List.of("검수코드: GAMMA-302", "검수 코드: GAMMA-303")).isBlank());
        org.junit.jupiter.api.Assertions.assertTrue(ChatWorkflow.attachmentAcceptanceCode(
                fieldQuery, java.util.List.of("다른 코드: GAMMA-302", "예시 검수코드: GAMMA-303")).isBlank());
        org.junit.jupiter.api.Assertions.assertTrue(ChatWorkflow.attachmentAcceptanceCode(
                "Java record의 생성자는?", java.util.List.of("검수코드: GAMMA-302")).isBlank());
        org.junit.jupiter.api.Assertions.assertTrue(ChatWorkflow.attachmentAcceptanceCode(
                "첨부 메모에서 검수코드는 제외하고 제목만 알려줘.", java.util.List.of("검수코드: GAMMA-302")).isBlank());
        org.junit.jupiter.api.Assertions.assertTrue(ChatWorkflow.attachmentAcceptanceCode(
                "What is the acceptance code? Do not show it.", java.util.List.of("Acceptance code: GAMMA-302")).isBlank());
    }

    private static final String CURRENT_RELEASE = "What is the latest stable ExampleKit release today?";

    @Test
    void recoversTheAdmittedPublishedOverviewWhenTheReleasedSubsetHasNoSourceBinding() {
        String question = "원신에서 베스나가 뭐야?";
        var registry = new com.example.lms.service.rag.knowledge.UniversalLoreRegistry();
        registry.loadAll();
        var turn = registry.resolveCharacterTurn(question, List.of()).orElseThrow();
        var catalog = new RagEvidenceMetadata("D1", "LOCAL_DOC", "Catalog",
                turn.character().getSourceUrl(), null, null, null, 1, null, null);
        String draft = "베스나는 원신에서 등장하는 캐릭터로 여러 전투 능력을 갖고 있습니다. "
                + "게임에서는 편성에 따라 다른 캐릭터와 역할을 분담하는 식으로 활용됩니다.";
        var released = new ChatWorkflow.FinalVerificationReleaseDecision(draft, "UNVERIFIED",
                "verification_supported_subset", true, false, false);

        String published = ChatWorkflow.recoverPublishedCharacter(
                question, turn, released, false, catalog, List.of(catalog)).orElseThrow();
        assertTrue(turn.character().document().text().startsWith(published));
        assertTrue(published.contains("겨울군 사령관"));
        assertFalse(published.contains(draft));
        assertTrue(ChatWorkflow.recoverPublishedCharacter(
                question, turn, released, false, null, List.of()).isEmpty());
        assertTrue(ChatWorkflow.recoverPublishedCharacter(
                "원신에서 베스나 출시 일정은?", turn, released, false, catalog, List.of(catalog)).isEmpty());

        var verified = new ChatWorkflow.FinalVerificationReleaseDecision(draft + " [D1]", "VERIFIED",
                "verification_accepted", true, false, true);
        assertTrue(ChatWorkflow.recoverPublishedCharacter(
                question, turn, verified, false, catalog, List.of(catalog)).isEmpty());
    }

    @Test
    void acceptedCharacterDetailCanCiteAnotherAdmittedPublication() {
        var catalog = new RagEvidenceMetadata("D1", "LOCAL_DOC", "Catalog",
                "https://example.org/catalog", null, null, null, 1, null, null);
        var web = currentReleaseSource("W1", "https://example.org/publication");
        String detailed = "A sourced mechanism. [W1](https://example.org/publication)";
        var accepted = ChatWorkflow.applyFinalVerificationReleaseGate(detailed, true, "pass",
                true, true, false, false, false);
        assertTrue(ChatWorkflow.canKeepCharacterDetail(accepted, false, catalog, List.of(catalog, web)));
        assertFalse(ChatWorkflow.canKeepCharacterDetail(accepted, true, catalog, List.of(catalog, web)));
        assertFalse(ChatWorkflow.canKeepCharacterDetail(accepted, false, catalog, List.of(catalog)));
        assertFalse(ChatWorkflow.canKeepCharacterDetail(accepted, false, catalog, List.of(catalog,
                currentReleaseSource("W1", "https://example.org/unrelated"))));

        for (String nonCitation : List.of("![W1](https://example.org/publication)",
                "`[W1](https://example.org/publication)`",
                "```markdown\n[W1](https://example.org/publication)\n```",
                "~~~\n[W1](https://example.org/publication)",
                "<!-- [W1](https://example.org/publication) -->",
                "> ~~~\n> [W1](https://example.org/publication)",
                "\\[W1](https://example.org/publication)",
                "[background](https://example.net/ \"[W1](https://example.org/publication)\")",
                "![graphic](https://example.net/ \"[W1](https://example.org/publication)\")",
                ">     [W1](https://example.org/publication)",
                "\\([W1](https://example.org/publication)\\)",
                "\\[\n[W1](https://example.org/publication)\n\\]",
                "  \t[W1](https://example.org/publication)")) {
            var withExample = ChatWorkflow.applyFinalVerificationReleaseGate("Example only.\n" + nonCitation,
                    true, "pass", true, true, false, false, false);
            assertFalse(ChatWorkflow.canKeepCharacterDetail(withExample, false, catalog, List.of(catalog, web)));
        }

        var unknown = ChatWorkflow.applyFinalVerificationReleaseGate(detailed, true, "unknown",
                false, false, true, false, false);
        assertFalse(ChatWorkflow.canKeepCharacterDetail(unknown, false, catalog, List.of(catalog, web)));
    }
    private static final String EXACT_OFFICIAL_CITATION_REQUEST =
            "스커크가 베스나의 공식 추천 조합이라는 주장에 대해 서로 다른 공식 원문 두 곳을 인용해. "
                    + "원문에서 확인이 안 되면 본문을 보류해.";

    @Test
    void retainedVerifiedSubsetDetachesOnlyKnownSourcesAndRespectsStrictRelease() {
        String url = "https://example.org/profile";
        String claim = "The curated records describe a virtual artist.";
        var evidence = List.of(currentReleaseSource("W1", url));
        String detached = ChatWorkflow.detachVerifiedSubsetWebCitations(claim + " [W1](" + url + ")", evidence);
        var ordinary = ChatWorkflow.applyFinalVerificationReleaseGate(
                detached, true, "partial", true, false, false, false, true);
        assertTrue(ordinary.releaseAllowed());
        assertFalse(ordinary.knowledgeWriteAllowed());
        assertEquals("verification_supported_subset", ordinary.reasonCode());
        assertEquals(claim, ordinary.content());

        var strict = ChatWorkflow.applyFinalVerificationReleaseGate(
                detached, true, "partial", true, false, false, false, false);
        assertFalse(strict.releaseAllowed());

        String mismatched = ChatWorkflow.detachVerifiedSubsetWebCitations(
                claim + " [W1](https://example.org/other)", evidence);
        var unbound = ChatWorkflow.applyFinalVerificationReleaseGate(
                mismatched, true, "partial", true, false, false, false, true);
        assertFalse(unbound.releaseAllowed());
    }

    @Test
    void finalEvidencePolicyPreservesVerifiedSubsetOnlyForOrdinaryRequests() {
        var subset = ChatWorkflow.applyFinalVerificationReleaseGate(
                "The curated records describe a virtual artist.",
                true, "partial", true, false, false, false, true);

        for (var state : List.of(ChatWorkflow.EvidenceReleaseState.METADATA_INCOMPLETE,
                ChatWorkflow.EvidenceReleaseState.CONFIRMED_EMPTY)) {
            var ordinary = ChatWorkflow.applyEvidenceReleasePolicy(subset, state, false, false);
            assertEquals("verification_supported_subset", ordinary.reasonCode(), state.name());
            assertEquals(subset.content(), ordinary.content());
            assertTrue(ordinary.releaseAllowed());
            assertFalse(ordinary.knowledgeWriteAllowed());
            assertFalse(ChatWorkflow.applyEvidenceReleasePolicy(subset, state, true, false).releaseAllowed());
            assertFalse(ChatWorkflow.applyEvidenceReleasePolicy(
                    subset, state, false, false, true, null, null).releaseAllowed());
        }
    }

    @Test
    void currentReleaseFallbackDoesNotPrintHistoricalOrUnrelatedExcerpts() {
        var history = releaseDoc("https://example.org/releases/2-1",
                "ExampleKit 2.1.0 was first released in October 2025. The old cache used a global lock.");
        var differentProduct = releaseDoc("https://example.org/other",
                "The latest stable version of OtherKit is 4.0.1.");

        var answer = NoEvidenceChatFallback.orEvidenceFallback(CURRENT_RELEASE, "model", true,
                java.util.List.of(history, differentProduct), java.util.List.of(), java.util.List.of(),
                "2.1.0 uses a global lock.", java.util.List.of(currentReleaseSource("W1", "https://example.org/releases/2-1"),
                        currentReleaseSource("W2", "https://example.org/other")));

        assertTrue(answer.content().contains("couldn't verify the current release"));
        assertFalse(answer.content().contains("2.1.0"));
        assertFalse(answer.content().contains("global lock"));
        assertTrue(answer.evidenceMetadata().isEmpty());
    }

    @Test
    void currentReleaseFallbackKeepsOnlyExactlyBoundCurrentFact() {
        String url = "https://example.org/downloads";
        var current = releaseDoc(url,
                "The latest stable version of ExampleKit is 2.4.1. The cache migration takes three weeks.");
        var metadata = currentReleaseSource("W1", url);

        var answer = NoEvidenceChatFallback.orEvidenceFallback(CURRENT_RELEASE, "model", true,
                java.util.List.of(current), java.util.List.of(), java.util.List.of(),
                "2.4.1 Optional cache migration takes three weeks.", java.util.List.of(metadata));

        assertTrue(answer.content().contains("2.4.1"));
        assertTrue(answer.content().contains("[W1]"));
        assertFalse(answer.content().contains("migration"));
        assertEquals(java.util.List.of(metadata), answer.evidenceMetadata());
    }

    @Test
    void currentReleaseFallbackOmitsClaimsAfterEmptySearch() {
        var answer = NoEvidenceChatFallback.orEvidenceFallback(CURRENT_RELEASE, "model", true,
                java.util.List.of(), java.util.List.of(), java.util.List.of(), "2.1.0 is current.", java.util.List.of());

        assertTrue(answer.content().contains("couldn't verify the current release"));
        assertFalse(answer.content().contains("2.1.0"));
        assertTrue(answer.evidenceMetadata().isEmpty());
    }

    private static dev.langchain4j.rag.content.Content releaseDoc(String url, String text) {
        return dev.langchain4j.rag.content.Content.from(dev.langchain4j.data.segment.TextSegment.from(
                text, dev.langchain4j.data.document.Metadata.from("url", url)));
    }

    @Test
    void currentReleaseFallbackUsesOnlyTheRequestedSource() {
        String official = "https://examplekit.dev/releases";
        String unrelated = "https://otherkit.dev/claim";
        var answer = NoEvidenceChatFallback.orEvidenceFallback(CURRENT_RELEASE + " Official source examplekit.dev.",
                "model", true, java.util.List.of(releaseDoc(official, "ExampleKit 2.1.0 was released in 2025."),
                        releaseDoc(unrelated, "The latest stable version of ExampleKit is 8.9.1.")),
                java.util.List.of(), java.util.List.of(), "8.9.1", java.util.List.of(
                        currentReleaseSource("W1", official), currentReleaseSource("W2", unrelated)));
        assertTrue(answer.content().contains("couldn't verify the current release"));
        assertFalse(answer.content().contains("8.9.1"));
        assertTrue(answer.evidenceMetadata().isEmpty());
    }

    @Test
    void currentReleaseFallbackDoesNotTreatMirrorsAsIndependentConfirmation() {
        String official = "https://examplekit.dev/releases";
        String conflicting = "https://examplekit.dev/notes";
        String mirror1 = "https://mirror-one.example.org/examplekit";
        String mirror2 = "https://mirror-two.example.org/examplekit";
        var stale = releaseDoc(official, "ExampleKit 2.1.0 was released in 2025.");
        String copiedClaim = "The latest stable version of ExampleKit is 2.1.0.";
        var copies = List.of(stale, releaseDoc(mirror1, copiedClaim), releaseDoc(mirror2, copiedClaim));
        var officialSource = currentReleaseSource("W1", official);
        var metadata = List.of(officialSource, currentReleaseSource("W2", mirror1),
                currentReleaseSource("W3", mirror2), currentReleaseSource("W4", conflicting));
        String question = CURRENT_RELEASE + " Official source examplekit.dev.";

        var before = NoEvidenceChatFallback.orEvidenceFallback(question, "model", true,
                copies, List.of(), List.of(), copiedClaim, metadata);
        assertTrue(before.content().contains("couldn't verify the current release"));
        assertTrue(before.evidenceMetadata().isEmpty());

        var withFresh = new java.util.ArrayList<>(copies);
        withFresh.add(releaseDoc(official, "The latest stable version of ExampleKit is 2.4.1."));
        var supported = NoEvidenceChatFallback.orEvidenceFallback(question, "model", true,
                withFresh, List.of(), List.of(), copiedClaim, metadata);
        assertTrue(supported.content().contains("2.4.1"));
        assertFalse(supported.content().contains("2.1.0"));
        assertEquals(List.of(officialSource), supported.evidenceMetadata());

        withFresh.add(releaseDoc(conflicting, "The latest stable version of ExampleKit is 2.4.2."));
        var conflict = NoEvidenceChatFallback.orEvidenceFallback(question, "model", true,
                withFresh, List.of(), List.of(), copiedClaim, metadata);
        assertTrue(conflict.content().contains("couldn't verify the current release"));
        assertTrue(conflict.evidenceMetadata().isEmpty());
    }

    @Test
    void currentReleaseFallbackDistinguishesStabilityAndTemporalSuffix() {
        String url = "https://examplekit.dev/releases";
        String question = "What is the latest stable version of ExampleKit today?";
        var weak = releaseDoc(url, "The latest version of ExampleKit is 2.4.1.");
        var stable = releaseDoc(url, "The latest stable version of ExampleKit is 2.4.1.");
        var evidence = java.util.List.of(currentReleaseSource("W1", url));
        var unresolved = NoEvidenceChatFallback.orEvidenceFallback(question, "model", true,
                java.util.List.of(weak), java.util.List.of(), java.util.List.of(), "", evidence);
        assertFalse(unresolved.content().contains("2.4.1"));
        var supported = NoEvidenceChatFallback.orEvidenceFallback(question, "model", true,
                java.util.List.of(stable), java.util.List.of(), java.util.List.of(), "", evidence);
        assertTrue(supported.content().contains("2.4.1"));
    }

    private static RagEvidenceMetadata currentReleaseSource(String marker, String url) {
        return new RagEvidenceMetadata(marker, "WEB", "Release", url, null, null, null, 1, null, null);
    }

    @Test
    void currentReleaseFallbackDoesNotUseTodaysVersionForHistoricalDate() {
        String url = "https://examplekit.dev/releases";
        var current = releaseDoc(url, "The latest stable version of ExampleKit is 2.4.1.");
        var answer = NoEvidenceChatFallback.orEvidenceFallback(
                "What is the latest stable ExampleKit release as  of January 1, 2024?",
                "model", true, java.util.List.of(current), java.util.List.of(), java.util.List.of(),
                "2.4.1", java.util.List.of(currentReleaseSource("W1", url)));

        assertTrue(answer.content().contains("requested date"));
        assertFalse(answer.content().contains("2.4.1"));
        assertTrue(answer.evidenceMetadata().isEmpty());
    }

    @Test
    void releaseSummaryRequestKeepsItsEstablishedFallback() {
        String url = "https://examplekit.dev/releases";
        var current = releaseDoc(url, "The latest stable version of ExampleKit is 2.4.1.");
        var answer = NoEvidenceChatFallback.orEvidenceFallback("Can you summarize the latest ExampleKit release?",
                "model", true, java.util.List.of(current), java.util.List.of(), java.util.List.of(),
                "ExampleKit updates its cache protocol.", java.util.List.of(currentReleaseSource("W1", url)));

        assertEquals("ExampleKit updates its cache protocol.", answer.content());
    }

    @ParameterizedTest
    @ValueSource(strings = {"optional", "explicit-verification", "promoted", "latest", "fact-check",
            "strict", "abstention", "negated-word-count"})
    void unpromotedWebTextDoesNotTriggerOptionalVerificationForAtomicReply(String variant) {
        MemoryHoldFixture fixture = memoryHoldFixture();
        ReflectionTestUtils.setField(fixture.workflow(), "verificationEnabled", true);
        ReflectionTestUtils.setField(fixture.workflow(), "hybridTopK", 5);
        for (String field : List.of("keepNBrief", "keepNStd", "keepNDeep", "keepNUltra")) {
            ReflectionTestUtils.setField(fixture.workflow(), field, 5);
        }
        var plate = mock(com.example.lms.artplate.ArtPlateSpec.class);
        when(plate.webTopK()).thenReturn(5);
        when(plate.vecTopK()).thenReturn(5);
        when(plate.webBudgetMs()).thenReturn(2_000);
        var plateGate = mock(com.example.lms.artplate.NineArtPlateGate.class);
        when(plateGate.decide(any())).thenReturn(plate);
        ReflectionTestUtils.setField(fixture.workflow(), "nineArtPlateGate", plateGate);
        ReflectionTestUtils.setField(fixture.workflow(), "env", new MockEnvironment());
        ReflectionTestUtils.setField(fixture.workflow(), "disambiguationService",
                mock(com.example.lms.service.disambiguation.QueryDisambiguationService.class));
        ReflectionTestUtils.setField(fixture.workflow(), "rescueCount", new java.util.concurrent.atomic.AtomicLong());
        var preprocessor = (QueryContextPreprocessor) ReflectionTestUtils.getField(fixture.workflow(), "qcPreprocessor");
        when(preprocessor.inferIntent(anyString())).thenReturn("GENERAL");
        var rag = mock(com.example.lms.service.rag.LangChainRAGService.class);
        when(rag.asContentRetriever(nullable(String.class))).thenReturn(query -> List.of());
        ReflectionTestUtils.setField(fixture.workflow(), "ragSvc", rag);
        String locator = "https://example.org/astronomy/fixture";
        var snippet = dev.langchain4j.rag.content.Content.from(dev.langchain4j.data.segment.TextSegment.from(
                "지구의 자연 위성 이름은 달입니다.", dev.langchain4j.data.document.Metadata.from(
                        Map.of("url", locator, "kind", "WEB"))));
        var promotion = "promoted".equals(variant)
                ? promoted(List.of(evidence("W1", "WEB", locator, null)), 1, 1, 0, 0, 0, 0)
                : new RagEvidenceAttributionService.PromotionResult(
                        RagEvidenceAttributionService.PromotionStatus.CONFIRMED_EMPTY,
                        RagEvidenceAttributionService.PromotionReason.CITATION_GATE_BLOCKED,
                        List.of(), 1, 1, 0, 0, 0, 0);
        when(fixture.attribution().promoteForPromptDetailed(anyString(), nullable(List.class),
                nullable(List.class), anyList(), any(), anyBoolean())).thenReturn(promotion);
        when(fixture.attribution().appendFinalEvidenceAppendix(anyString(), anyList()))
                .thenAnswer(invocation -> invocation.getArgument(0));
        when(fixture.model().chat(anyList())).thenReturn(recordedReply("abstention".equals(variant) ? "Unknown" : "달"));
        var verification = new FactVerifierService.DetailedVerificationResult("달", "pass", true, true);
        when(fixture.verifier().verifyDetailed(anyString(), nullable(String.class), nullable(String.class),
                anyString(), anyString(), anyBoolean())).thenReturn(verification);
        when(fixture.verifier().verifyDetailed(anyString(), nullable(String.class), nullable(String.class),
                anyString(), anyString(), anyBoolean(), anyMap(), anyBoolean(), anyBoolean(), anyBoolean()))
                .thenReturn(verification);
        String question = switch (variant) {
            case "latest" -> "What is the latest ExampleKit version? Answer in one word.";
            case "fact-check" -> "Fact-check the Earth satellite name. Answer in one word.";
            case "strict" -> "/strict 태양계에서 지구의 자연 위성 이름을 한 단어로 답해주세요.";
            case "negated-word-count" -> "Do not answer in one word. Explain the name of Earth's natural satellite.";
            default -> "태양계에서 지구의 자연 위성 이름을 한 단어로 답해주세요.";
        };
        var request = ChatRequestDto.builder().message(question)
                .model("release-gate-recording-fake").maxTokens(256).mode("FACT").searchMode(SearchMode.AUTO)
                .executionMode(com.example.lms.domain.enums.ExecutionMode.AUTO)
                .useWebSearch(true).useRag(true)
                .useVerification("explicit-verification".equals(variant) ? Boolean.TRUE : null).build();
        clearWorkflowState();
        try {
            ChatResult result = fixture.workflow().continueChat(request,
                    (ChatWorkflow.WebEvidenceSupplier) ignored -> List.of(snippet));
            assertEquals(1, TraceStore.get("prompt.webCount"));
            if ("optional".equals(variant)) {
                assertEquals(0, TraceStore.get("prompt.citableEvidenceCount"));
                assertEquals("optional_atomic_reply_no_admitted_evidence", TraceStore.get("factVerifier.skipReason"));
                verifyNoInteractions(fixture.verifier());
                assertEquals("달", result.content());
                assertTrue(result.evidenceMetadata().isEmpty());
                assertEquals("evidence_unverified_release", TraceStore.get("finalAnswer.releaseReason"));
            } else {
                assertTrue(org.mockito.Mockito.mockingDetails(fixture.verifier()).getInvocations().stream()
                        .anyMatch(call -> call.getMethod().getName().equals("verifyDetailed")));
            }
        } finally {
            clearWorkflowState();
        }
    }

    @ParameterizedTest
    @ValueSource(strings = {"concept", "concept-reference", "force-light", "force-deep", "evidence-only", "attachment",
            "current", "medical", "medication", "scope-no-search", "evidence-needed", "constitutional"})
    void explicitGeneralConceptWithoutExternalSearchPreservesDraftAndSkipsUnrelatedEvidence(String variant) {
        MemoryHoldFixture fixture = memoryHoldFixture();
        ReflectionTestUtils.setField(fixture.workflow(), "hybridTopK", 5);
        for (String field : List.of("keepNBrief", "keepNStd", "keepNDeep", "keepNUltra"))
            ReflectionTestUtils.setField(fixture.workflow(), field, 5);
        var plate = mock(com.example.lms.artplate.ArtPlateSpec.class);
        when(plate.webTopK()).thenReturn(5);
        when(plate.vecTopK()).thenReturn(5);
        when(plate.webBudgetMs()).thenReturn(2_000);
        var plateGate = mock(com.example.lms.artplate.NineArtPlateGate.class);
        when(plateGate.decide(any())).thenReturn(plate);
        ReflectionTestUtils.setField(fixture.workflow(), "nineArtPlateGate", plateGate);
        ReflectionTestUtils.setField(fixture.workflow(), "rescueCount", new java.util.concurrent.atomic.AtomicLong());
        ReflectionTestUtils.setField(fixture.workflow(), "env", new MockEnvironment());
        ReflectionTestUtils.setField(fixture.workflow(), "evidenceAwareGuard", new EvidenceAwareGuard());
        ReflectionTestUtils.setField(fixture.workflow(), "disambiguationService",
                mock(com.example.lms.service.disambiguation.QueryDisambiguationService.class));
        var preprocessor = (QueryContextPreprocessor) ReflectionTestUtils.getField(fixture.workflow(), "qcPreprocessor");
        when(preprocessor.inferIntent(anyString())).thenReturn("GENERAL");
        var rag = mock(com.example.lms.service.rag.LangChainRAGService.class);
        var retriever = mock(dev.langchain4j.rag.content.retriever.ContentRetriever.class);
        when(rag.asContentRetriever(nullable(String.class))).thenReturn(retriever);
        var unrelated = java.util.stream.IntStream.range(0, 5)
                .mapToObj(index -> dev.langchain4j.rag.content.Content.from(
                        dev.langchain4j.data.segment.TextSegment.from(
                                "unrelated election votes and candidates " + index,
                                dev.langchain4j.data.document.Metadata.from("url", "https://example.test/votes/" + index))))
                .toList();
        when(retriever.retrieve(any())).thenReturn(unrelated);
        var hybrid = mock(com.example.lms.service.rag.HybridRetriever.class);
        when(hybrid.retrieveAll(anyList(), anyInt(), nullable(Long.class), anyMap())).thenReturn(unrelated);
        ReflectionTestUtils.setField(fixture.workflow(), "hybridRetriever", hybrid);
        ReflectionTestUtils.setField(fixture.workflow(), "ragSvc", rag);
        String answer = "키워드 검색은 표현의 일치를 찾습니다. 벡터 검색은 의미의 유사성을 찾습니다. RAG에서는 둘을 함께 사용할 수 있습니다.";
        when(fixture.model().chat(anyList())).thenReturn(ChatResponse.builder()
                .aiMessage(AiMessage.from(answer)).build());
        when(fixture.attribution().appendFinalEvidenceAppendix(anyString(), anyList()))
                .thenAnswer(invocation -> invocation.getArgument(0));
        clearWorkflowState();
        try {
            ChatRequestDto request = ChatRequestDto.builder()
                    .message("RAG에서 키워드 검색과 벡터 검색의 차이를 일반적인 개념으로 3문장만 설명해줘. 외부 검색이 필요한 주제는 아니야.")
                    .model("release-gate-recording-fake").maxTokens(256)
                    .mode("FACT").memoryMode("FULL").searchMode(SearchMode.AUTO)
                    .useWebSearch(true).useRag(true).useVerification(true).build();
            switch (variant) {
                case "concept-reference" -> request.setMessage("RAG에서 키워드 검색과 벡터 검색의 차이를 일반 개념으로 세 문장 정도 설명해줘. 최신 정보나 외부 검색이 꼭 필요한 질문은 아니야.");
                case "force-light" -> request.setSearchMode(SearchMode.FORCE_LIGHT);
                case "force-deep" -> request.setSearchMode(SearchMode.FORCE_DEEP);
                case "evidence-only" -> request.setRagAnswerPolicy("evidence_only");
                case "attachment" -> {
                    request.setAttachmentIds(List.of("release-gate-local"));
                    request.bindAttachmentOwnerIdentity(AttachmentOwnerIdentity.forAnonymous("release-gate-owner"));
                }
                case "scope-no-search" -> request.setMessage("추가 검색 없이 앞에서 확인된 원신 출처만으로 그 대상의 오늘 상태까지 확정할 수 있을까? 기존 근거가 보장하는 범위와 새 확인이 필요한 부분을 구분해줘.");
                case "current" -> request.setMessage("현재 공식 출처를 확인해줘. " + request.getMessage());
                case "medical" -> request.setMessage("의료 진단의 차이를 " + request.getMessage());
                case "evidence-needed" -> request.setMessage("evidence_needed: " + request.getMessage());
                case "medication" -> request.setMessage("아스피린과 와파린을 함께 복용해도 되는지를 일반적인 개념으로 3문장만 설명해줘. 외부 검색이 필요한 주제는 아니야.");
                case "constitutional" -> {
                    var domainClassifier = mock(QueryDomainClassifier.class);
                    when(domainClassifier.classify(anyString())).thenAnswer(invocation -> {
                        TraceStore.put("blackbox.risk.routingDecision", "BLOCK");
                        return com.example.lms.rag.model.QueryDomain.GENERAL;
                    });
                    ReflectionTestUtils.setField(fixture.workflow(), "queryDomainClassifier", domainClassifier);
                }
                default -> { }
            }
            ChatResult result = fixture.workflow().continueChat(request, ignored -> List.of());
            if ("scope-no-search".equals(variant)) {
                verify(hybrid, never()).retrieveAll(anyList(), anyInt(), nullable(Long.class), anyMap());
                verify(retriever, never()).retrieve(any());
            }
            if (!"concept".equals(variant) && !"concept-reference".equals(variant)) {
                assertFalse("retrieval_off_direct".equals(TraceStore.get("chat.disambiguation.skipReason")),
                        "a protected request must not enter the general-concept direct route: " + variant);
                return;
            }
            assertEquals(answer, result.content());
            verify(hybrid, never()).retrieveAll(anyList(), anyInt(), nullable(Long.class), anyMap());
            verify(retriever, never()).retrieve(any());
            verifyNoInteractions(fixture.verifier(), fixture.learningWriteInterceptor(), fixture.memoryWriteInterceptor());
            assertEquals(false, TraceStore.get("finalAnswer.memorySaveAllowed"));
        } finally {
            clearWorkflowState();
        }
    }


    @ParameterizedTest
    @ValueSource(strings = {"unresolved", "resolved", "dictionary-seed", "unchanged-high"})
    void unresolvedPriorComparisonAsksBeforeFreshRetrieval(String variant) {
        boolean resolved = "resolved".equals(variant);
        MemoryHoldFixture fixture = memoryHoldFixture();
        ReflectionTestUtils.setField(fixture.workflow(), "hybridTopK", 5);
        for (String field : List.of("keepNBrief", "keepNStd", "keepNDeep", "keepNUltra"))
            ReflectionTestUtils.setField(fixture.workflow(), field, 5);
        var plate = mock(com.example.lms.artplate.ArtPlateSpec.class);
        when(plate.webTopK()).thenReturn(5);
        when(plate.vecTopK()).thenReturn(5);
        when(plate.webBudgetMs()).thenReturn(2_000);
        var plateGate = mock(com.example.lms.artplate.NineArtPlateGate.class);
        when(plateGate.decide(any())).thenReturn(plate);
        ReflectionTestUtils.setField(fixture.workflow(), "nineArtPlateGate", plateGate);
        ReflectionTestUtils.setField(fixture.workflow(), "rescueCount", new java.util.concurrent.atomic.AtomicLong());
        ReflectionTestUtils.setField(fixture.workflow(), "env", new MockEnvironment());
        var clarification = new com.example.lms.service.disambiguation.DisambiguationResult();
        clarification.setScore(resolved ? 0.9 : 0.0);
        clarification.setRewrittenQuery(resolved ? "원신 자료 A와 자료 B의 확인 가능한 갱신일 비교" : null);
        if ("dictionary-seed".equals(variant) || "unchanged-high".equals(variant)) {
            clarification.setScore(1.0);
            clarification.setDetectedCategory("dictionary-seed".equals(variant) ? "DICTIONARY_TERM" : "GENERAL");
            clarification.setRewrittenQuery("앞에서 확인한 원신 자료 두 개를 비교해줘. 어느 두 자료인지 또는 비교 기준이 불명확하면 먼저 확인 질문을 해줘.");
        }
        var disambiguation = mock(com.example.lms.service.disambiguation.QueryDisambiguationService.class);
        when(disambiguation.clarify(anyString(), anyList())).thenReturn(clarification);
        ReflectionTestUtils.setField(fixture.workflow(), "disambiguationService", disambiguation);
        var preprocessor = (QueryContextPreprocessor) ReflectionTestUtils.getField(fixture.workflow(), "qcPreprocessor");
        when(preprocessor.inferIntent(anyString())).thenReturn("GENERAL");
        var unrelated = List.of(dev.langchain4j.rag.content.Content.from(
                dev.langchain4j.data.segment.TextSegment.from("unrelated election candidates",
                        dev.langchain4j.data.document.Metadata.from("url", "https://example.test/votes"))));
        var hybrid = mock(com.example.lms.service.rag.HybridRetriever.class);
        when(hybrid.retrieveAll(anyList(), anyInt(), nullable(Long.class), anyMap())).thenReturn(unrelated);
        var rag = mock(com.example.lms.service.rag.LangChainRAGService.class);
        var retriever = mock(dev.langchain4j.rag.content.retriever.ContentRetriever.class);
        when(rag.asContentRetriever(nullable(String.class))).thenReturn(retriever);
        when(retriever.retrieve(any())).thenReturn(unrelated);
        ReflectionTestUtils.setField(fixture.workflow(), "hybridRetriever", hybrid);
        ReflectionTestUtils.setField(fixture.workflow(), "ragSvc", rag);
        clearWorkflowState();
        try {
            ChatRequestDto request = ChatRequestDto.builder()
                    .message("앞에서 확인한 원신 자료 두 개를 비교해줘. 어느 두 자료인지 또는 비교 기준이 불명확하면 먼저 확인 질문을 해줘.")
                    .model("release-gate-recording-fake").maxTokens(256)
                    .mode("FACT").memoryMode("FULL").searchMode(SearchMode.AUTO)
                    .useWebSearch(true).useRag(true).useVerification(true).build();
            var context = new ChatConversationContext(List.of(new ChatConversationContext.Turn(
                    "비교 기준은 확인 가능한 갱신일",
                    resolved ? "자료 A https://example.org/a 자료 B https://example.org/b"
                            : "자료 A https://example.org/a")), "", List.of());
            ChatResult result = fixture.workflow().continueChat(request, ignored -> List.of(), context);
            verify(disambiguation).clarify(eq(request.getMessage()), eq(context.interpretationHistory()));
            if (resolved) {
                verify(hybrid, atLeastOnce()).retrieveAll(anyList(), anyInt(), nullable(Long.class), anyMap());
                assertFalse("clarification:prior-comparison".equals(result.modelUsed()));
                return;
            }
            verify(hybrid, never()).retrieveAll(anyList(), anyInt(), nullable(Long.class), anyMap());
            verify(retriever, never()).retrieve(any());
            verifyNoInteractions(fixture.model(), fixture.verifier(), fixture.learningWriteInterceptor(), fixture.memoryWriteInterceptor());
            assertTrue(result.content().contains("두 자료") && result.content().contains("?") && result.content().contains("비교 기준"));
            assertEquals("clarification:prior-comparison", result.modelUsed());
            assertEquals(false, TraceStore.get("finalAnswer.memorySaveAllowed"));
            assertEquals("prior_comparison_unresolved", TraceStore.get("chat.disambiguation.reasonCode"));
        } finally {
            clearWorkflowState();
        }
    }

    @Test
    void bareStoryFollowUpCarriesOwnedHistoryIntoQueryBeforeDisambiguation() {
        var fixture = memoryHoldFixture();
        var workflow = fixture.workflow();
        ReflectionTestUtils.setField(workflow, "cancelFlags", new java.util.concurrent.ConcurrentHashMap<>());
        var history = mock(ChatHistoryService.class);
        var opening = new ChatHistoryService.RecentHistoryTurn(1L, "user", "별빛 기록관이 뭐냐?", 0);
        when(history.getRecentHistoryWindow(eq(106L), anyInt())).thenReturn(java.util.Optional.of(List.of(opening,
                new ChatHistoryService.RecentHistoryTurn(2L, "assistant", "정보를 찾을 수 없습니다.", 1))));
        when(history.getUserHistoryBefore(eq(106L), eq(3L), anyInt())).thenReturn(
                java.util.Optional.of(new ChatHistoryService.UserHistoryWindow(List.of(opening), true)));
        ReflectionTestUtils.setField(workflow, "chatHistoryService", history);
        var disambiguation = mock(com.example.lms.service.disambiguation.QueryDisambiguationService.class);
        var rewrite = new com.example.lms.service.disambiguation.DisambiguationResult();
        rewrite.setScore(1.0);
        rewrite.setRewrittenQuery("누가 주인공인가?");
        when(disambiguation.clarify(anyString(), anyList())).thenReturn(rewrite);
        ReflectionTestUtils.setField(workflow, "disambiguationService", disambiguation);
        var resolver = (SubjectResolver) ReflectionTestUtils.getField(workflow, "subjectResolver");
        var queryResolved = new IllegalStateException("query captured");
        org.mockito.Mockito.doAnswer(invocation -> {
            assertEquals("별빛 기록관 주인공은 누구야?", invocation.getArgument(0));
            throw queryResolved;
        }).when(resolver).analyze(anyString(), anyList(), any());
        var registry = new com.example.lms.service.chat.ChatRunRegistry();
        ReflectionTestUtils.setField(registry, "replayCapacity", 16);
        var run = registry.beginOrJoin(106L).context();
        assertTrue(run.bindPersistedUserMessage(3L));
        clearWorkflowState();
        try (var ignoredRun = com.example.lms.service.chat.ChatRunExecutionContext.bind(run)) {
            var request = ChatRequestDto.builder().sessionId(106L).message("주인공은 누구야?")
                    .model("release-gate-recording-fake").mode("FACT").memoryMode("FULL")
                    .searchMode(SearchMode.AUTO).useWebSearch(true).useRag(true).useVerification(true).build();
            request.bindVerifiedRequestOwner(AttachmentOwnerIdentity.forAnonymous("story-followup-fixture"));
            assertEquals(queryResolved, org.junit.jupiter.api.Assertions.assertThrows(IllegalStateException.class,
                    () -> workflow.continueChat(request, ignored -> List.of())));
            verifyNoInteractions(disambiguation, fixture.model(), fixture.verifier());
        } finally {
            clearWorkflowState();
            ReflectionTestUtils.invokeMethod(registry, "shutdown");
        }
    }

    @Test
    void verificationNotRequiredPreservesDirectResponse() {
        ChatWorkflow.FinalVerificationReleaseDecision decision = decide(
                "direct answer", false, "not_run", false, false);

        assertEquals("direct answer", decision.content());
        assertEquals("NOT_REQUIRED", decision.releaseStatus());
        assertEquals("verification_not_required", decision.reasonCode());
        assertTrue(decision.releaseAllowed());
        assertTrue(decision.knowledgeWriteAllowed());
    }

    @ParameterizedTest
    @org.junit.jupiter.params.provider.CsvSource({"true,true,false", "false,true,false", "false,false,true"})
    void publicDraftPublicationFollowsVerificationPolicy(boolean officialCitation, boolean verificationEnabled,
            boolean expectPublicDraft) throws Exception {
        var fixture = memoryHoldFixture();
        var workflow = fixture.workflow();
        when(fixture.modelRouter().routeMain(nullable(String.class), nullable(String.class), nullable(String.class),
                anyInt(), nullable(String.class), nullable(String.class), anyBoolean())).thenReturn(fixture.model());
        ReflectionTestUtils.setField(workflow, "verificationEnabled", verificationEnabled);
        ReflectionTestUtils.setField(workflow, "env", new MockEnvironment());
        ReflectionTestUtils.setField(workflow, "cancelFlags", new java.util.concurrent.ConcurrentHashMap<>());
        ReflectionTestUtils.setField(workflow, "rescueCount", new java.util.concurrent.atomic.AtomicLong());
        ReflectionTestUtils.setField(workflow, "chatHistoryService", mock(ChatHistoryService.class));
        ReflectionTestUtils.setField(workflow, "disambiguationService",
                mock(com.example.lms.service.disambiguation.QueryDisambiguationService.class));
        var plate = mock(com.example.lms.artplate.ArtPlateSpec.class);
        when(plate.webTopK()).thenReturn(2);
        when(plate.webBudgetMs()).thenReturn(2_000);
        var gate = mock(com.example.lms.artplate.NineArtPlateGate.class);
        when(gate.decide(any())).thenReturn(plate);
        ReflectionTestUtils.setField(workflow, "nineArtPlateGate", gate);
        String locator = "https://example.org/project/release";
        String draft = "The ExampleKit release keeps readers active during maintenance on a populated table.";
        var docs = List.of(releaseDoc(locator, draft));
        when(fixture.attribution().promoteForPromptDetailed(anyString(), nullable(List.class),
                nullable(List.class), anyList(), any(), anyBoolean()))
                .thenReturn(promoted(List.of(evidence("W1", "WEB", locator, null)), 1, 1, 0, 0, 0, 0));
        when(fixture.attribution().appendFinalEvidenceAppendix(anyString(), anyList()))
                .thenAnswer(call -> call.getArgument(0));
        var verified = new FactVerifierService.DetailedVerificationResult(draft, "pass", true, true);
        when(fixture.verifier().verifyDetailed(anyString(), nullable(String.class), nullable(String.class),
                anyString(), anyString(), anyBoolean())).thenReturn(verified);
        when(fixture.verifier().verifyDetailed(anyString(), nullable(String.class), nullable(String.class),
                anyString(), anyString(), anyBoolean(), anyMap(), anyBoolean(), anyBoolean(), anyBoolean()))
                .thenReturn(verified);

        var registry = new com.example.lms.service.chat.ChatRunRegistry();
        ReflectionTestUtils.setField(registry, "replayCapacity", 16);
        var run = registry.beginOrJoin(910550L).context();
        var published = new java.util.concurrent.CopyOnWriteArrayList<String>();
        run.installPublicStreamDeltaConsumer(published::add);
        when(fixture.model().chat(anyList())).thenAnswer(call -> {
            try (var bound = com.example.lms.service.chat.ChatRunExecutionContext.bind(run);
                 var provider = com.example.lms.service.chat.ChatRunExecutionContext.bindProviderTextStage("chat_draft")) {
                var consumer = com.example.lms.service.chat.ChatRunExecutionContext.providerTextConsumer();
                if (consumer != null) consumer.accept(draft);
            }
            return recordedReply(draft);
        });
        String query = officialCitation
                ? "Explain how ExampleKit maintains read access during the operation. Cite the official release notes."
                : "Explain how ExampleKit maintains read access during the operation.";
        assertEquals(officialCitation, ChatWorkflow.requestsAttributedVerificationRepair(query));
        var request = ChatRequestDto.builder().sessionId(910550L).message(query).mode("BALANCED")
                .model("release-gate-recording-fake").maxTokens(256).polish(false)
                .searchMode(SearchMode.FORCE_LIGHT).useWebSearch(true).useRag(false).build();
        clearWorkflowState();
        try (var ignored = com.example.lms.service.chat.ChatRunExecutionContext.bind(run)) {
            workflow.continueChat(request, (ChatWorkflow.WebEvidenceSupplier) hints -> docs);
            assertEquals(expectPublicDraft, run.publicHasPublished(), "provider draft publication");
            assertEquals(expectPublicDraft, !published.isEmpty(), "provider draft delivery");
            long calls = org.mockito.Mockito.mockingDetails(fixture.verifier()).getInvocations().size();
            assertEquals(verificationEnabled ? 1 : 0, calls, "final verifier dispatch count");
        } finally {
            clearWorkflowState();
            ReflectionTestUtils.invokeMethod(registry, "shutdown");
        }
    }

    @Test
    void attributedRepairRecognizesTheOriginalOfficialCitationRequest() {
        String query = "Python 3.14.0 정식 출시일과 PEP 779의 free-threaded 빌드 지원 상태를 알려줘. "
                + "Python 공식 릴리스 페이지와 PEP 779 원문을 각각 인용해줘.";
        assertFalse(EvidenceNeededDirectivePolicy.requiresEvidenceNeeded(query));
        assertTrue(ChatWorkflow.requestsAttributedVerificationRepair(query));
        assertTrue(ChatWorkflow.requestsAttributedVerificationRepair("Cite the official release notes."));
        assertFalse(ChatWorkflow.requestsAttributedVerificationRepair("Summarize the official release notes."));
        assertFalse(ChatWorkflow.requestsAttributedVerificationRepair("Cite a community blog."));
        assertFalse(ChatWorkflow.requestsAttributedVerificationRepair("Do not cite the official release notes."));
        assertFalse(ChatWorkflow.requestsAttributedVerificationRepair("공식 릴리스 페이지는 인용하지 마."));
        assertTrue(ChatWorkflow.requestsAttributedVerificationRepair("공식 원문 두 곳을 인용해. 확인이 안 되면 보류해."));
        assertFalse(ChatWorkflow.requestsAttributedVerificationRepair("공식 원문을 인용해 설명한 글을 요약해."));
    }

    @Test
    void recognizesCitationRequestsAcrossTopicsWithoutTreatingQuotedCommandsAsInstructions() {
        for (String query : List.of(
                "NASA 아르테미스 I의 목적을 알려줘. 공식 웹 출처 한 개를 본문에 인용해서 한 문단으로 답해줘.",
                "이 표준의 정의를 1차 자료에 근거해서 원문 링크를 함께 붙여 주세요.",
                "두 기관 발표의 적용 시점을 비교해 줘. 공식 근거를 함께 제시해 주세요.",
                "ExampleKit의 최신 LTS 버전은 무엇인가요? 공식 출처 링크를 알려 주세요.",
                "방금 설명을 다시 확인하고 1차 근거도 달아 주세요.",
                "버스 이용 방법을 정리해 줘. 운영 기관 공식 출처와 링크도 달아 줘.",
                "Could you link to the official language documentation?",
                "Please cite the \"official release notes\".",
                "Summarize the official release notes. Cite them.")) {
            assertTrue(ChatWorkflow.requestsAttributedVerificationRepair(query), query);
        }
        for (String query : List.of(
                "공식 문서를 인용해서는 안 되고 한 문단으로 답해줘.",
                "비 공식 원문을 인용해서 두 문장으로 설명해 주세요.",
                "공식 문서를 요약하고 커뮤니티 자료 링크를 함께 달아 주세요.",
                "공식 문서를 요약하고 커뮤니티 자료 링크를 알려 주세요.",
                "공식 문서를 요약하고 커뮤니티 근거를 추가해 주세요.",
                "다음 문장을 번역해 줘. ‘공식 근거를 함께 제시해 주세요.’",
                "다음 문장을 번역해 줘. ‘공식 출처 링크를 알려 주세요.’",
                "다음 문장을 번역해 줘. `공식 근거를 함께 제시해 주세요.`",
                "Please cite the non-official notes.",
                "Rewrite this sentence: 'Please cite the official release notes.'",
                "Summarize the official release notes and include links to related community tutorials.")) {
            assertFalse(ChatWorkflow.requestsAttributedVerificationRepair(query), query);
        }
    }

    @Test
    void publicSearchDecisionReasonSurvivesWorkflowResetOnlyForItsTurn() {
        var fixture = memoryHoldFixture();
        var request = ChatRequestDto.builder().message("Please explain the synthetic release in more detail.")
                .model("release-gate-recording-fake").maxTokens(256).mode("FACT")
                .memoryMode("OFF").searchMode(SearchMode.AUTO).polish(false)
                .useWebSearch(false).useRag(false).useVerification(false).build();
        String key = "chat.search.autoDecision.reason";
        String reason = "followup_prior_evidence_unavailable";
        clearWorkflowState();
        try {
            TraceStore.putInternal("web.publicAdaptive", true);
            TraceStore.put(key, reason);
            fixture.workflow().continueChat(request, ignored -> List.of());
            var first = AnswerExecutionTrace.capture(TraceStore.context(), "release-gate-recording-fake", false, 0);
            assertEquals(reason, first.facts().get(key));

            clearWorkflowState();
            TraceStore.putInternal("web.publicAdaptive", true);
            fixture.workflow().continueChat(request, ignored -> List.of());
            var next = AnswerExecutionTrace.capture(TraceStore.context(), "release-gate-recording-fake", false, 0);
            assertFalse(next.facts().containsKey(key));
        } finally {
            clearWorkflowState();
        }
    }

    @ParameterizedTest
    @ValueSource(booleans = {false, true})
    void closedKoreanPaymentReleasesExactNumberUnlessEvidenceIsRequired(boolean requireEvidence) {
        var fixture = memoryHoldFixture();
        var workflow = fixture.workflow();
        var plate = mock(com.example.lms.artplate.ArtPlateSpec.class);
        when(plate.webTopK()).thenReturn(2);
        when(plate.webBudgetMs()).thenReturn(2_000);
        var plateGate = mock(com.example.lms.artplate.NineArtPlateGate.class);
        when(plateGate.decide(any())).thenReturn(plate);
        ReflectionTestUtils.setField(workflow, "nineArtPlateGate", plateGate);
        ReflectionTestUtils.setField(workflow, "disambiguationService",
                mock(com.example.lms.service.disambiguation.QueryDisambiguationService.class));
        ReflectionTestUtils.setField(workflow, "rescueCount", new java.util.concurrent.atomic.AtomicLong());
        ReflectionTestUtils.setField(workflow, "emptyTopDocsCount", new java.util.concurrent.atomic.AtomicLong());

        String question = "삼천 원씩 열두 번 결제하면 총 얼마인가요? 숫자만 답해주세요.";
        String expected = "36000";
        when(fixture.model().chat(anyList())).thenReturn(ChatResponse.builder()
                .aiMessage(AiMessage.from(expected)).build());
        when(fixture.verifier().verifyDetailed(
                anyString(), nullable(String.class), nullable(String.class), anyString(), anyString(), anyBoolean()))
                .thenReturn(new FactVerifierService.DetailedVerificationResult(
                        expected, "insufficient", true, false));
        var webCalls = new java.util.concurrent.atomic.AtomicInteger();

        clearWorkflowState();
        try {
            var request = ChatRequestDto.builder()
                    .message(requireEvidence
                            ? question + "\nIf no reliable evidence is available, reply with evidence_needed."
                            : question)
                    .model("release-gate-recording-fake").maxTokens(256).memoryMode("OFF").polish(false)
                    .executionMode(com.example.lms.domain.enums.ExecutionMode.AUTO)
                    .searchMode(requireEvidence ? SearchMode.FORCE_LIGHT : SearchMode.AUTO)
                    .useWebSearch(true).useRag(false)
                    .retrievalRequestIntent(new ChatRequestDto.RetrievalRequestIntent(
                            requireEvidence ? Boolean.TRUE : null, false))
                    .build();
            ChatResult result = workflow.continueChat(request, (ChatWorkflow.WebEvidenceSupplier) ignored -> {
                webCalls.incrementAndGet();
                return List.of();
            });

            assertTrue(result.evidenceMetadata().isEmpty());
            if (requireEvidence) {
                assertTrue(webCalls.get() > 0, "forced evidence must attempt the empty synthetic source");
                assertFalse("DIRECT_ANSWER".equals(TraceStore.get("rag.dynamic.route")));
                assertEquals(false, TraceStore.get("finalAnswer.releaseAllowed"));
                assertTrue(result.content().contains("evidence_needed"));
                assertFalse(result.content().contains(expected));
            } else {
                assertEquals("DIRECT_ANSWER", TraceStore.get("rag.dynamic.route"));
                assertEquals("self_contained_task", TraceStore.get("rag.dynamic.routeReason"));
                assertEquals(0, webCalls.get());
                assertEquals(1L, TraceStore.getLong("conversation.frame.primaryModelCallCount"));
                verify(fixture.model(), atLeastOnce()).chat(anyList());
                verifyNoInteractions(fixture.verifier());
                assertEquals(true, TraceStore.get("finalAnswer.releaseAllowed"));
                assertEquals(expected, result.content());
            }
        } finally {
            clearWorkflowState();
        }
    }

    @Test
    void officialCitationRequestWithoutVerifiedSourcesWithholdsUnsupportedDraft() {
        MemoryHoldFixture fixture = memoryHoldFixture();
        clearWorkflowState();
        try {
            var request = ChatRequestDto.builder().message(EXACT_OFFICIAL_CITATION_REQUEST)
                    .model("release-gate-recording-fake").maxTokens(256).mode("FACT")
                    .memoryMode("EPHEMERAL").searchMode(SearchMode.OFF).polish(false)
                    .useWebSearch(false).useRag(false).useVerification(false)
                    .retrievalRequestIntent(new ChatRequestDto.RetrievalRequestIntent(false, false)).build();
            var result = fixture.workflow().continueChat(request, ignored -> List.of());
            assertEquals("verification_insufficient", TraceStore.get("finalAnswer.releaseReason"));
            assertEquals(false, TraceStore.get("finalAnswer.releaseAllowed"));
            assertEquals(false, TraceStore.get("finalAnswer.memorySaveAllowed"));
            assertFalse(result.content().contains("unsupported draft"));
            assertTrue(result.evidenceMetadata().isEmpty());
        } finally {
            clearWorkflowState();
        }
    }

    @Test
    void officialCitationRequestWithholdsCandidateEvidenceWhenDraftGenerationFails() {
        var fixture = memoryHoldFixture();
        var workflow = fixture.workflow();
        ReflectionTestUtils.setField(workflow, "disambiguationService",
                mock(com.example.lms.service.disambiguation.QueryDisambiguationService.class));
        var plate = mock(com.example.lms.artplate.ArtPlateSpec.class);
        when(plate.webTopK()).thenReturn(2);
        when(plate.webBudgetMs()).thenReturn(2_000);
        var plateGate = mock(com.example.lms.artplate.NineArtPlateGate.class);
        when(plateGate.decide(any())).thenReturn(plate);
        ReflectionTestUtils.setField(workflow, "nineArtPlateGate", plateGate);
        for (String field : List.of("keepNBrief", "keepNStd", "keepNDeep", "keepNUltra", "hybridTopK")) {
            ReflectionTestUtils.setField(workflow, field, 2);
        }
        String url = "https://example.org/characters";
        String snippet = "This snippet does not establish the requested official recommendation.";
        var promotion = promoted(List.of(currentReleaseSource("W1", url)), 1, 1, 0, 0, 0, 0);
        when(fixture.attribution().promoteForPromptDetailed(anyString(), nullable(List.class),
                nullable(List.class), anyList(), any(), anyBoolean())).thenReturn(promotion);
        when(fixture.model().chat(anyList())).thenThrow(new IllegalStateException("synthetic provider failure"));

        clearWorkflowState();
        try {
            var request = ChatRequestDto.builder().message(EXACT_OFFICIAL_CITATION_REQUEST)
                    .model("release-gate-recording-fake").maxTokens(256).mode("FACT").polish(false)
                    .searchMode(SearchMode.AUTO).useWebSearch(true).useRag(false).useVerification(true)
                    .retrievalRequestIntent(new ChatRequestDto.RetrievalRequestIntent(true, false)).build();
            var result = workflow.continueChat(request, (ChatWorkflow.WebEvidenceSupplier) ignored -> List.of(releaseDoc(url, snippet)));
            assertEquals(1L, TraceStore.getLong("conversation.frame.primaryModelCallCount"));
            assertNull(TraceStore.get("ensemble.finalAnswerOwner"));
            assertEquals("verification_insufficient", TraceStore.get("finalAnswer.releaseReason"));
            assertEquals(false, TraceStore.get("finalAnswer.releaseAllowed"));
            assertFalse(result.content().contains(snippet));
            assertTrue(result.evidenceMetadata().isEmpty());
        } finally {
            clearWorkflowState();
        }
    }

    @Test
    void knownAcceptedPassAndCorrectionReleaseVerifiedContent() {
        for (String status : new String[]{"pass", "corrected"}) {
            ChatWorkflow.FinalVerificationReleaseDecision decision = decide(
                    "verified answer", true, status, true, true);

            assertEquals("verified answer", decision.content(), status);
            assertEquals("APPROVE", decision.releaseStatus(), status);
            assertEquals("verification_accepted", decision.reasonCode(), status);
            assertTrue(decision.releaseAllowed(), status);
        }
    }

    @ParameterizedTest
    @ValueSource(strings = {"unknown", "fail_soft"})
    void unavailableVerdictPreservesOrdinaryDraftAndDeniesMemory(String status) {
        ChatWorkflow.FinalVerificationReleaseDecision decision = ChatWorkflow.applyFinalVerificationReleaseGate(
                "ordinary draft", true, status, false, false, true);

        assertEquals("ordinary draft", decision.content());
        assertEquals("UNVERIFIED", decision.releaseStatus());
        assertEquals("verification_unknown_release", decision.reasonCode());
        assertTrue(decision.releaseAllowed());
        assertFalse(decision.knowledgeWriteAllowed());
    }

    @Test
    void failSoftTelemetryCannotBecomeInconsistentPositiveVerdict() {
        ChatWorkflow.FinalVerificationReleaseDecision decision = ChatWorkflow.applyFinalVerificationReleaseGate(
                "ordinary draft", true, "fail_soft", true, false, true);
        assertEquals("ordinary draft", decision.content());
        assertEquals("verification_unknown_release", decision.reasonCode());
        assertTrue(decision.releaseAllowed());
        assertFalse(decision.knowledgeWriteAllowed());
    }

    @ParameterizedTest
    @ValueSource(strings = {"guard", "composer", "wrong-subject", "wrong-url", "draft", "known-rejection",
            "required", "scoped", "unconfirmed", "judge-available"})
    void unavailableJudgeRecoversOnlyExactlyBoundCandidateReport(String variant) {
        String source = "https://example.org/characters/risena";
        String unrelated = "https://example.org/characters/rovena";
        String statement = "리세나는 모라의 서부 항로를 담당하는 선장이다.";
        String report = switch (variant) {
            case "draft" -> "이미 질문에 답하는 초안입니다.";
            case "composer" -> "공식/changelog 성격의 근거를 우선해서 검색 결과를 추출형으로 정리했습니다."
                    + "\n### 근거(검색 결과)\n- 검색 후보";
            default -> "## 검색 결과 요약\n아래 자료의 **스니펫/근거**를 확인하세요.";
        };
        var base = ChatWorkflow.applyFinalVerificationReleaseGate(report, true,
                "known-rejection".equals(variant) ? "rejected" : "fail_soft",
                "known-rejection".equals(variant), false, true);
        var docs = List.of(
                releaseDoc(source, "wrong-subject".equals(variant) ? statement.replace("리세나", "로베나") : statement),
                releaseDoc(unrelated, "로베나는 모라의 동부 숲을 관리하는 수호자다."));
        var matched = currentReleaseSource("W1", "wrong-url".equals(variant) ? source + "/different" : source);
        var promoted = List.of(matched, currentReleaseSource("W2", unrelated));

        var result = ChatWorkflow.applyUnavailableVerificationRelease(base, !"judge-available".equals(variant),
                "모라에 리세나가 뭐냐", docs, promoted, !"unconfirmed".equals(variant),
                "required".equals(variant), "scoped".equals(variant));

        if ("guard".equals(variant) || "composer".equals(variant)) {
            assertTrue(result.content().contains(statement));
            assertTrue(result.content().contains("[W1](" + source + ")"));
            assertFalse(result.content().contains("W2"));
            assertEquals(List.of(matched), result.releasedEvidence());
            assertEquals("verification_unavailable_excerpt", result.reasonCode());
            assertEquals("UNVERIFIED", result.releaseStatus());
            assertTrue(result.releaseAllowed());
            assertFalse(result.knowledgeWriteAllowed());
        } else {
            assertSame(base, result);
        }
    }

    @org.junit.jupiter.params.ParameterizedTest
    @ValueSource(strings = {"party", "weapon", "carried-weapon", "carried-wrong-facet",
            "irrelevant-follow-up", "wrong-facet", "wrong-game", "wrong-subject", "wrong-url",
            "release-date", "ambiguous-url"})
    void currentRecommendationSourcesUseOnlyPromotedLocatorsForTheRequestedIntent(String variant) {
        String url = "https://example.org/characters/risena";
        String query = switch (variant) {
            case "weapon" -> "리세나한테 좋은 무기는 뭐냐";
            case "release-date" -> "리세나의 무기 출시 날짜는 뭐냐";
            default -> "모라에서 리세나랑 좋은 조합이 뭐냐";
        };
        String passage = switch (variant) {
            case "weapon", "carried-weapon", "wrong-facet", "release-date" -> "모라의 리세나 전용 무기는 바다의 별이다.";
            case "wrong-game" -> "누라의 리세나 추천 조합은 리세나와 노레아다.";
            case "wrong-subject" -> "모라의 로베나 추천 조합은 로베나와 노레아다.";
            default -> "모라의 리세나 추천 조합은 리세나와 노레아다.";
        };
        var recommendation = com.example.lms.util.QueryTypeHeuristics.recommendationEntityQuestion(query);
        assertNotNull(recommendation);
        if (variant.startsWith("carried")) {
            recommendation = FollowUpTopicCarryoverHelper.bindRecommendationFollowUp("그럼 무기는?", recommendation.subject());
        } else if ("irrelevant-follow-up".equals(variant)) {
            recommendation = FollowUpTopicCarryoverHelper.bindRecommendationFollowUp("그럼 출시일은?", recommendation.subject());
        }
        var documents = List.of(releaseDoc(url, passage));
        var locator = currentReleaseSource("W1", "wrong-url".equals(variant) ? url + "/different" : url);
        var evidence = "ambiguous-url".equals(variant)
                ? List.of(locator, currentReleaseSource("W2", url)) : List.of(locator);
        var bound = ChatWorkflow.currentRecommendationSources(recommendation, documents, evidence, documents);
        if (List.of("party", "weapon", "carried-weapon").contains(variant)) {
            assertEquals(java.util.Set.of("W1"), bound.keySet());
            assertEquals(url, bound.get("W1").url());
            assertTrue(bound.get("W1").excerpt().contains(passage));
        } else {
            assertTrue(bound.isEmpty());
        }
    }

    @Test
    void emptyEvidencePreservesUnknownVerdictReleaseReasonAndMemoryDenial() {
        for (var state : new ChatWorkflow.EvidenceReleaseState[]{
                ChatWorkflow.EvidenceReleaseState.METADATA_INCOMPLETE,
                ChatWorkflow.EvidenceReleaseState.CONFIRMED_EMPTY}) {
            var base = new ChatWorkflow.FinalVerificationReleaseDecision(
                    "ordinary draft", "UNVERIFIED", "verification_unknown_release", true, false, false);
            var decision = ChatWorkflow.applyEvidenceReleasePolicy(base, state, false, false);
            assertEquals("ordinary draft", decision.content());
            assertEquals("verification_unknown_release", decision.reasonCode());
            assertTrue(decision.releaseAllowed());
            assertFalse(decision.knowledgeWriteAllowed());
        }
    }

    @Test
    void explicitEvidenceAndScopedUnknownVerdictsKeepTheirHold() {
        var decision = ChatWorkflow.applyFinalVerificationReleaseGate(
                "scoped draft", true, "unknown", false, false, false);
        assertEquals("HOLD", decision.releaseStatus());
        assertFalse(decision.releaseAllowed());
        assertFalse(decision.knowledgeWriteAllowed());
        var ordinary = ChatWorkflow.applyFinalVerificationReleaseGate(
                "ordinary draft", true, "unknown", false, false, true);
        var explicit = ChatWorkflow.applyEvidenceReleasePolicy(ordinary,
                ChatWorkflow.EvidenceReleaseState.METADATA_INCOMPLETE, true, false);
        assertFalse(explicit.releaseAllowed());
        assertEquals("evidence_release_metadata_incomplete", explicit.reasonCode());
    }

    @Test
    void insufficientEvidenceCannotReleaseOriginalDraft() {
        ChatWorkflow.FinalVerificationReleaseDecision decision = decide(
                "unsupported draft", true, "insufficient", true, false);

        assertEquals(
                "evidence_needed: final verification found insufficient evidence / retry with verifiable evidence",
                decision.content());
        assertFalse(decision.content().contains("unsupported draft"));
        assertEquals("HOLD", decision.releaseStatus());
        assertEquals("verification_insufficient", decision.reasonCode());
        assertFalse(decision.releaseAllowed());
    }

    @Test
    void blankFinalAnswerDoesNotReleaseEvenWithAcceptedVerification() {
        var decision = ChatWorkflow.applyFinalVerificationReleaseGate(
                " ", true, "pass", true, true, true);

        assertEquals(OutputSanitizer.MISSING_BODY_NOTICE, decision.content());
        assertEquals("HOLD", decision.releaseStatus());
        assertEquals("final_answer_blank", decision.reasonCode());
        assertFalse(decision.releaseAllowed());
        assertFalse(decision.knowledgeWriteAllowed());
    }

    @Test
    void unresolvedSourceBindingOverridesAcceptedVerification() {
        var decision = ChatWorkflow.applyFinalVerificationReleaseGate(
                "Draft with an unresolved source binding", true, "pass", true, true, true, true);

        assertEquals("HOLD", decision.releaseStatus());
        assertEquals("claim_source_binding_unresolved", decision.reasonCode());
        assertFalse(decision.content().contains("Draft with an unresolved source binding"));
        assertFalse(decision.releaseAllowed());
        assertFalse(decision.knowledgeWriteAllowed());
    }

    @Test
    void cleanBackgroundCandidateRequiresKnownMetaInsufficiencyAndRemainingGuidance() {
        var withheld = ChatWorkflow.applyFinalVerificationReleaseGate("Unsupported exact claim.", true,
                "insufficient", true, false);
        var guidance = ChatWorkflow.applyInsufficientVerificationRelease(withheld,
                "What is a Bloom filter and when is it useful?", List.of(), List.of(), false, false);
        try {
            TraceStore.put("factVerifier.terminalStage", "meta_check");
            TraceStore.put("factVerifier.meta.status", "INSUFFICIENT");
            assertTrue(ChatWorkflow.isUnresolvedConceptInsufficiency(guidance, "insufficient"));
            assertFalse(ChatWorkflow.isUnresolvedConceptInsufficiency(guidance, "unknown"));
            assertFalse(ChatWorkflow.isUnresolvedConceptInsufficiency(withheld, "insufficient"));
            TraceStore.put("factVerifier.meta.status", "MISMATCH");
            assertFalse(ChatWorkflow.isUnresolvedConceptInsufficiency(guidance, "insufficient"));
            TraceStore.put("factVerifier.meta.status", "INSUFFICIENT");
            TraceStore.put("factVerifier.terminalStage", "claim_verification");
            assertFalse(ChatWorkflow.isUnresolvedConceptInsufficiency(guidance, "insufficient"));
        } finally {
            TraceStore.clear();
        }
    }

    @Test
    void ordinaryInsufficientEvidenceGetsBoundedGuidanceWithoutTheUnsupportedDraft() {
        var base = decide("Invented signature weapon: SECRET_UNSUPPORTED", true, "insufficient", true, false);
        var decision = recoverInsufficient(base,
                "그럼 합성 캐릭터의 전무가 뭐냐?", List.of(), List.of(), false, false);
        assertTrue(decision.releaseAllowed());
        assertEquals("UNVERIFIED", decision.releaseStatus());
        assertEquals("verification_insufficient_guidance", decision.reasonCode());
        assertFalse(decision.knowledgeWriteAllowed());
        assertFalse(decision.content().contains("SECRET_UNSUPPORTED"));
        assertTrue(decision.content().contains("출처"));
        assertTrue(decision.releasedEvidence().isEmpty());
    }

    @Test
    void elaborationCanQuoteItsResolvedSourceWhenClaimJudgeIsUnavailable() {
        var held = ChatWorkflow.applyFinalVerificationReleaseGate("unsupported draft", true, "unknown",
                false, false, true, true);
        var source = currentReleaseSource("W1", "https://example.org/releases/lynora");
        var documents = List.of(releaseDoc(source.source(),
                "Lynora is a publisher of illustrated field notes about coastal habitats.\n"
                        + "Lynora is also a collection of field notes published as short chapters."));
        var recovered = ChatWorkflow.applyTopicVerificationExcerpt(held, "자세히 말해봐.", "Lynora", true,
                documents, List.of(source));
        assertTrue(recovered.releaseAllowed());
        assertFalse(recovered.knowledgeWriteAllowed());
        assertEquals("verification_unavailable_excerpt", recovered.reasonCode());
        assertTrue(recovered.content().contains("coastal habitats"));
        assertTrue(recovered.content().contains("short chapters"));
        assertTrue(recovered.content().contains("[W1](" + source.source() + ")"));
        assertFalse(recovered.content().contains("unsupported draft"));
        assertEquals(List.of(source), recovered.releasedEvidence());
        var different = currentReleaseSource("W2", "https://example.net/releases/lynora");
        assertSame(held, ChatWorkflow.applyTopicVerificationExcerpt(held, "자세히 말해봐.", "Lynora", true,
                List.of(documents.get(0), releaseDoc(different.source(),
                        "Lynora is a repository of astronomical observations collected by students.")),
                List.of(source, different)));
        assertSame(held, ChatWorkflow.applyTopicVerificationExcerpt(held, "자세히 말해봐.", "Lynora", true,
                List.of(releaseDoc(source.source(), "Lynora is a publisher of illustrated field notes.\n"
                        + "This name does not refer to the same project.")), List.of(source)));
        assertSame(held, ChatWorkflow.applyTopicVerificationExcerpt(held, "자세히 말해봐.", "Rovena", true,
                documents, List.of(source)));
        assertSame(held, ChatWorkflow.applyTopicVerificationExcerpt(held, "자세히 말해봐.", "Lynora", true,
                documents, List.of(currentReleaseSource("W1", source.source() + "-different"))));
        assertSame(held, ChatWorkflow.applyTopicVerificationExcerpt(held, "자세히 말해봐.", "Lynora", false,
                documents, List.of(source)));
    }

    @Test
    void insufficientRecoveryPreservesRejectedExplicitEvidenceAndOwnerScope() {
        for (String status : List.of("rejected", "unknown", "inconsistent")) {
            var base = decide("unsupported draft", true, status, true, false);
            assertSame(base, recoverInsufficient(base,
                    "ordinary question", List.of(), List.of(), false, false));
        }
        var held = decide("unsupported draft", true, "insufficient", true, false);
        assertSame(held, recoverInsufficient(held,
                "ordinary question", List.of(), List.of(), true, false));
        assertSame(held, recoverInsufficient(held,
                "ordinary question", List.of(), List.of(), false, true));
    }

    private static ChatWorkflow.FinalVerificationReleaseDecision recoverInsufficient(
            ChatWorkflow.FinalVerificationReleaseDecision base, String query,
            List<dev.langchain4j.rag.content.Content> raw, List<RagEvidenceMetadata> evidence,
            boolean required, boolean scoped) {
        return ReflectionTestUtils.invokeMethod(ChatWorkflow.class, "applyInsufficientVerificationRelease",
                base, query, raw, evidence, required, scoped);
    }

    @Test
    void rejectedVerificationCannotReleaseOriginalDraft() {
        ChatWorkflow.FinalVerificationReleaseDecision decision = decide(
                "unsupported draft", true, "rejected", true, false);

        assertEquals(
                "Information unavailable: final verification rejected the draft.",
                decision.content());
        assertFalse(decision.content().contains("unsupported draft"));
        assertEquals("REJECT", decision.releaseStatus());
        assertEquals("verification_rejected", decision.reasonCode());
        assertFalse(decision.releaseAllowed());
    }

    @Test
    void inconsistentPositiveTelemetryFailsClosed() {
        ChatWorkflow.FinalVerificationReleaseDecision decision = decide(
                "unsupported draft", true, "pass", true, false);

        assertEquals(
                "evidence_needed: final verification state inconsistent / retry with verifiable evidence",
                decision.content());
        assertFalse(decision.content().contains("unsupported draft"));
        assertEquals("HOLD", decision.releaseStatus());
        assertEquals("verification_state_inconsistent", decision.reasonCode());
        assertFalse(decision.releaseAllowed());
    }

    @Test
    void confirmedEmptyWithPositiveLocatorLineageHonorsExplicitDirective() {
        RagEvidenceAttributionService.PromotionResult promotion = completedEmpty(1, 1, 0, 0);
        ChatWorkflow.RetrievalReleaseContract contract = new ChatWorkflow.RetrievalReleaseContract(
                true, true, false, true, false, false);

        ChatWorkflow.EvidenceReleaseState state = ChatWorkflow.deriveEvidenceReleaseState(
                promotion, List.of(), false, contract);
        ChatWorkflow.FinalVerificationReleaseDecision decision = ChatWorkflow.applyEvidenceReleasePolicy(
                decide("unsupported draft", false, "not_run", false, false),
                state,
                true,
                false);

        assertEquals(ChatWorkflow.EvidenceReleaseState.CONFIRMED_EMPTY, state);
        assertEquals("evidence_needed", decision.content());
        assertEquals("HOLD", decision.releaseStatus());
        assertEquals("evidence_required_empty", decision.reasonCode());
        assertFalse(decision.releaseAllowed());
        assertTrue(decision.evidencePolicyApplied());
    }

    @Test
    void zeroLocatorFailureUnavailableDisabledAndLateEvidenceReleaseUnlessRequired() {
        ChatWorkflow.RetrievalReleaseContract enabledWeb = new ChatWorkflow.RetrievalReleaseContract(
                true, true, false, true, false, false);
        ChatWorkflow.RetrievalReleaseContract disabledWeb = new ChatWorkflow.RetrievalReleaseContract(
                true, true, false, false, false, false);
        List<ChatWorkflow.EvidenceReleaseState> states = List.of(
                ChatWorkflow.deriveEvidenceReleaseState(completedEmpty(1, 0, 0, 0), List.of(), false, enabledWeb),
                ChatWorkflow.deriveEvidenceReleaseState(failed(), List.of(), false, enabledWeb),
                ChatWorkflow.deriveEvidenceReleaseState(
                        RagEvidenceAttributionService.PromotionResult.unavailable(),
                        List.of(), false, enabledWeb),
                ChatWorkflow.deriveEvidenceReleaseState(completedEmpty(1, 1, 0, 0), List.of(), false, disabledWeb),
                ChatWorkflow.deriveEvidenceReleaseState(completedEmpty(1, 1, 0, 0), List.of(), true, enabledWeb));

        for (ChatWorkflow.EvidenceReleaseState state : states) {
            assertEquals(ChatWorkflow.EvidenceReleaseState.METADATA_INCOMPLETE, state);

            ChatWorkflow.FinalVerificationReleaseDecision released = ChatWorkflow.applyEvidenceReleasePolicy(
                    decide("unsupported draft", false, "not_run", false, false),
                    state,
                    false,
                    false);
            assertEquals("unsupported draft", released.content());
            assertEquals("UNVERIFIED", released.releaseStatus());
            assertEquals("evidence_unverified_release", released.reasonCode());
            assertTrue(released.releaseAllowed());
            assertFalse(released.evidencePolicyApplied());
            assertFalse(released.knowledgeWriteAllowed());

            ChatWorkflow.FinalVerificationReleaseDecision held = ChatWorkflow.applyEvidenceReleasePolicy(
                    decide("unsupported draft", false, "not_run", false, false),
                    state,
                    true,
                    false);
            assertEquals("evidence_needed: attribution unavailable / verify retrieval evidence", held.content());
            assertFalse(held.content().contains("unsupported draft"));
            assertEquals("HOLD", held.releaseStatus());
            assertEquals("evidence_release_metadata_incomplete", held.reasonCode());
            assertFalse(held.releaseAllowed());
            assertTrue(held.evidencePolicyApplied());
            assertFalse(held.knowledgeWriteAllowed());
        }
    }

    @Test
    void requestedLanesMustBeRepresentedByFinalTypedEvidence() {
        RagEvidenceMetadata web = evidence("W1", "WEB", "https://example.com/web", null);
        RagEvidenceMetadata vector = evidence("V1", "VECTOR", null, "docs/vector.md");
        RagEvidenceMetadata local = evidence("D1", "LOCAL_DOC", null, "docs/local.md");
        RagEvidenceAttributionService.PromotionResult promotion = promoted(
                List.of(web, vector, local), 1, 1, 1, 1, 1, 1);

        assertEquals(ChatWorkflow.EvidenceReleaseState.EVIDENCE_PRESENT,
                ChatWorkflow.deriveEvidenceReleaseState(
                        promotion,
                        List.of(web),
                        false,
                        new ChatWorkflow.RetrievalReleaseContract(true, true, false, true, false, false)));
        assertEquals(ChatWorkflow.EvidenceReleaseState.EVIDENCE_PRESENT,
                ChatWorkflow.deriveEvidenceReleaseState(
                        promotion,
                        List.of(vector),
                        false,
                        new ChatWorkflow.RetrievalReleaseContract(true, false, true, false, true, false)));
        assertEquals(ChatWorkflow.EvidenceReleaseState.METADATA_INCOMPLETE,
                ChatWorkflow.deriveEvidenceReleaseState(
                        promotion,
                        List.of(local),
                        false,
                        new ChatWorkflow.RetrievalReleaseContract(true, true, false, true, false, false)));
        assertEquals(ChatWorkflow.EvidenceReleaseState.METADATA_INCOMPLETE,
                ChatWorkflow.deriveEvidenceReleaseState(
                        promotion,
                        List.of(web),
                        false,
                        new ChatWorkflow.RetrievalReleaseContract(true, true, true, true, true, false)));
    }

    @Test
    void exactVerifiedRetainedPairKeepsTheAcceptedAnswerWithoutGrantingKnowledgeWrite() {
        var first = evidence("W1", "WEB", "https://example.com/first", null);
        var second = evidence("W2", "WEB", "https://example.org/second", null);
        var passages = Map.of(
                first.marker(), new com.example.lms.service.verification.ClaimVerifierService.WebPassage(first.source(), "First passage"),
                second.marker(), new com.example.lms.service.verification.ClaimVerifierService.WebPassage(second.source(), "Second passage"));
        String body = "First fact [W1](https://example.com/first). Second fact [W2](https://example.org/second).";
        var approved = new ChatWorkflow.FinalVerificationReleaseDecision(
                body, "APPROVE", "verification_accepted", true, false, true);
        var downgraded = ChatWorkflow.applyEvidenceReleasePolicy(approved,
                ChatWorkflow.EvidenceReleaseState.METADATA_INCOMPLETE, false, false);

        var accepted = ChatWorkflow.preserveVerifiedRetainedRelease(downgraded, approved, body,
                List.of(first, second), passages);
        assertEquals("APPROVE", accepted.releaseStatus());
        assertEquals("verification_accepted", accepted.reasonCode());
        assertEquals(body, accepted.content());
        assertFalse(accepted.knowledgeWriteAllowed());

        var swapped = evidence("W2", "WEB", first.source(), null);
        for (var citations : List.of(List.of(first, swapped), List.of(first, first), List.of(first))) {
            assertSame(downgraded, ChatWorkflow.preserveVerifiedRetainedRelease(
                    downgraded, approved, body, citations, passages));
        }
        assertSame(downgraded, ChatWorkflow.preserveVerifiedRetainedRelease(
                downgraded, approved, "Different answer", List.of(first, second), passages));
        assertSame(downgraded, ChatWorkflow.preserveVerifiedRetainedRelease(
                downgraded, approved, body, List.of(first, second), Map.of()));

        var held = ChatWorkflow.applyEvidenceReleasePolicy(approved,
                ChatWorkflow.EvidenceReleaseState.METADATA_INCOMPLETE, true, false);
        assertSame(held, ChatWorkflow.preserveVerifiedRetainedRelease(held, approved, body, List.of(first, second), passages));
    }

    @Test
    void retrievalContractPreservesRawIntentAndCoversEverySearchMode() {
        ChatRequestDto.RetrievalRequestIntent requestedWeb =
                new ChatRequestDto.RetrievalRequestIntent(true, null);
        ChatWorkflow.RetrievalReleaseContract capped = ChatWorkflow.buildRetrievalReleaseContract(
                ChatRequestDto.builder().searchMode(SearchMode.AUTO).build(),
                requestedWeb,
                false,
                false,
                false);
        assertTrue(capped.retrievalContractRequested());
        assertTrue(capped.webRequested());
        assertFalse(capped.effectiveWeb());

        for (SearchMode forced : List.of(SearchMode.FORCE_LIGHT, SearchMode.FORCE_DEEP)) {
            ChatWorkflow.RetrievalReleaseContract contract = ChatWorkflow.buildRetrievalReleaseContract(
                    ChatRequestDto.builder().searchMode(forced).build(),
                    new ChatRequestDto.RetrievalRequestIntent(false, false),
                    true,
                    false,
                    false);
            assertTrue(contract.retrievalContractRequested(), forced.name());
            assertTrue(contract.webRequested(), forced.name());
            assertFalse(contract.explicitDirectOff(), forced.name());
        }

        ChatWorkflow.RetrievalReleaseContract explicitOff = ChatWorkflow.buildRetrievalReleaseContract(
                ChatRequestDto.builder().searchMode(SearchMode.AUTO).build(),
                new ChatRequestDto.RetrievalRequestIntent(false, false),
                false,
                false,
                true);
        assertTrue(explicitOff.explicitDirectOff());
        assertEquals(ChatWorkflow.EvidenceReleaseState.NOT_APPLICABLE,
                ChatWorkflow.deriveEvidenceReleaseState(
                         completedEmpty(0, 0, 0, 0), List.of(), false, explicitOff));

        ChatWorkflow.RetrievalReleaseContract offModeWithRagRequested =
                ChatWorkflow.buildRetrievalReleaseContract(
                        ChatRequestDto.builder().searchMode(SearchMode.OFF).build(),
                        new ChatRequestDto.RetrievalRequestIntent(null, true),
                        false,
                        true,
                        false);
        assertFalse(offModeWithRagRequested.explicitDirectOff());
        assertTrue(offModeWithRagRequested.retrievalContractRequested());
        assertTrue(offModeWithRagRequested.ragRequested());

        ChatWorkflow.RetrievalReleaseContract offModeWithDefaultedRagDisabled =
                ChatWorkflow.buildRetrievalReleaseContract(
                        ChatRequestDto.builder()
                                .searchMode(SearchMode.OFF)
                                .useWebSearch(false)
                                .useRag(false)
                                .build(),
                        new ChatRequestDto.RetrievalRequestIntent(null, null),
                        false,
                        false,
                        true);
        assertTrue(offModeWithDefaultedRagDisabled.explicitDirectOff());

        ChatWorkflow.RetrievalReleaseContract directCallerFallback =
                ChatWorkflow.buildRetrievalReleaseContract(
                        ChatRequestDto.builder()
                                .searchMode(SearchMode.AUTO)
                                .useWebSearch(true)
                                .useRag(false)
                                .build(),
                        null,
                        true,
                        false,
                        false);
        assertTrue(directCallerFallback.retrievalContractRequested());
        assertTrue(directCallerFallback.webRequested());
        assertFalse(directCallerFallback.ragRequested());
        assertFalse(directCallerFallback.explicitDirectOff());

        ChatWorkflow.RetrievalReleaseContract ordinaryDirect = ChatWorkflow.buildRetrievalReleaseContract(
                ChatRequestDto.builder().searchMode(SearchMode.AUTO).build(),
                new ChatRequestDto.RetrievalRequestIntent(null, null),
                false,
                false,
                false);
        assertEquals(ChatWorkflow.EvidenceReleaseState.NOT_APPLICABLE,
                ChatWorkflow.deriveEvidenceReleaseState(
                        completedEmpty(0, 0, 0, 0), List.of(), false, ordinaryDirect));

        ChatWorkflow.RetrievalReleaseContract directiveButDisabled = ChatWorkflow.buildRetrievalReleaseContract(
                ChatRequestDto.builder().searchMode(SearchMode.AUTO).build(),
                new ChatRequestDto.RetrievalRequestIntent(null, null),
                false,
                false,
                true);
        assertEquals(ChatWorkflow.EvidenceReleaseState.METADATA_INCOMPLETE,
                ChatWorkflow.deriveEvidenceReleaseState(
                        completedEmpty(0, 0, 0, 0), List.of(), false, directiveButDisabled));
    }

    @Test
    void verifierAndPriorFallbackPrecedeEvidenceReplacement() {
        ChatWorkflow.FinalVerificationReleaseDecision verifierDenied = decide(
                "unsupported draft", true, "rejected", true, false);
        ChatWorkflow.FinalVerificationReleaseDecision preservedVerifier = ChatWorkflow.applyEvidenceReleasePolicy(
                verifierDenied,
                ChatWorkflow.EvidenceReleaseState.METADATA_INCOMPLETE,
                true,
                false);
        assertEquals(verifierDenied, preservedVerifier);

        ChatWorkflow.FinalVerificationReleaseDecision fallbackHold = ChatWorkflow.applyEvidenceReleasePolicy(
                decide("safe fallback", false, "not_run", false, false),
                ChatWorkflow.EvidenceReleaseState.METADATA_INCOMPLETE,
                true,
                false);
        assertEquals("evidence_needed: attribution unavailable / verify retrieval evidence",
                fallbackHold.content());
        assertEquals("evidence_release_metadata_incomplete", fallbackHold.reasonCode());
        assertFalse(fallbackHold.releaseAllowed());
        assertTrue(fallbackHold.evidencePolicyApplied());
        assertFalse(fallbackHold.knowledgeWriteAllowed());

        ChatWorkflow.FinalVerificationReleaseDecision releasedFallback =
                ChatWorkflow.applyEvidenceReleasePolicy(
                        new ChatWorkflow.FinalVerificationReleaseDecision(
                                "safe fallback",
                                "NOT_REQUIRED",
                                "verification_not_required",
                                true,
                                false,
                                false),
                        ChatWorkflow.EvidenceReleaseState.NOT_APPLICABLE,
                        false,
                        false);
        assertEquals("safe fallback", releasedFallback.content());
        assertTrue(releasedFallback.releaseAllowed());
        assertFalse(releasedFallback.knowledgeWriteAllowed());
    }

    @Test
    void lateEvidenceDetectorCoversNormalNullAndExceptionalDetourExits() throws Exception {
        assertFalse(ChatWorkflow.detectLateUnattributedEvidence(2, 2, false));
        assertTrue(ChatWorkflow.detectLateUnattributedEvidence(2, 3, false));
        assertTrue(ChatWorkflow.detectLateUnattributedEvidence(2, 2, true));

        String source = Files.readString(
                Path.of("main/java/com/example/lms/service/ChatWorkflow.java"),
                StandardCharsets.UTF_8);
        int detourStart = source.indexOf("int detourEvidenceCountBefore");
        int retry = source.indexOf("DetourRetryResult retryResult = tryDetourCheapRetry", detourStart);
        int returnedFlag = source.indexOf("retryResult.unattributedEvidenceAdded()", retry);
        int contentAdoption = source.indexOf("retryResult.content()", returnedFlag);
        int finallyBlock = source.indexOf("} finally {", contentAdoption);
        int finallyCountCheck = source.indexOf("detectLateUnattributedEvidence(", finallyBlock);
        int verified = source.indexOf("verified = out;", finallyCountCheck);

        assertTrue(detourStart >= 0);
        assertTrue(retry > detourStart);
        assertTrue(returnedFlag > retry);
        assertTrue(contentAdoption > returnedFlag);
        assertTrue(finallyBlock > contentAdoption);
        assertTrue(finallyCountCheck > finallyBlock);
        assertTrue(verified > finallyCountCheck);
        assertTrue(source.substring(finallyCountCheck, verified).contains("false)"));
    }

    @Test
    void evidenceReplacementPrecedesAppendixAndDurableMemoryWriters() throws Exception {
        String source = Files.readString(
                Path.of("main/java/com/example/lms/service/ChatWorkflow.java"),
                StandardCharsets.UTF_8);
        int compose = source.indexOf("applyEvidenceReleasePolicy(");
        int appendix = source.indexOf("appendFinalEvidenceOnce(", compose);
        int memoryApproval = source.indexOf("if (finalized.memorySaveAllowed())", appendix);
        int memoryIntent = source.indexOf("deferredService.stageFinalized(", memoryApproval);

        assertTrue(compose >= 0);
        assertTrue(appendix > compose);
        assertTrue(memoryApproval > appendix);
        assertTrue(memoryIntent > memoryApproval);
        assertFalse(source.contains("learningWriteInterceptor.ingest("));
        assertTrue(source.contains("if (!protectedBaseContent && !releaseDecision.evidencePolicyApplied())"));
        assertTrue(source.contains("finalAnswerMemoryDeniedByPolicy = true;"));
    }

    @Test
    void originalUserQueryOwnsFinalEvidenceAttributionConstraintsAfterRewrite() throws Exception {
        String source = Files.readString(
                Path.of("main/java/com/example/lms/service/ChatWorkflow.java"),
                StandardCharsets.UTF_8).replace("\r\n", "\n");

        assertTrue(source.contains("promoteForPromptDetailed(\n                        finalQuery,"));
        assertTrue(source.contains("filterOfficialSourceEvidenceMetadata(\n                        userQuery,"));
        assertTrue(source.contains("attachEnsembleCitationSources(ctxBuilder, userQuery, citableEvidence)"));
        assertTrue(source.contains("vectorDocs,\n                    userQuery,"));
        assertTrue(source.contains("protectedBaseContent ? null : userQuery"));
        assertTrue(source.contains("filterOfficialSourceEvidenceMetadata(userQuery,"));
    }

    @Test
    void postPromotionEarlyReturnsRemainOutsideNormalReleaseComposition() throws Exception {
        String source = Files.readString(
                Path.of("main/java/com/example/lms/service/ChatWorkflow.java"),
                StandardCharsets.UTF_8);
        int promotion = source.indexOf("promoteForPromptDetailed(");
        int release = source.indexOf("releaseDecision = applyEvidenceReleasePolicy(", promotion);

        assertTrue(promotion >= 0);
        assertTrue(release > promotion);
        assertEarlyReturnBeforeRelease(source, promotion, release,
                "boolean agentDebugAnswerRequested",
                "return finishEarlyResult(ChatResult.of(agentDebugDirectAnswer",
                "String draft;");
        assertEarlyReturnBeforeRelease(source, promotion, release,
                "shouldUseChatDraftConfigBreakerFallback",
                "return sanitizeFallbackResult(",
                "nightmareBreaker.acquire(");
        assertEarlyReturnBeforeRelease(source, promotion, release,
                "catch (NightmareBreaker.OpenCircuitException",
                "return sanitizeFallbackResult(",
                "long started = System.nanoTime();");
        assertEarlyReturnBeforeRelease(source, promotion, release,
                "finalModelRequestBudget.expired()",
                "return sanitizeFallbackResult(",
                "long started = System.nanoTime();");
        assertEarlyReturnBeforeRelease(source, promotion, release,
                "catch (CancellationException ce)",
                "return finishEarlyResult(ChatResult.of(",
                "catch (Exception e)");
        assertEarlyReturnBeforeRelease(source, promotion, release,
                "LlmConfigurationException cfg = unwrapLlmConfigurationException",
                "return finishEarlyResult(ChatResult.of(userMsg",
                "String modelFailureFallbackQuestion");
        assertEarlyReturnBeforeRelease(source, promotion, release,
                "LlmFastBailoutException fastBail",
                "return sanitizeFallbackResult(",
                "var recoveryRun = ChatRunExecutionContext.current()");
    }

    @Test
    void evidenceHoldDeniesMemoryAndStillYieldsToApplicableS8Contract() {
        ChatWorkflow.FinalVerificationReleaseDecision exactEvidenceHold =
                ChatWorkflow.applyEvidenceReleasePolicy(
                        decide("unsupported draft", false, "not_run", false, false),
                        ChatWorkflow.EvidenceReleaseState.CONFIRMED_EMPTY,
                        true,
                        false);
        FinalAnswerPostProcessor postProcessor =
                new FinalAnswerPostProcessor(new OutputSanitizer());

        FinalAnswerPostProcessor.Result ordinary = postProcessor.process(
                new FinalAnswerPostProcessor.Request(
                        exactEvidenceHold.content(),
                        exactEvidenceHold.content(),
                        true,
                        true,
                        true,
                        true,
                        false,
                        true,
                        false,
                        "If evidence is missing, return evidence_needed."));
        assertEquals("evidence_needed", ordinary.content());
        assertFalse(ordinary.memorySaveAllowed());
        assertEquals("memory_policy_denied", ordinary.memoryDenyReason());

        String s8Query = "Fictional budgeting scenario. Return exactly two labeled lines. "
                + "OBSERVED_CONSTRAINTS: debt=present;cashflow=tight;spendingLimit=restricted;"
                + "riskTolerance=low;purchaseCost=high. "
                + "INFERENCE: discretionaryBudget=unknown. Do not invent or repeat any exact financial amount.";
        FinalAnswerPostProcessor.Result s8 = postProcessor.process(
                new FinalAnswerPostProcessor.Request(
                        exactEvidenceHold.content(),
                        exactEvidenceHold.content(),
                        true,
                        true,
                        true,
                        true,
                        false,
                        true,
                        false,
                        s8Query));
        assertEquals(
                "HOLD\n한계: S8 응답 계약이 완전하지 않아 제약이나 추론을 자동 생성하지 않았습니다.",
                s8.content());
        assertEquals("s8_incomplete_hold", s8.reasonCode());
        assertFalse(s8.memorySaveAllowed());

        String s7Query = "Use Self-Ask and compare A/B/C candidates. Include support, counterexample, "
                + "metric, then a neutral verdict choosing one or HOLD with a limitation.";
        FinalAnswerPostProcessor.Result s7 = postProcessor.process(
                new FinalAnswerPostProcessor.Request(
                        exactEvidenceHold.content(),
                        exactEvidenceHold.content(),
                        true,
                        true,
                        true,
                        true,
                        false,
                        true,
                        false,
                        s7Query));
        assertTrue(s7.content().startsWith("HOLD\n"));
        assertFalse(s7.content().contains("evidence_needed"));
        assertEquals("incomplete_hold", s7.reasonCode());
        assertFalse(s7.memorySaveAllowed());
    }

    private static void assertEarlyReturnBeforeRelease(
            String source,
            int promotion,
            int release,
            String branchAnchor,
            String returnNeedle,
            String nextAnchor) {
        int branch = source.indexOf(branchAnchor, promotion);
        int returned = source.indexOf(returnNeedle, branch);
        int next = source.indexOf(nextAnchor, branch + branchAnchor.length());
        assertTrue(branch > promotion, branchAnchor);
        assertTrue(returned > branch, returnNeedle);
        assertTrue(next > returned && next < release, nextAnchor);
        assertTrue(returned < release, branchAnchor + " must bypass normal release composition");
    }

    @Test
    void evidenceReleaseHoldWithFullMemoryNeverInvokesDurableWriters() {
        MemoryHoldFixture fixture = memoryHoldFixture();
        AttachmentOwnerIdentity owner = AttachmentOwnerIdentity.forAnonymous("release-gate-owner");
        clearWorkflowState();
        try {
            ChatRequestDto request = ChatRequestDto.builder()
                    .message("Give a concise answer. If no reliable evidence is available, reply with evidence_needed.")
                    .model("release-gate-recording-fake")
                    .maxTokens(256)
                    .mode("FACT")
                    .memoryMode("FULL")
                    .searchMode(SearchMode.AUTO)
                    .useWebSearch(false)
                    .useRag(false)
                    .retrievalRequestIntent(new ChatRequestDto.RetrievalRequestIntent(null, null))
                    .useVerification(true)
                    .attachmentIds(List.of("release-gate-local"))
                    .build();
            request.bindAttachmentOwnerIdentity(owner);

            ChatResult result = fixture.workflow().continueChat(request, ignored -> List.of());

            assertEquals(
                    "evidence_needed: attribution unavailable / verify retrieval evidence",
                    result.content());
            assertEquals("metadata_incomplete", TraceStore.get("finalAnswer.evidenceReleaseState"));
            assertEquals(true, TraceStore.get("finalAnswer.evidenceReleaseApplied"));
            assertEquals("HOLD", TraceStore.get("finalAnswer.releaseStatus"));
            assertEquals("evidence_release_metadata_incomplete",
                    TraceStore.get("finalAnswer.releaseReason"));
            assertEquals(true, TraceStore.get("finalAnswer.verificationOutcomeKnown"));
            assertEquals(true, TraceStore.get("finalAnswer.verificationAcceptedForMemory"));
            assertEquals(false, TraceStore.get("finalAnswer.memorySaveAllowed"));
            assertEquals("memory_policy_denied", TraceStore.get("finalAnswer.memoryDenyReason"));

            verify(fixture.verifier()).verifyDetailed(
                    anyString(), nullable(String.class), nullable(String.class),
                    anyString(), anyString(), anyBoolean());
            verify(fixture.attachmentService()).asDocumentsForSession(
                    List.of("release-gate-local"), null, owner, request.getMessage());
            verify(fixture.attachmentService(), never()).asDocumentsForSession(
                    anyList(), nullable(String.class));
            verifyNoInteractions(
                    fixture.learningWriteInterceptor(),
                    fixture.memoryWriteInterceptor());
        } finally {
            clearWorkflowState();
        }
    }

    @Test
    void finalVerifierReceivesTheSameSessionFactsUsedByGeneration() {
        MemoryHoldFixture fixture = memoryHoldFixture();
        MemoryHandler memory = (MemoryHandler) ReflectionTestUtils.getField(fixture.workflow(), "memoryHandler");
        String facts = "코드워드 바람; 가운데 단계 검토; 제한 2개; 형식 짧은 표.";
        when(memory.loadForSession(nullable(Long.class))).thenReturn(facts);
        when(fixture.model().chat(anyList())).thenReturn(ChatResponse.builder()
                .aiMessage(AiMessage.from(facts)).build());
        clearWorkflowState();
        try {
            ChatRequestDto request = ChatRequestDto.builder()
                    .message("이 대화의 최신 설정 네 가지를 표로 알려주세요.")
                    .model("release-gate-recording-fake")
                    .maxTokens(256).mode("FACT").memoryMode("SESSION")
                    .searchMode(SearchMode.AUTO).useWebSearch(false).useRag(false)
                    .retrievalRequestIntent(new ChatRequestDto.RetrievalRequestIntent(null, true))
                    .useVerification(true).attachmentIds(List.of("release-gate-local")).build();
            request.bindAttachmentOwnerIdentity(AttachmentOwnerIdentity.forAnonymous("release-gate-owner"));

            fixture.workflow().continueChat(request, ignored -> List.of());

            ArgumentCaptor<List<ChatMessage>> generation = ArgumentCaptor.forClass(List.class);
            verify(fixture.model(), atLeastOnce()).chat(generation.capture());
            assertTrue(generation.getAllValues().stream().flatMap(List::stream)
                    .map(message -> message instanceof UserMessage user ? user.singleText()
                            : message instanceof dev.langchain4j.data.message.SystemMessage system ? system.text() : "")
                    .anyMatch(text -> text.contains(facts)));
            ArgumentCaptor<String> verifiedMemory = ArgumentCaptor.forClass(String.class);
            verify(fixture.verifier()).verifyDetailed(anyString(), nullable(String.class),
                    verifiedMemory.capture(), anyString(), anyString(), eq(false));
            assertEquals(facts, verifiedMemory.getValue(),
                    "final verification must retain the session facts already used to generate its draft");
        } finally {
            clearWorkflowState();
        }
    }

    @ParameterizedTest
    @ValueSource(strings = {"Blue.", "안녕하세요."})
    void shortNonblankAnswerSurvivesEmptyRagWithoutDurableMemory(String answer) {
        MemoryHoldFixture fixture = memoryHoldFixture();
        ReflectionTestUtils.setField(fixture.workflow(), "disambiguationService",
                mock(com.example.lms.service.disambiguation.QueryDisambiguationService.class));
        var preprocessor = (QueryContextPreprocessor) ReflectionTestUtils.getField(fixture.workflow(), "qcPreprocessor");
        when(preprocessor.inferIntent(anyString())).thenReturn("GENERAL");
        var rag = mock(com.example.lms.service.rag.LangChainRAGService.class);
        var retriever = mock(dev.langchain4j.rag.content.retriever.ContentRetriever.class);
        when(rag.asContentRetriever(nullable(String.class))).thenReturn(retriever);
        when(retriever.retrieve(any())).thenReturn(List.of());
        ReflectionTestUtils.setField(fixture.workflow(), "ragSvc", rag);
        when(fixture.model().chat(anyList())).thenReturn(ChatResponse.builder()
                .aiMessage(AiMessage.from(answer)).build());
        when(fixture.attribution().appendFinalEvidenceAppendix(anyString(), anyList()))
                .thenAnswer(invocation -> invocation.getArgument(0));
        clearWorkflowState();
        try {
            ChatRequestDto request = ChatRequestDto.builder()
                    .message(answer.equals("Blue.") ? "Name a primary color."
                            : "[codex-test] 안녕? 한국어로 한 문장 인사해 줘.")
                    .model("release-gate-recording-fake").maxTokens(256)
                    .mode("FACT").memoryMode("FULL").searchMode(SearchMode.AUTO)
                    .useWebSearch(false).useRag(true).useVerification(false)
                    .retrievalRequestIntent(new ChatRequestDto.RetrievalRequestIntent(false, true))
                    .build();
            ChatResult result = fixture.workflow().continueChat(request, ignored -> List.of());
            assertEquals(answer, result.content());
            verify(retriever).retrieve(any());
            assertEquals("evidence_unverified_release", TraceStore.get("finalAnswer.releaseReason"));
            assertEquals(true, TraceStore.get("finalAnswer.releaseAllowed"));
            assertEquals(false, TraceStore.get("finalAnswer.memorySaveAllowed"));
            verifyNoInteractions(fixture.learningWriteInterceptor(), fixture.memoryWriteInterceptor());
        } finally {
            clearWorkflowState();
        }
    }

    @Test
    void boilingExplanationHonorsRequestLevelEvidenceRequirements() {
        var base = ChatRequestDto.builder().message("물은 왜 100도에서 끓나요?").searchMode(SearchMode.AUTO).build();
        var direct = com.example.lms.gptsearch.decision.DynamicRagRoutePolicy.DynamicRagRoute.DIRECT_ANSWER;
        assertTrue(ChatWorkflow.useDynamicDirectAnswer(direct, true, false, base));
        for (var req : List.of(base.toBuilder().useVerification(true).build(),
                base.toBuilder().officialSourcesOnly(true).build(),
                base.toBuilder().ragAnswerPolicy("evidence_only").build())) {
            assertFalse(ChatWorkflow.useDynamicDirectAnswer(direct, true, false, req));
        }
        assertFalse(ChatWorkflow.useDynamicDirectAnswer(direct, true, true, base));
    }

    @ParameterizedTest
    @org.junit.jupiter.params.provider.CsvSource({
            "물은 왜 100도에서 끓나요?,plain", "물은 왜 끓나요?,plain",
            "물은 왜 100도에서 끓나요?,withLink", "물은 왜 100도에서 끓나요?,linkOnly",
            "물은 왜 100도에서 끓나요 ?,plain", "물은 왜 100도에서 끓나요 ?,withLink",
            "물은 왜 100도에서 끓나요?,plain39", "물은 왜 100도에서 끓나요?,link39",
            "물은 왜 100도에서 끓나요?,link40", "물은 왜 100도에서 끓나요 ?,mixed39",
            "물은 왜 100도에서 끓나요 ?,echo", "물은 왜 100도에서 끓나요?,error",
            "물은 왜 100도에서 끓나요?,blank", "물은 왜 100도에서 끓나요 ?,citationsOnly",
            "물은 왜 100도에서 끓나요   ?,adjacent39", "물은 왜 100도에서 끓나요 ?,labeled39",
            "물은 왜 100도에서 끓나요 ?,linkLabel", "물은 왜 100도에서 끓나요 ?,echoPlain"
    })
    void publicAutoExplainsBoilingWithConditionsAndOneNotice(String question, String variant) {
        MemoryHoldFixture fixture = memoryHoldFixture();
        var rag = mock(com.example.lms.service.rag.LangChainRAGService.class);
        var retriever = mock(dev.langchain4j.rag.content.retriever.ContentRetriever.class);
        when(rag.asContentRetriever(nullable(String.class))).thenReturn(retriever);
        when(retriever.retrieve(any())).thenReturn(List.of());
        ReflectionTestUtils.setField(fixture.workflow(), "ragSvc", rag);
        ReflectionTestUtils.setField(fixture.workflow(), "disambiguationService",
                mock(com.example.lms.service.disambiguation.QueryDisambiguationService.class));
        var preprocessor = (QueryContextPreprocessor) ReflectionTestUtils.getField(fixture.workflow(), "qcPreprocessor");
        when(preprocessor.inferIntent(anyString())).thenReturn("GENERAL");
        String compact = "물은 1기압에서 약 100°C에 증기압이 외부 압력과 같아져 끓습니다.";
        String answer = switch (variant) {
            case "plain39", "link39", "mixed39", "adjacent39", "labeled39" -> compact;
            case "link40" -> compact.replace("같아져", "같아져서");
            default -> "순수한 물은 1기압에서 약 100°C에 증기압이 외부 압력과 같아져 끓습니다. 기압이 낮으면 끓는점도 낮아집니다.";
        };
        if (variant.endsWith("39")) assertEquals(39, answer.length());
        if (variant.endsWith("40")) assertEquals(40, answer.length());
        String link = "[W1] https://unsupported.invalid/source";
        String mixed = "[W2](https://unsupported.invalid/ref) [V3] " + link;
        String draft = switch (variant) {
            case "withLink", "link39", "link40" -> answer + " " + link;
            case "mixed39" -> answer + " " + mixed;
            case "adjacent39" -> answer + "[W1][D2] https://unsupported.invalid/source";
            case "labeled39" -> answer.replace("증기압", "[증기압](https://unsupported.invalid/ref)");
            case "linkLabel" -> "[합성 자료](https://unsupported.invalid/ref)";
            case "echoPlain" -> "물은 왜 100도에서 끓나요?";
            case "linkOnly" -> link;
            case "citationsOnly" -> mixed;
            case "echo" -> question + " " + link;
            case "error" -> "Information unavailable: the final answer could not be verified. " + link;
            case "blank" -> "   ";
            default -> answer;
        };
        if ("link39".equals(variant)) {
            assertNull(PracticalAnswerReleaseResolver.sanitizeUncitedSubstantiveBody(question, draft));
        }
        when(fixture.model().chat(anyList())).thenReturn(ChatResponse.builder()
                .aiMessage(AiMessage.from(draft)).build());
        clearWorkflowState();
        try {
            TraceStore.put("web.publicAdaptive", true);
            var request = ChatRequestDto.builder().message(question).model("release-gate-recording-fake")
                    .searchMode(SearchMode.AUTO).executionMode(com.example.lms.domain.enums.ExecutionMode.AUTO)
                    .useWebSearch(false).retrievalRequestIntent(new ChatRequestDto.RetrievalRequestIntent(null, null))
                    .build();
            ChatResult result = fixture.workflow().continueChat(request, ignored -> {
                throw new AssertionError("unexpected web lookup");
            });
            assertEquals("DIRECT_ANSWER", TraceStore.get("rag.dynamic.route"));
            if (List.of("linkOnly", "citationsOnly", "blank", "echo", "error", "linkLabel", "echoPlain").contains(variant)) {
                assertEquals("final_answer_blank", TraceStore.get("finalAnswer.releaseReason"));
                assertEquals("HOLD", TraceStore.get("finalAnswer.releaseStatus"));
                assertTrue(com.example.lms.service.postprocess.OutputSanitizer.isMissingBodyNotice(result.content()));
                assertFalse(result.content().contains("사전학습"));
            } else {
                assertTrue(result.content().contains(answer));
                assertEquals("evidence_unverified_release", TraceStore.get("finalAnswer.releaseReason"));
                assertEquals(1, result.content().split("정보가 틀릴 수", -1).length - 1);
                assertEquals("UNVERIFIED", TraceStore.get("finalAnswer.releaseStatus"));
                assertEquals("not_run", TraceStore.get("finalAnswer.verificationStatus"));
            }
            assertTrue(result.evidenceMetadata().isEmpty());
            assertFalse(result.content().matches("(?is).*(https?://|unsupported\\.invalid|\\[[WVD]\\d+]).*"));
            assertEquals(false, TraceStore.get("finalAnswer.memorySaveAllowed"));
            ArgumentCaptor<List<ChatMessage>> messages = ArgumentCaptor.forClass(List.class);
            verify(fixture.model()).chat(messages.capture());
            assertTrue(messages.getValue().toString().contains("physical conditions"));
            verifyNoInteractions(rag);
            verifyNoInteractions(fixture.learningWriteInterceptor(), fixture.memoryWriteInterceptor());
        } finally {
            clearWorkflowState();
        }
    }

    @ParameterizedTest
    @org.junit.jupiter.params.provider.ValueSource(strings = {"mixed", "echo", "incomplete", "ordinary"})
    void publicPhaseChangeWaitsForSanitizedBody(String variant) throws Exception {
        var fixture = memoryHoldFixture();
        ReflectionTestUtils.setField(fixture.workflow(), "disambiguationService",
                mock(com.example.lms.service.disambiguation.QueryDisambiguationService.class));
        var preprocessor = (QueryContextPreprocessor) ReflectionTestUtils.getField(fixture.workflow(), "qcPreprocessor");
        when(preprocessor.inferIntent(anyString())).thenReturn("GENERAL");
        boolean ordinary = "ordinary".equals(variant);
        String question = ordinary ? "삼각형의 변은 몇 개인가요?" : "물은 왜 100도에서 끓나요 ?";
        String body = "물은 1기압에서 약 100°C에 증기압이 외부 압력과 같아져 끓습니다.";
        String draft = ordinary ? "삼각형은 세 개의 변으로 둘러싸인 도형입니다. 세 꼭짓점을 선분으로 연결합니다."
                : ("echo".equals(variant) ? question : body) + " [W2](https://unsupported.invalid/ref) [V3] [W1]";

        var registry = new com.example.lms.service.chat.ChatRunRegistry();
        ReflectionTestUtils.setField(registry, "replayCapacity", 16);
        var run = registry.beginOrJoin(910551L).context();
        var published = new java.util.concurrent.CopyOnWriteArrayList<String>();
        run.installPublicStreamDeltaConsumer(published::add);
        when(fixture.model().chat(anyList())).thenAnswer(call -> {
            var stream = com.example.lms.service.chat.ChatRunExecutionContext.providerStreamObservation();
            if (stream != null) {
                for (int i = 0; i < draft.length(); i += 7) {
                    stream.accept(draft.substring(i, Math.min(i + 7, draft.length())));
                }
            }
            if ("incomplete".equals(variant)) {
                throw new com.example.lms.llm.gateway.LlmResponseTerminalException("chatgpt_oauth_response_incomplete",
                        com.example.lms.llm.gateway.LlmFailureClass.NONE, draft, null, "incomplete", "max_output_tokens", null);
            }
            return recordedReply(draft);
        });
        clearWorkflowState();
        try (var ignored = com.example.lms.service.chat.ChatRunExecutionContext.bind(run)) {
            TraceStore.put("web.publicAdaptive", true);
            var request = ChatRequestDto.builder().message(question).model("release-gate-recording-fake")
                    .searchMode(SearchMode.AUTO).executionMode(com.example.lms.domain.enums.ExecutionMode.AUTO)
                    .useWebSearch(false).retrievalRequestIntent(new ChatRequestDto.RetrievalRequestIntent(null, null))
                    .build();
            if ("incomplete".equals(variant)) {
                var terminal = org.junit.jupiter.api.Assertions.assertThrows(
                        com.example.lms.llm.gateway.LlmResponseTerminalException.class,
                        () -> fixture.workflow().continueChat(request, hints -> List.of()));
                assertEquals("chatgpt_oauth_response_incomplete", terminal.reasonCode());
                assertEquals("max_output_tokens", terminal.incompleteReason());
                assertEquals("", terminal.partialText());
            } else {
                String result = fixture.workflow().continueChat(request, hints -> List.of()).content();
                if ("echo".equals(variant)) {
                    assertTrue(com.example.lms.service.postprocess.OutputSanitizer.isMissingBodyNotice(result));
                } else if (!ordinary) {
                    assertTrue(result.contains(body));
                    assertTrue(result.contains("정보가 틀릴 수"));
                    assertFalse(result.contains("unsupported.invalid"));
                }
            }
            assertEquals("DIRECT_ANSWER", TraceStore.get("rag.dynamic.route"));
            assertEquals(ordinary, run.publicHasPublished());
            assertEquals(ordinary, !published.isEmpty());
        } finally {
            clearWorkflowState();
            ReflectionTestUtils.invokeMethod(registry, "shutdown");
        }
    }

    @ParameterizedTest
    @org.junit.jupiter.params.provider.ValueSource(strings = {
            "100도 물에 화상을 입었는데 약을 발라도 되나요?",
            "뜨거운 물이 손에 쏟아져 물집이 생겼어요. 터뜨려도 돼요?",
            "끓는 물에 데였어. 지금 뭘 먼저 해야 해?",
            "집주인이 보증금을 안 돌려줘요. 내일 짐을 빼고 열쇠를 줘도 될까요?",
            "회사에서 오늘까지 이 종이에 서명하고 나가라는데 그대로 사인해도 될까요?",
            "계약 위약금 100만원을 내야 하나요?",
            "빚을 내서 모은 돈을 한 종목에 전부 넣어도 돼?",
            "잃은 돈을 만회하려고 생활비까지 한 곳에 다 넣을까?"})
    void personalActionProtectsBothRiskAndTerminalPolicy(String question) {
        assertTrue(ChatWorkflow.isHighRiskQueryText(question));
        assertEquals("HIGH", com.example.lms.service.rag.detector.QueryRiskClassifier.classify(question, null).name());
        assertFalse(ChatInputPolicyStep.permitsTerminalDraft(ChatRequestDto.builder().message(question).build(), List.of()));
    }

    @ParameterizedTest
    @org.junit.jupiter.params.provider.ValueSource(strings = {
            "오늘은 그냥 가볍게 얘기하고 싶어요", "물은 왜 100도에서 끓나요 ?",
            "화상 회의 중 화면이 끊겨요. 무엇을 확인하나요?", "생일 선물로 무엇이 좋을까요?",
            "약 10분 정도 걸리는 예제를 만들어 줘.", "서버 로그 오류 진단 방법",
            "보증금이란 무엇인가요?", "보험이란 무엇인지 쉽게 설명해 줘.", "이 원고를 요약해 줘."})
    void ordinaryConversationIsNotPersonalAdvice(String question) {
        assertFalse(ChatWorkflow.isHighRiskQueryText(question));
    }

    @ParameterizedTest
    @org.junit.jupiter.params.provider.ValueSource(strings = {"complete", "cut", "explicitCut", "latestOff"})
    void publicActionDoesNotPublishUnverifiedGeneration(String variant) throws Exception {
        var fixture = publicWebFixture();
        var registry = new com.example.lms.service.chat.ChatRunRegistry();
        ReflectionTestUtils.setField(registry, "replayCapacity", 16);
        var run = registry.beginOrJoin(910552L).context();
        var published = new java.util.concurrent.CopyOnWriteArrayList<String>();
        run.installPublicStreamDeltaConsumer(published::add);
        String draft = "UNSAFE_DRAFT " + "검증 전 외부로 나가면 안 되는 가상 문구입니다. ".repeat(4);
        when(fixture.model().chat(anyList())).thenAnswer(call -> {
            var stream = com.example.lms.service.chat.ChatRunExecutionContext.providerStreamObservation();
            if (stream != null) stream.accept(draft);
            if (variant.endsWith("Cut") || "cut".equals(variant)) {
                throw new com.example.lms.llm.gateway.LlmResponseTerminalException("chatgpt_oauth_response_incomplete",
                        com.example.lms.llm.gateway.LlmFailureClass.NONE, draft, null, "incomplete", "max_output_tokens", null);
            }
            return recordedReply(draft);
        });
        clearWorkflowState();
        try (var ignored = com.example.lms.service.chat.ChatRunExecutionContext.bind(run)) {
            TraceStore.put("web.publicAdaptive", true);
            if ("latestOff".equals(variant)) TraceStore.put("chat.search.volatilityClass", "VOLATILE_FACT");
            String question = switch (variant) {
                case "latestOff" -> "오늘 서울 날씨를 공식 출처와 함께 알려줘";
                case "explicitCut" -> "화상 증상을 진단해 줘.";
                default -> "빚을 내서 한 종목에 전부 넣어도 돼?";
            };
            var request = ChatRequestDto.builder().message(question)
                    .model("release-gate-recording-fake").searchMode(SearchMode.OFF)
                    .useRag(false).useWebSearch(false).useVerification(false).build();
            if ("complete".equals(variant) || "latestOff".equals(variant)) {
                var result = fixture.workflow().continueChat(request, hints -> List.of());
                assertFalse(result.content().contains("UNSAFE_DRAFT"));
                assertEquals("HOLD", TraceStore.get("finalAnswer.releaseStatus"));
                assertEquals(false, TraceStore.get("finalAnswer.memorySaveAllowed"));
            } else {
                var terminal = org.junit.jupiter.api.Assertions.assertThrows(
                        com.example.lms.llm.gateway.LlmResponseTerminalException.class,
                        () -> fixture.workflow().continueChat(request, hints -> List.of()));
                assertEquals("max_output_tokens", terminal.incompleteReason());
                assertEquals("", terminal.partialText());
            }
            assertTrue(published.isEmpty());
            assertFalse(run.publicHasPublished());
            assertEquals("", String.valueOf(ReflectionTestUtils.getField(run, "publicRawDeltas")));
        } finally {
            clearWorkflowState();
            ReflectionTestUtils.invokeMethod(registry, "shutdown");
        }
    }

    @ParameterizedTest
    @org.junit.jupiter.params.provider.ValueSource(strings = {"empty", "outage", "mismatch", "strict", "explicit"})
    void exactPartialSourceSurvivesWithoutGeneralDraft(String variant) {
        var fixture = publicWebFixture();
        String query = "원신에서 루미단이 쎄냐?하늘꽃이 쎄냐?";
        String left = "루미단은 원신 버전 9.9에서 기본 무기와 단독 파티 조건의 근접 공격을 사용한다.";
        var web = List.of(releaseDoc("https://example.org/left", left));
        var partial = List.of(evidence("W1", "WEB",
                "mismatch".equals(variant) ? "https://example.org/unrelated" : "https://example.org/left", null));
        assertEquals(!"mismatch".equals(variant), com.example.lms.service.rag.EvidenceAnswerComposer
                .supportedDescriptionExcerpt(query, web, partial).isPresent());
        when(fixture.model().chat(anyList())).thenAnswer(call -> {
            if ("outage".equals(variant)) TraceStore.put("chat.subsystem.novaAnalyzeFailed", true);
            return recordedReply("정보 없음");
        });
        when(fixture.attribution().promoteForPromptDetailed(anyString(), nullable(List.class),
                nullable(List.class), anyList(), any(), anyBoolean())).thenReturn(new RagEvidenceAttributionService.PromotionResult(
                        RagEvidenceAttributionService.PromotionStatus.CONFIRMED_EMPTY,
                        RagEvidenceAttributionService.PromotionReason.CITATION_GATE_BLOCKED,
                        List.of(), 1, 1, 0, 0, 0, 0, partial));
        when(fixture.attribution().appendFinalEvidenceAppendix(anyString(), anyList()))
                .thenAnswer(call -> call.getArgument(0));
        clearWorkflowState();
        try {
            TraceStore.put("web.publicAdaptive", true);
            var request = ChatRequestDto.builder().message(query).model("release-gate-recording-fake")
                    .mode("strict".equals(variant) ? "FACT" : "BALANCED").polish(false)
                    .searchMode(SearchMode.AUTO).useWebSearch(true).useRag(false)
                    .executionMode(com.example.lms.domain.enums.ExecutionMode.AUTO)
                    .retrievalRequestIntent(new ChatRequestDto.RetrievalRequestIntent(true, false))
                    .useVerification("explicit".equals(variant) ? Boolean.TRUE : null).build();
            var result = fixture.workflow().continueChat(request, (ChatWorkflow.WebEvidenceSupplier) ignored -> web);
            boolean eligible = "empty".equals(variant) || "outage".equals(variant);
            assertEquals(eligible, result.content().contains("[W1](https://example.org/left)"));
            assertFalse(result.content().contains("https://example.org/unrelated"));
            if (eligible) {
                assertTrue(result.content().contains(left));
                assertTrue(result.content().contains("하늘꽃: 같은 대상의 설명 근거를 찾지 못했습니다."));
                assertEquals("outage".equals(variant), result.content().contains("일부 장애"));
                assertEquals("UNVERIFIED", TraceStore.get("finalAnswer.releaseStatus"));
                assertEquals(false, TraceStore.get("finalAnswer.memorySaveAllowed"));
            }
        } finally {
            clearWorkflowState();
        }
    }

    @ParameterizedTest
    @org.junit.jupiter.params.provider.CsvSource({"true,true", "true,false", "false,true", "false,false"})
    void explicitSearchVetoFencesPublicAdaptiveAndPlainExecution(boolean publicAdaptive, boolean veto) {
        var fixture = publicWebFixture();
        when(fixture.model().chat(anyList())).thenReturn(recordedReply("The fixture has no live temperature reading."));
        var web = mock(com.example.lms.service.rag.WebSearchRetriever.class);
        ReflectionTestUtils.setField(fixture.workflow(), "webSearchRetriever", web);
        var suppliedCalls = new java.util.concurrent.atomic.AtomicInteger();
        clearWorkflowState();
        try {
            TraceStore.putInternal("web.publicAdaptive", publicAdaptive);
            String query = "What is the current temperature in Seoul?";
            if (veto) query += " No need to look it up.";
            var request = ChatRequestDto.builder().message(query).model("release-gate-recording-fake")
                    .mode("BALANCED").polish(false)
                    .searchMode(publicAdaptive ? SearchMode.AUTO : SearchMode.FORCE_LIGHT)
                    .executionMode(com.example.lms.domain.enums.ExecutionMode.AUTO)
                    .useWebSearch(true).useRag(false)
                    .retrievalRequestIntent(new ChatRequestDto.RetrievalRequestIntent(true, false)).build();

            fixture.workflow().continueChat(request, (ChatWorkflow.WebEvidenceSupplier) ignored -> {
                suppliedCalls.incrementAndGet();
                return List.of();
            });
            long retrievedCalls = org.mockito.Mockito.mockingDetails(web).getInvocations().stream()
                    .filter(invocation -> invocation.getMethod().getName().equals("retrieve")).count();
            if (veto) {
                assertEquals(0, suppliedCalls.get() + retrievedCalls);
                assertEquals(Boolean.TRUE, TraceStore.get("retrieval.explicitNoAdditionalSearch"));
            } else {
                assertTrue(suppliedCalls.get() + retrievedCalls > 0, "positive control must reach web retrieval");
            }
            if (publicAdaptive) {
                assertEquals(veto ? "explicit_no_search_opt_out" : "current_or_verified_fact",
                        TraceStore.get("rag.dynamic.routeReason"));
            }
        } finally {
            clearWorkflowState();
        }
    }

    @ParameterizedTest
    @org.junit.jupiter.params.provider.ValueSource(strings = {"provider_error", "provider_empty"})
    void autoWebFailureKeepsUsefulConceptAndDistinguishesEmpty(String outcome) {
        var fixture = publicWebFixture();
        String body = "Ingress는 클러스터 외부의 HTTP 요청을 호스트와 경로 규칙에 따라 내부 서비스로 전달하는 역할을 합니다.";
        when(fixture.model().chat(anyList())).thenReturn(recordedReply(body));
        clearWorkflowState();
        try {
            TraceStore.put("web.publicAdaptive", true);
            var request = ChatRequestDto.builder().message("쿠버네티스 Ingress의 역할과 동작을 쉽게 설명해 줘.")
                    .model("release-gate-recording-fake").mode("BALANCED").searchMode(SearchMode.AUTO)
                    .useWebSearch(true).useRag(false).retrievalRequestIntent(new ChatRequestDto.RetrievalRequestIntent(null, null))
                    .executionMode(com.example.lms.domain.enums.ExecutionMode.AUTO).build();
            var result = fixture.workflow().continueChat(request, (ChatWorkflow.WebEvidenceSupplier) ignored -> {
                TraceStore.put("webSearch.resultState", "empty");
                TraceStore.put("webSearch.failureClass", outcome);
                return List.of();
            });
            assertEquals(outcome, TraceStore.get("webSearch.failureClass"));
            assertTrue(result.content().contains(body));
            assertTrue(result.content().contains("정보가 틀릴 수"));
            assertEquals("provider_error".equals(outcome), result.content().contains("웹 검색 미확인"));
            assertEquals("UNVERIFIED", TraceStore.get("finalAnswer.releaseStatus"));
            assertEquals(false, TraceStore.get("finalAnswer.memorySaveAllowed"));
        } finally {
            clearWorkflowState();
        }
    }

    @ParameterizedTest
    @org.junit.jupiter.params.provider.ValueSource(strings = {
            "missing_primary", "unconfirmed", "repeat", "bad_retry", "spaced", "with_heading", "empty_retry", "echo_retry"})
    void publicAutoRebuildsUnusableBoilingDraftWithoutSources(String variant) {
        var fixture = publicWebFixture();
        String question = "물은 왜 100도에서 끓나요?";
        String initial = ("missing_primary".equals(variant) || "with_heading".equals(variant))
                ? "현재 자료로는 질문의 구체적인 사실이나 관계를 확정할 수 없습니다. "
                        + "대상과 해당 사실이 함께 확인되는 1차 출처가 확보되지 않아, 이름이나 수치는 미확인으로 남습니다."
                : "찾은 자료로 답변의 핵심 주장을 확인하지 못했습니다. 확인할 사실을 한 가지로 좁혀 주세요.";
        String explanation = "순수한 물은 1기압에서 약 100°C에 증기압이 외부 압력과 같아져 끓습니다. 기압이 낮으면 끓는점도 낮아집니다.";
        if ("spaced".equals(variant)) initial = "1 차  근거가\n 없어 답변을 보류했습니다.";
        if ("with_heading".equals(variant)) initial = "[검증 미완료 · 확인 범위 안내]\n" + initial;
        String replacement = switch (variant) {
            case "empty_retry" -> " ";
            case "echo_retry" -> question;
            case "repeat" -> initial;
            case "bad_retry" -> explanation + " [W1](https://unsupported.invalid/source)";
            default -> explanation;
        };
        when(fixture.model().chat(anyList())).thenReturn(recordedReply(initial), recordedReply(replacement));
        clearWorkflowState();
        try {
            TraceStore.put("web.publicAdaptive", true);
            var request = ChatRequestDto.builder().message(question).model("release-gate-recording-fake")
                    .mode("BALANCED").polish(false).searchMode(SearchMode.AUTO)
                    .executionMode(com.example.lms.domain.enums.ExecutionMode.AUTO)
                    .useWebSearch(false).useRag(false)
                    .retrievalRequestIntent(new ChatRequestDto.RetrievalRequestIntent(null, null)).build();

            var result = fixture.workflow().continueChat(request, ignored -> {
                throw new AssertionError("unexpected external lookup for a standalone physical explanation");
            });

            assertEquals("DIRECT_ANSWER", TraceStore.get("rag.dynamic.route"));
            if ("repeat".equals(variant) || variant.endsWith("_retry")) {
                assertEquals("HOLD", TraceStore.get("finalAnswer.releaseStatus"));
                assertFalse(result.content().contains("unsupported.invalid"));
                assertFalse(result.content().contains("사전학습"));
                assertTrue(result.evidenceMetadata().isEmpty());
            } else {
                assertTrue(result.content().contains(explanation), result::content);
                assertFalse(result.content().contains(initial));
                assertUnverifiedReferenceWithoutSources(result);
            }
            verify(fixture.model(), times(2)).chat(anyList());
            verifyNoInteractions(fixture.learningWriteInterceptor(), fixture.memoryWriteInterceptor());
        } finally {
            clearWorkflowState();
        }
    }

    @ParameterizedTest
    @org.junit.jupiter.params.provider.ValueSource(strings = {"provider_empty", "provider_error", "explicit_verification"})
    void publicAutoRecoversStableConceptOnlyWhenSourcesAreOptional(String variant) {
        var fixture = publicWebFixture();
        boolean explicitlyVerified = "explicit_verification".equals(variant);
        String initial = "검증할 근거가 없어 설명을 제공할 수 없습니다. [W1] https://unsupported.invalid/source";
        String explanation = "Ingress는 클러스터 외부의 HTTP 요청을 호스트와 경로 규칙에 따라 내부 서비스로 전달합니다.";
        when(fixture.model().chat(anyList())).thenReturn(recordedReply(initial), recordedReply(explanation));
        clearWorkflowState();
        try {
            TraceStore.put("web.publicAdaptive", true);
            var request = ChatRequestDto.builder()
                    .message("쿠버네티스 Ingress의 역할과 동작을 쉽게 설명해 줘.")
                    .model("release-gate-recording-fake").mode("BALANCED").polish(false).searchMode(SearchMode.AUTO)
                    .executionMode(com.example.lms.domain.enums.ExecutionMode.AUTO)
                    .useWebSearch(true).useRag(false).useVerification(explicitlyVerified ? Boolean.TRUE : null)
                    .retrievalRequestIntent(new ChatRequestDto.RetrievalRequestIntent(null, null)).build();
            var result = fixture.workflow().continueChat(request, (ChatWorkflow.WebEvidenceSupplier) ignored -> {
                TraceStore.put("webSearch.resultState", "empty");
                TraceStore.put("webSearch.failureClass", "provider_error".equals(variant) ? variant : "provider_empty");
                return List.of();
            });

            assertEquals("provider_error".equals(variant) ? variant : "provider_empty",
                    TraceStore.get("webSearch.failureClass"));
            if (explicitlyVerified) {
                assertFalse(result.content().contains(explanation), result::content);
                assertEquals("HOLD", TraceStore.get("finalAnswer.releaseStatus"));
                assertTrue(result.evidenceMetadata().isEmpty());
                assertFalse(result.content().contains("unsupported.invalid"));
            } else {
                assertTrue(result.content().contains(explanation), result::content);
                assertFalse(result.content().contains("설명을 제공할 수 없습니다."));
                assertEquals("provider_error".equals(variant), result.content().contains("웹 검색 미확인"));
                assertUnverifiedReferenceWithoutSources(result);
                verify(fixture.model(), times(2)).chat(anyList());
            }
            verifyNoInteractions(fixture.learningWriteInterceptor(), fixture.memoryWriteInterceptor());
        } finally {
            clearWorkflowState();
        }
    }

    @ParameterizedTest
    @org.junit.jupiter.params.provider.ValueSource(strings = {
            "bound", "extra", "wrong_link", "wrong_marker", "wrong_subject", "stale",
            "current", "official", "price", "dated", "unchecked_link", "unrelated"})
    void gapExcerptRequiresOneExactTimelessAttribution(String variant) {
        String question = switch (variant) {
            case "current" -> "What does the latest Mosaic release contain?";
            case "official" -> "What does the official Mosaic release contain?";
            case "price" -> "What does the Mosaic release cost?";
            case "unrelated" -> "What does the Zenith release provide?";
            default -> "What does the Mosaic release contain?";
        };
        String passage = switch (variant) {
            case "wrong_subject" -> "The Foobar release contains a font editor.";
            case "stale" -> "The archived Mosaic release contains a font editor.";
            case "dated" -> "The Mosaic release contains the 2025 calendar.";
            case "unchecked_link" -> "The Mosaic release contains [W2](https://other.invalid/).";
            default -> "The Mosaic release contains a font editor.";
        };
        String url = "https://example.test/mosaic";
        var doc = dev.langchain4j.rag.content.Content.from(dev.langchain4j.data.segment.TextSegment.from(passage,
                dev.langchain4j.data.document.Metadata.from(Map.of("url", url, "kind", "WEB"))));
        var sources = List.of(new RagEvidenceMetadata("W1", "WEB", "Mosaic release", url,
                null, null, null, 1, 0.9, "test"));
        String body = passage + switch (variant) {
            case "extra" -> " All features are free. [W1](" + url + ")";
            case "wrong_link" -> " [W1](https://other.invalid/)";
            case "wrong_marker" -> " [W2](" + url + ")";
            default -> " [W1](" + url + ")";
        };
        assertEquals("bound".equals(variant),
                ChatWorkflow.isExactRecoveredDescription(question, body, List.of(doc), sources));
    }

    private static void assertUnverifiedReferenceWithoutSources(ChatResult result) {
        assertEquals("UNVERIFIED", TraceStore.get("finalAnswer.releaseStatus"));
        assertEquals("not_run", TraceStore.get("finalAnswer.verificationStatus"));
        assertEquals(false, TraceStore.get("finalAnswer.memorySaveAllowed"));
        assertTrue(result.evidenceMetadata().isEmpty());
        assertEquals(1, result.content().split("정보가 틀릴 수", -1).length - 1, result::content);
        assertFalse(result.content().matches("(?is).*(https?://|unsupported\\.invalid|\\[[WVD]\\d+]).*"), result::content);
    }

    private static MemoryHoldFixture publicWebFixture() {
        MemoryHoldFixture fixture = memoryHoldFixture();
        ReflectionTestUtils.setField(fixture.workflow(), "hybridTopK", 2);
        for (String field : List.of("keepNBrief", "keepNStd", "keepNDeep", "keepNUltra"))
            ReflectionTestUtils.setField(fixture.workflow(), field, 2);
        var plate = mock(com.example.lms.artplate.ArtPlateSpec.class);
        when(plate.webTopK()).thenReturn(2);
        when(plate.webBudgetMs()).thenReturn(2_000);
        var plateGate = mock(com.example.lms.artplate.NineArtPlateGate.class);
        when(plateGate.decide(any())).thenReturn(plate);
        ReflectionTestUtils.setField(fixture.workflow(), "nineArtPlateGate", plateGate);
        ReflectionTestUtils.setField(fixture.workflow(), "rescueCount", new java.util.concurrent.atomic.AtomicLong());
        ReflectionTestUtils.setField(fixture.workflow(), "disambiguationService",
                mock(com.example.lms.service.disambiguation.QueryDisambiguationService.class));
        var pre = (QueryContextPreprocessor) ReflectionTestUtils.getField(fixture.workflow(), "qcPreprocessor");
        when(pre.inferIntent(anyString())).thenReturn("GENERAL");
        ReflectionTestUtils.setField(fixture.workflow(), "emptyTopDocsCount", new java.util.concurrent.atomic.AtomicLong());
        ReflectionTestUtils.setField(fixture.workflow(), "hybridRetriever", mock(com.example.lms.service.rag.HybridRetriever.class));
        return fixture;
    }

    @Test
    void unverifiedAutoConceptWithEmptyRetrievalDisclosesGeneralKnowledgeOnce() {
        assertUnverifiedConceptAfterEmptyRetrieval(
                "데이터를 넣는 속도가 꺼내는 속도보다 빠를 때 중간 대기 공간이 어떤 역할을 하는지 설명해 줘.",
                "버퍼는 처리하지 못한 데이터를 잠시 보관하면서 입력과 출력의 속도 차이를 흡수합니다.");
    }

    @Test
    void photosynthesisWithEmptyRetrievalDisclosesGeneralKnowledgeOnce() {
        assertUnverifiedConceptAfterEmptyRetrieval("광합성이란 무엇인가요?",
                "광합성은 식물이 빛 에너지를 이용해 이산화 탄소와 물로 유기물을 합성하고 산소를 방출하는 과정입니다.");
    }

    private void assertUnverifiedConceptAfterEmptyRetrieval(String question, String answer) {
        MemoryHoldFixture fixture = memoryHoldFixture();
        ReflectionTestUtils.setField(fixture.workflow(), "disambiguationService",
                mock(com.example.lms.service.disambiguation.QueryDisambiguationService.class));
        var preprocessor = (QueryContextPreprocessor) ReflectionTestUtils.getField(fixture.workflow(), "qcPreprocessor");
        when(preprocessor.inferIntent(anyString())).thenReturn("GENERAL");
        var rag = mock(dev.langchain4j.rag.content.retriever.ContentRetriever.class);
        var service = mock(com.example.lms.service.rag.LangChainRAGService.class);
        when(service.asContentRetriever(nullable(String.class))).thenReturn(rag);
        when(rag.retrieve(any())).thenReturn(List.of());
        ReflectionTestUtils.setField(fixture.workflow(), "ragSvc", service);
        when(fixture.model().chat(anyList())).thenReturn(ChatResponse.builder()
                .aiMessage(AiMessage.from(answer)).build());
        when(fixture.attribution().appendFinalEvidenceAppendix(anyString(), anyList()))
                .thenAnswer(invocation -> invocation.getArgument(0));
        clearWorkflowState();
        try {
            ChatRequestDto request = ChatRequestDto.builder()
                    .message(question)
                    .model("release-gate-recording-fake").maxTokens(256)
                    .memoryMode("FULL").searchMode(SearchMode.AUTO)
                    .useWebSearch(false).useRag(true).useVerification(false)
                    .retrievalRequestIntent(new ChatRequestDto.RetrievalRequestIntent(false, true))
                    .build();
            ChatResult result = fixture.workflow().continueChat(request, ignored -> List.of());
            verify(rag).retrieve(any());
            assertEquals("not_run", TraceStore.get("finalAnswer.verificationStatus"));
            assertEquals("UNVERIFIED", TraceStore.get("finalAnswer.releaseStatus"));
            assertEquals("evidence_unverified_release", TraceStore.get("finalAnswer.releaseReason"));
            assertEquals(false, TraceStore.get("finalAnswer.memorySaveAllowed"));
            assertTrue(result.content().contains(answer));
            assertEquals(1, result.content().split("외부 검색 근거가 충분하지 않아", -1).length - 1);
            assertEquals(1, result.content().split("정보가 틀릴 수", -1).length - 1);
            verifyNoInteractions(fixture.learningWriteInterceptor(), fixture.memoryWriteInterceptor());
        } finally {
            clearWorkflowState();
        }
    }

    @Test
    void evidenceZeroWithoutDirectivePublishesDraftButSkipsDurableMemory() {
        MemoryHoldFixture fixture = memoryHoldFixture();
        AttachmentOwnerIdentity owner = AttachmentOwnerIdentity.forAnonymous("release-gate-owner");
        clearWorkflowState();
        try {
            ChatRequestDto request = ChatRequestDto.builder()
                    .message("Explain the Heisenberg uncertainty principle in one sentence.")
                    .model("release-gate-recording-fake")
                    .maxTokens(256)
                    .mode("FACT")
                    .memoryMode("FULL")
                    .searchMode(SearchMode.AUTO)
                    .useWebSearch(false)
                    .useRag(false)
                    .retrievalRequestIntent(new ChatRequestDto.RetrievalRequestIntent(null, true))
                    .useVerification(true)
                    .attachmentIds(List.of("release-gate-local"))
                    .build();
            request.bindAttachmentOwnerIdentity(owner);

            ChatResult result = fixture.workflow().continueChat(request, ignored -> List.of());

            assertTrue(result.content().contains("verified draft"));
            assertFalse(result.content().contains("evidence_needed"));
            assertEquals("metadata_incomplete", TraceStore.get("finalAnswer.evidenceReleaseState"));
            assertEquals("UNVERIFIED", TraceStore.get("finalAnswer.releaseStatus"));
            assertEquals("evidence_unverified_release", TraceStore.get("finalAnswer.releaseReason"));
            assertEquals(true, TraceStore.get("finalAnswer.releaseAllowed"));
            assertEquals(false, TraceStore.get("finalAnswer.evidenceReleaseApplied"));
            assertEquals(false, TraceStore.get("finalAnswer.memorySaveAllowed"));
            assertEquals("memory_policy_denied", TraceStore.get("finalAnswer.memoryDenyReason"));

            verify(fixture.verifier()).verifyDetailed(
                    anyString(), nullable(String.class), nullable(String.class),
                    anyString(), anyString(), anyBoolean());
            verifyNoInteractions(
                    fixture.learningWriteInterceptor(),
                    fixture.memoryWriteInterceptor());
        } finally {
            clearWorkflowState();
        }
    }

    @Test
    @SuppressWarnings("unchecked")
    void mismatchedWorkflowOwnerProducesNoPromptLocalDocuments() {
        MemoryHoldFixture fixture = memoryHoldFixture();
        AttachmentOwnerIdentity foreign = AttachmentOwnerIdentity.forAnonymous("foreign-release-owner");
        clearWorkflowState();
        try {
            ChatRequestDto request = ChatRequestDto.builder()
                    .message("Use the attached local evidence, with verification.")
                    .model("release-gate-recording-fake")
                    .maxTokens(256)
                    .mode("FACT")
                    .memoryMode("EPHEMERAL")
                    .searchMode(SearchMode.OFF)
                    .useWebSearch(false)
                    .useRag(false)
                    .retrievalRequestIntent(new ChatRequestDto.RetrievalRequestIntent(false, false))
                    .useVerification(true)
                    .attachmentIds(List.of("release-gate-local"))
                    .build();
            request.bindAttachmentOwnerIdentity(foreign);

            fixture.workflow().continueChat(request, ignored -> List.of());

            verify(fixture.attachmentService()).asDocumentsForSession(
                    List.of("release-gate-local"), null, foreign, request.getMessage());
            verify(fixture.attachmentService(), never()).asDocumentsForSession(
                    anyList(), nullable(String.class));
            org.mockito.ArgumentCaptor<List<Document>> localDocs = org.mockito.ArgumentCaptor.forClass(List.class);
            verify(fixture.attribution()).promoteForPromptDetailed(
                    anyString(), nullable(List.class), nullable(List.class),
                    localDocs.capture(), any(), anyBoolean(), eq(true));
            assertTrue(localDocs.getValue().isEmpty());
        } finally {
            clearWorkflowState();
        }
    }

    @SuppressWarnings("unchecked")
    @Test
    void capturedFinalMessagesKeepBuilderAndUserRolesWithoutRewriting() {
        assertCapturedPromptBoundary(null, List.of(), List.of(), false);
    }

    @Test
    void capturedFinalMessagesRejectPublicLiteralSystemPrompt() {
        assertCapturedPromptBoundary("PUBLIC LITERAL MUST STAY UNTRUSTED", List.of(), List.of(), true);
    }

    @Test
    void capturedFinalMessagesAdmitOnlyResolvedAssetAndTraitBeforeContext() {
        assertCapturedPromptBoundary("recording-approved", List.of("recording-trait"),
                List.of("APPROVED ASSET MARKER", "APPROVED TRAIT MARKER"), false);
    }

    @Test
    void capturedFinalMessagesRejectMissingAssetWithoutUsingItsIdAsSystemText() {
        assertCapturedPromptBoundary("recording-missing", List.of(), List.of(), true);
    }

    private static void assertCapturedPromptBoundary(
            String requestedSystemPrompt, List<String> traits, List<String> expectedExtras, boolean rejected) {
        clearWorkflowState();
        try {
            TraceStore.putInternal("web.publicAdaptive", true);
            MemoryHoldFixture fixture = memoryHoldFixture();
            String instruction = "INSTRUCTION MARKER: preserve attribution and explicit negation.";
            String context = "CONTEXT MARKER\nSpeaker A proposed a claim. Speaker B corrected it: not confirmed.";
            String query = "Explain the fictional catalog; the earlier claim was not confirmed.";
            com.example.lms.prompt.PromptBuilder builder = mock(com.example.lms.prompt.PromptBuilder.class);
            when(builder.build(any(com.example.lms.prompt.PromptContext.class))).thenReturn(context);
            when(builder.buildInstructions(any(com.example.lms.prompt.PromptContext.class))).thenReturn(instruction);
            when(builder.buildUserPreferences(any(com.example.lms.prompt.PromptContext.class))).thenReturn("");
            ReflectionTestUtils.setField(fixture.workflow(), "promptBuilder", builder);

            var captured = new java.util.concurrent.CopyOnWriteArrayList<
                    List<dev.langchain4j.data.message.ChatMessage>>();
            ChatModel model = mock(ChatModel.class);
            when(model.chat(anyList())).thenAnswer(invocation -> {
                List<dev.langchain4j.data.message.ChatMessage> messages = invocation.getArgument(0);
                captured.add(List.copyOf(messages));
                return ChatResponse.builder().aiMessage(AiMessage.from("unsupported draft")).build();
            });
            ModelRouter router = (ModelRouter) ReflectionTestUtils.getField(fixture.workflow(), "modelRouter");
            when(router.route(anyString(), nullable(String.class), anyString(), anyInt(), anyString()))
                    .thenReturn(model);
            when(router.routeMain(anyString(), nullable(String.class), nullable(String.class), anyInt(),
                    nullable(String.class), anyString(), anyBoolean()))
                    .thenReturn(model);
            when(router.resolveModelName(model)).thenReturn("release-gate-recording-fake");

            org.springframework.core.io.ResourceLoader loader = mock(org.springframework.core.io.ResourceLoader.class);
            when(loader.getResource(anyString())).thenAnswer(invocation -> {
                String path = invocation.getArgument(0);
                String text = switch (path) {
                    case "classpath:prompts/system/recording-approved.md" -> "APPROVED ASSET MARKER";
                    case "classpath:prompts/traits/recording-trait.md" -> "APPROVED TRAIT MARKER";
                    default -> "";
                };
                return new org.springframework.core.io.ByteArrayResource(text.getBytes(StandardCharsets.UTF_8));
            });
            ReflectionTestUtils.setField(fixture.workflow(), "promptAssetService",
                    new com.example.lms.service.prompt.PromptAssetService(loader));

            ChatRequestDto request = ChatRequestDto.builder()
                    .message(query).model("release-gate-recording-fake").maxTokens(256)
                    .mode("FACT").memoryMode("FULL").searchMode(SearchMode.AUTO)
                    .useWebSearch(false).useRag(false).useVerification(true)
                    .retrievalRequestIntent(new ChatRequestDto.RetrievalRequestIntent(null, null))
                    .systemPrompt(requestedSystemPrompt).traits(traits)
                    .attachmentIds(List.of("release-gate-local")).build();
            request.bindAttachmentOwnerIdentity(AttachmentOwnerIdentity.forAnonymous("release-gate-owner"));
            fixture.workflow().continueChat(request, ignored -> List.of());

            assertEquals(1, captured.size(), "capture must reach the actual normal final model call once");
            List<dev.langchain4j.data.message.ChatMessage> messages = captured.get(0);
            var expectedSystem = new java.util.ArrayList<String>();
            expectedSystem.add(instruction);
            expectedSystem.addAll(expectedExtras);
            assertEquals(expectedSystem.size() + 2, messages.size());
            for (int i = 0; i < expectedSystem.size(); i++) {
                assertTrue(messages.get(i) instanceof dev.langchain4j.data.message.SystemMessage);
                assertEquals(expectedSystem.get(i),
                        ((dev.langchain4j.data.message.SystemMessage) messages.get(i)).text());
            }
            assertEquals(context, assertInstanceOf(UserMessage.class,
                    messages.get(expectedSystem.size())).singleText());
            assertTrue(messages.get(messages.size() - 1) instanceof dev.langchain4j.data.message.UserMessage);
            assertEquals(query, ((dev.langchain4j.data.message.UserMessage) messages.get(messages.size() - 1)).singleText());
            var contextCaptor = org.mockito.ArgumentCaptor.forClass(com.example.lms.prompt.PromptContext.class);
            verify(builder).build(contextCaptor.capture());
            verify(builder).buildInstructions(org.mockito.ArgumentMatchers.same(contextCaptor.getValue()));
            assertEquals(rejected, Boolean.TRUE.equals(TraceStore.get("prompt.systemPrompt.rejected")));
            if (rejected) {
                assertFalse(String.valueOf(TraceStore.getAll()).contains(requestedSystemPrompt));
            }
            verifyNoInteractions(fixture.learningWriteInterceptor(), fixture.memoryWriteInterceptor());
        } finally {
            clearWorkflowState();
        }
    }

    @Test
    void enforcedImageRequestHasOnePrimaryCallWithoutOptionalOrDurableWork() {
        assertImageWorkflowCounts("enforce", false);
    }

    @ParameterizedTest
    @ValueSource(strings = {"enforce", "shadow"})
    void explicitStopSuppressesEnabledOptionalWorkAndMemoryOnlyWhenEnforced(String mode) {
        assertImageWorkflowCounts(mode, true);
    }

    @SuppressWarnings("unchecked")
    private static void assertImageWorkflowCounts(String mode, boolean enabledOptionalWork) {
        MemoryHoldFixture fixture = memoryHoldFixture();
        boolean enforced = "enforce".equals(mode);
        MockEnvironment env = new MockEnvironment()
                .withProperty("llm.vision.model", "vision-recording-fake");
        ReflectionTestUtils.setField(fixture.workflow(), "env", env);
        ReflectionTestUtils.setField(fixture.workflow(), "planModelResolver", new PlanModelResolver(env));
        ReflectionTestUtils.setField(fixture.workflow(), "conversationHarmonyMode", mode);
        ReflectionTestUtils.setField(fixture.workflow(), "promptContextRefinerEnabled", enabledOptionalWork);
        EnsembleFinalAnswerService refiner = mock(EnsembleFinalAnswerService.class);
        ReflectionTestUtils.setField(fixture.workflow(), "ensembleFinalAnswerService", refiner);
        var lengthVerifier = (com.example.lms.service.answer.LengthVerifierService)
                ReflectionTestUtils.getField(fixture.workflow(), "lengthVerifier");
        var expander = (com.example.lms.service.answer.AnswerExpanderService)
                ReflectionTestUtils.getField(fixture.workflow(), "answerExpander");
        when(lengthVerifier.isShort(anyString(), anyInt())).thenReturn(true);
        when(expander.expandWithLc(anyString(), any(), any())).thenReturn("synthetic expanded answer");
        UnderstandAndMemorizeInterceptor understanding = mock(UnderstandAndMemorizeInterceptor.class);
        MemoryReinforcementService reinforcement = mock(MemoryReinforcementService.class);
        ReflectionTestUtils.setField(fixture.workflow(), "understandAndMemorizeInterceptor", understanding);
        ReflectionTestUtils.setField(fixture.workflow(), "memorySvc", reinforcement);
        ReflectionTestUtils.setField(fixture.workflow(), "enableAssistantReinforcement", true);
        if (enabledOptionalWork) {
            String verifiedFixtureAnswer = "Synthetic verified fixture response with sufficient detail for the memory policy control.";
            assertFalse(EvidenceAwareGuard.looksWeak(verifiedFixtureAnswer));
            when(fixture.verifier().verifyDetailed(
                    anyString(), nullable(String.class), nullable(String.class),
                    anyString(), anyString(), anyBoolean()))
                    .thenReturn(new FactVerifierService.DetailedVerificationResult(
                            verifiedFixtureAnswer, "pass", true, true));
            var localPromotion = promoted(
                    List.of(evidence("L1", "LOCAL_DOC", "release-gate-local", "docs/fixture.txt")),
                    0, 0, 0, 0, 1, 1);
            when(fixture.attribution().promoteForPromptDetailed(
                    anyString(), nullable(List.class), nullable(List.class), anyList(), any(), anyBoolean()))
                    .thenReturn(localPromotion);
            when(fixture.attribution().appendFinalEvidenceAppendix(anyString(), anyList()))
                    .thenAnswer(invocation -> invocation.getArgument(0));
        }
        clearWorkflowState();
        String question = "이제 그만하고 분석을 멈춰 줘";
        try (var staged = finalizedIntentFixture(fixture, 9102L, question);
             var boundRun = com.example.lms.service.chat.ChatRunExecutionContext.bind(staged.run())) {
            ChatRequestDto request = ChatRequestDto.builder()
                    .sessionId(staged.scope().sessionId())
                    .message(question)
                    .model("release-gate-recording-fake")
                    .imageBase64("AA==")
                    .imageMediaType("image/png")
                    .maxTokens(256)
                    .mode("FACT")
                    .memoryMode(enabledOptionalWork ? "FULL" : "EPHEMERAL")
                    .searchMode(SearchMode.OFF)
                    .useWebSearch(false)
                    .useRag(false)
                    .retrievalRequestIntent(new ChatRequestDto.RetrievalRequestIntent(false, false))
                    .useVerification(enabledOptionalWork)
                    .attachmentIds(enabledOptionalWork ? List.of("release-gate-local") : List.of())
                    .build();
            request.bindAttachmentOwnerIdentity(AttachmentOwnerIdentity.forAnonymous("release-gate-owner"));
            request.bindGeneralGraphScope(staged.scope());

            ChatResult result = fixture.workflow().continueChat(request, ignored -> List.of());

            ArgumentCaptor<String> routeCaptor = ArgumentCaptor.forClass(String.class);
            verify(fixture.modelRouter()).routeMain(
                    anyString(), nullable(String.class), anyString(), anyInt(), routeCaptor.capture(),
                    anyString(), anyBoolean());
            assertEquals(enforced ? "vision-recording-fake" : "release-gate-recording-fake",
                    routeCaptor.getValue());
            ArgumentCaptor<List<ChatMessage>> messagesCaptor = ArgumentCaptor.forClass(List.class);
            verify(fixture.model()).chat(messagesCaptor.capture());
            List<UserMessage> userMessages = messagesCaptor.getValue().stream()
                    .filter(UserMessage.class::isInstance).map(UserMessage.class::cast).toList();
            assertEquals(1, userMessages.size());
            assertEquals(enforced ? 2 : 1, userMessages.get(0).contents().size());
            assertTrue(userMessages.get(0).contents().get(0) instanceof TextContent);
            if (enforced) {
                ImageContent image = (ImageContent) userMessages.get(0).contents().get(1);
                assertEquals("AA==", image.image().base64Data());
                assertEquals("image/png", image.image().mimeType());
                verifyNoInteractions(refiner, lengthVerifier, expander,
                        fixture.learningWriteInterceptor(), fixture.memoryWriteInterceptor(),
                        understanding, reinforcement);
                assertEquals(false, TraceStore.get("finalAnswer.memorySaveAllowed"));
                assertEquals(enabledOptionalWork ? "memory_policy_denied" : "write_disabled",
                        TraceStore.get("finalAnswer.memoryDenyReason"));
                assertTrue(staged.run().understandingIntent().isEmpty());
            } else {
                verify(refiner).sampleCandidatesForRefinement(any(), nullable(Long.class), any());
                verify(expander).expandWithLc(anyString(), any(), any());
                assertEquals("none", TraceStore.get("finalAnswer.memoryDenyReason"));
                assertEquals(true, TraceStore.get("finalAnswer.memorySaveAllowed"));
                var intent = staged.run().understandingIntent().orElseThrow();
                assertSame(staged.scope(), intent.scope());
                assertEquals(77L, intent.userId());
                assertEquals(staged.run().clientToken(), intent.originalRunId());
                assertEquals(question, intent.question());
                assertEquals(result.content(), intent.answer());
                assertEquals(com.example.lms.domain.enums.MemoryMode.FULL, intent.memoryMode());
                assertNotNull(intent.finalized());
                assertEquals(List.of("memory.writeInterceptor", "memory.reinforce"),
                        intent.finalized().writes().stream().map(
                                com.example.lms.service.understanding.DeferredUnderstandingTask.FinalizedWrite::writerId).toList());
                assertSame(staged.learning(), intent.finalized().learning());
                assertFalse(intent.finalized().requestUnderstanding());
                assertFalse(intent.understandingDeferred());
                verify(fixture.learningWriteInterceptor()).finalizedApproval(0.5);
                org.mockito.Mockito.verifyNoMoreInteractions(fixture.learningWriteInterceptor());
                verifyNoInteractions(fixture.memoryWriteInterceptor(), understanding, reinforcement, staged.history());
            }
            verify(fixture.verifier(), times(enabledOptionalWork ? 1 : 0)).verifyDetailed(
                    anyString(), nullable(String.class), nullable(String.class),
                    anyString(), anyString(), anyBoolean());
            if (enforced) {
                assertEquals("not_observed", TraceStore.get("conversation.frame.wireAttemptCoverage"));
            }
        } finally {
            clearWorkflowState();
        }
    }

    @ParameterizedTest
    @ValueSource(booleans = {false, true})
    void twoFailedEvidenceRescuesPreserveFinalReleaseAndNoMemoryBoundary(boolean metadataPromoted) {
        MemoryHoldFixture fixture = memoryHoldFixture();
        ReflectionTestUtils.setField(fixture.workflow(), "disambiguationService",
                mock(com.example.lms.service.disambiguation.QueryDisambiguationService.class));
        var preprocessor = (QueryContextPreprocessor) ReflectionTestUtils.getField(fixture.workflow(), "qcPreprocessor");
        when(preprocessor.inferIntent(anyString())).thenReturn("GENERAL");
        var rag = mock(com.example.lms.service.rag.LangChainRAGService.class);
        var retriever = mock(dev.langchain4j.rag.content.retriever.ContentRetriever.class);
        when(rag.asContentRetriever(nullable(String.class))).thenReturn(retriever);
        when(retriever.retrieve(any())).thenReturn(List.of(
                dev.langchain4j.rag.content.Content.from("Synthetic retrieved evidence for rescue characterization.")));
        var composer = mock(com.example.lms.service.rag.EvidenceAnswerComposer.class);
        var guard = (EvidenceAwareGuard) ReflectionTestUtils.getField(fixture.workflow(), "evidenceAwareGuard");
        when(composer.compose(anyString(), anyList(), anyBoolean()))
                .thenThrow(new IllegalStateException("synthetic-private-composer-detail"));
        when(guard.degradeToEvidenceList(anyList()))
                .thenThrow(new IllegalStateException("synthetic-private-degrade-detail"));
        when(fixture.model().chat(anyList())).thenReturn(ChatResponse.builder()
                .aiMessage(AiMessage.from("정보 없음")).build());
        ReflectionTestUtils.setField(fixture.workflow(), "ragSvc", rag);
        ReflectionTestUtils.setField(fixture.workflow(), "evidenceAnswerComposer", composer);
        ReflectionTestUtils.setField(fixture.workflow(), "rescueCount", new java.util.concurrent.atomic.AtomicLong());
        if (metadataPromoted) {
            var promotion = promoted(List.of(evidence("V1", "VECTOR", null, "docs/vector.md")),
                    0, 0, 1, 1, 0, 0);
            when(fixture.attribution().promoteForPromptDetailed(
                    anyString(), nullable(List.class), nullable(List.class), anyList(), any(), anyBoolean()))
                    .thenReturn(promotion);
        }
        when(fixture.attribution().appendFinalEvidenceAppendix(anyString(), anyList()))
                .thenAnswer(invocation -> invocation.getArgument(0));
        clearWorkflowState();
        try {
            ChatRequestDto request = ChatRequestDto.builder()
                    .message("Summarize the supplied synthetic record.")
                    .model("release-gate-recording-fake")
                    .maxTokens(256).mode("FACT").memoryMode("EPHEMERAL")
                    .searchMode(SearchMode.AUTO).useWebSearch(false).useRag(true)
                    .retrievalRequestIntent(new ChatRequestDto.RetrievalRequestIntent(false, true))
                    .useVerification(false).build();
            ChatResult result = fixture.workflow().continueChat(request, ignored -> List.of());
            verify(retriever).retrieve(any());
            verify(composer).compose(anyString(), anyList(), anyBoolean());
            verify(guard).degradeToEvidenceList(anyList());
            assertEquals("definitive_failure_with_evidence", TraceStore.get("nightmare.finalRescue.reason"));
            assertEquals(1, TraceStore.get("nightmare.finalRescue.evidenceCount"));
            assertTrue(result.content() != null && !result.content().isBlank());
            assertFalse(result.content().contains("synthetic-private-composer-detail"));
            assertFalse(result.content().contains("synthetic-private-degrade-detail"));
            assertEquals(false, TraceStore.get("finalAnswer.memorySaveAllowed"));
            verifyNoInteractions(fixture.learningWriteInterceptor(), fixture.memoryWriteInterceptor());
            boolean corruptedDisplay = result.content().codePoints().anyMatch(cp ->
                    Character.UnicodeScript.of(cp) == Character.UnicodeScript.HAN || cp == 0xfffd);
            System.out.printf("F18_CHAR metadataPromoted=%s contentLength=%d corruptedDisplay=%s releaseStatus=%s releaseReason=%s postprocessReason=%s contentHash=%s%n",
                    metadataPromoted, result.content().length(), corruptedDisplay,
                    TraceStore.get("finalAnswer.releaseStatus"), TraceStore.get("finalAnswer.releaseReason"),
                    TraceStore.get("finalAnswer.postprocess.reason"), TraceStore.get("finalAnswer.postprocess.contentHash"));
        } finally {
            clearWorkflowState();
        }
    }

    @Test
    void responsesTerminalSurvivesFullWorkflowWithoutFallbackOrHealthPromotion() {
        MemoryHoldFixture fixture = memoryHoldFixture();
        clearWorkflowState();
        try {
            var tracker = mock(com.example.lms.llm.ModelRuntimeHealthTracker.class);
            ReflectionTestUtils.setField(fixture.workflow(), "modelRuntimeHealthTracker", tracker);
            var metadata = dev.langchain4j.model.chat.response.ChatResponseMetadata.builder()
                    .tokenUsage(new dev.langchain4j.model.output.TokenUsage(3, 2, 5))
                    .finishReason(dev.langchain4j.model.output.FinishReason.LENGTH).build();
            var terminal = new com.example.lms.llm.gateway.LlmResponseTerminalException(
                    "output_limit_reached", com.example.lms.llm.gateway.LlmFailureClass.NONE,
                    "partial", metadata, "incomplete", "max_output_tokens", null);
            when(fixture.model().chat(anyList())).thenThrow(terminal);
            var request = ChatRequestDto.builder().message("Explain how rain forms.")
                    .model("release-gate-recording-fake").maxTokens(256).mode("FACT")
                    .memoryMode("EPHEMERAL").searchMode(SearchMode.OFF)
                    .useWebSearch(false).useRag(false).useVerification(false)
                    .retrievalRequestIntent(new ChatRequestDto.RetrievalRequestIntent(false, false)).build();
            org.junit.jupiter.api.Assertions.assertSame(terminal,
                    org.junit.jupiter.api.Assertions.assertThrows(
                            com.example.lms.llm.gateway.LlmResponseTerminalException.class,
                            () -> fixture.workflow().continueChat(request, ignored -> List.of())));
            verify(fixture.model(), org.mockito.Mockito.times(1)).chat(anyList());
            verify(tracker, never()).recordCurrentRequestRouteFailure(anyString(), anyString());
            verify(tracker, never()).recordAttemptSuccess(anyString(), any(), any());
        } finally { clearWorkflowState(); }
    }

    @Test
    void understandingPreparationDoesNotHoldRunGateOrCommitAfterCancellation() throws Exception {
        MemoryHoldFixture fixture = memoryHoldFixture();
        var entered = new java.util.concurrent.CountDownLatch(1);
        var release = new java.util.concurrent.CountDownLatch(1);
        var executor = java.util.concurrent.Executors.newFixedThreadPool(2);
        String question = "Explain the synthetic fixture.";
        var staged = finalizedIntentFixture(fixture, 9101L, question);
        var run = staged.run();
        var summaryService = mock(com.example.lms.service.understanding.AnswerUnderstandingService.class,
                invocation -> {
                    if (!invocation.getMethod().getName().equals("understand")) return null;
                    entered.countDown();
                    assertTrue(release.await(5, java.util.concurrent.TimeUnit.SECONDS));
                    return new com.example.lms.dto.answer.AnswerUnderstanding(
                            "synthetic summary", List.of(), List.of(), List.of(), List.of(),
                            List.of(), List.of(), List.of(), List.of(), 0.9);
                });
        var memory = mock(MemoryReinforcementService.class);
        var emitter = mock(com.example.lms.service.chat.ChatStreamEmitter.class);
        var history = staged.history();
        ReflectionTestUtils.setField(fixture.workflow(), "chatHistoryService", mock(ChatHistoryService.class));
        var interceptor = new UnderstandAndMemorizeInterceptor(summaryService, memory, emitter, history);
        ReflectionTestUtils.setField(interceptor, "globalEnabled", true);
        ReflectionTestUtils.setField(fixture.workflow(), "understandAndMemorizeInterceptor", interceptor);
        ReflectionTestUtils.setField(staged.commits(), "legacy", interceptor);
        String answer = "Synthetic verified fixture response with sufficient detail for the memory policy control.";
        when(fixture.verifier().verifyDetailed(anyString(), nullable(String.class), nullable(String.class),
                anyString(), anyString(), anyBoolean()))
                .thenReturn(new FactVerifierService.DetailedVerificationResult(answer, "pass", true, true));
        when(fixture.attribution().promoteForPromptDetailed(
                anyString(), nullable(List.class), nullable(List.class), anyList(), any(), anyBoolean()))
                .thenReturn(promoted(List.of(evidence("L1", "LOCAL_DOC", "release-gate-local", "docs/fixture.txt")),
                        0, 0, 0, 0, 1, 1));
        when(fixture.attribution().appendFinalEvidenceAppendix(anyString(), anyList()))
                .thenAnswer(invocation -> invocation.getArgument(0));
        var request = ChatRequestDto.builder().sessionId(9101L).message(question)
                .model("release-gate-recording-fake").maxTokens(256).mode("FACT").memoryMode("FULL")
                .searchMode(SearchMode.OFF).useWebSearch(false).useRag(false).useVerification(true)
                .understandingEnabled(true).attachmentIds(List.of("release-gate-local"))
                .retrievalRequestIntent(new ChatRequestDto.RetrievalRequestIntent(false, false)).build();
        request.bindAttachmentOwnerIdentity(AttachmentOwnerIdentity.forAnonymous("release-gate-owner"));
        request.bindGeneralGraphScope(staged.scope());
        try {
            ChatResult released;
            try (var scope = com.example.lms.service.chat.ChatRunExecutionContext.bind(run)) {
                released = fixture.workflow().continueChat(request, ignored -> List.of());
            }
            assertTrue(run.understandingIntent().isPresent());
            assertTrue(run.markGenerationSucceeded());
            assertEquals(1L, entered.getCount(), "workflow must stage without preparing the summary");
            var result = executor.submit(() -> {
                try {
                    return staged.commits().prepareTranscript(run, released.content(), false);
                } finally { clearWorkflowState(); }
            });
            if (!entered.await(5, java.util.concurrent.TimeUnit.SECONDS)) {
                result.get(1, java.util.concurrent.TimeUnit.SECONDS);
                org.junit.jupiter.api.Assertions.fail("summary preparation must run");
            }
            var cancelled = executor.submit(() -> staged.registry().cancelExact(9101L, run.clientToken()));
            assertTrue(org.junit.jupiter.api.Assertions.assertDoesNotThrow(
                    () -> cancelled.get(1, java.util.concurrent.TimeUnit.SECONDS),
                    "cancellation must finish while summary preparation is still blocked"));
            assertEquals(1L, release.getCount());
            release.countDown();
            var plan = result.get(3, java.util.concurrent.TimeUnit.SECONDS);
            assertNotNull(plan);
            assertNotNull(plan.fallback());
            assertFalse(run.tryBeginTranscriptCommit());
            assertFalse(run.runTerminalSideEffect(() -> staged.commits().persistOrigin(
                    run, staged.scope().sessionId(), released.content(), plan)));
            verify(fixture.learningWriteInterceptor()).finalizedApproval(0.5);
            org.mockito.Mockito.verifyNoMoreInteractions(fixture.learningWriteInterceptor());
            verifyNoInteractions(memory, history, emitter, fixture.memoryWriteInterceptor());
        } finally {
            release.countDown();
            executor.shutdownNow();
            assertTrue(executor.awaitTermination(5, java.util.concurrent.TimeUnit.SECONDS));
            staged.close();
            clearWorkflowState();
        }
    }

    /** Real staging and run gates; durable stores are boundary doubles, never exercised during staging. */
    private record FinalizedIntentFixture(
            com.example.lms.service.understanding.UnderstandingCommitService commits,
            com.example.lms.service.chat.ChatRunRegistry registry,
            com.example.lms.service.chat.ChatRunExecutionContext run,
            com.example.lms.service.rag.graph.GeneralGraphScope scope,
            ChatHistoryService history,
            com.example.lms.service.understanding.DeferredUnderstandingTask.LearningApproval learning)
            implements AutoCloseable {
        @Override public void close() { ReflectionTestUtils.invokeMethod(registry, "shutdown"); }
    }

    @SuppressWarnings("unchecked")
    private static FinalizedIntentFixture finalizedIntentFixture(MemoryHoldFixture fixture, long sessionId, String question) {
        var session = new com.example.lms.domain.ChatSession();
        session.setId(sessionId);
        session.setOwnerKey("release-gate-owner");
        var authorized = com.example.lms.service.rag.graph.GeneralGraphScope
                .authorize(session, null, "release-gate-owner").orElseThrow();
        com.example.lms.service.rag.graph.GeneralGraphScope scope =
                ReflectionTestUtils.invokeMethod(authorized, "withPolicy", 1L, true);
        assertNotNull(scope);
        var registry = new com.example.lms.service.chat.ChatRunRegistry();
        ReflectionTestUtils.setField(registry, "replayCapacity", 16);
        ReflectionTestUtils.setField(registry, "ttlSeconds", 60);
        var run = registry.beginOrJoin(sessionId).context();
        assertTrue(run.bindPersistedUserMessage(77L));
        var jobs = mock(com.example.lms.jobs.JobService.class);
        when(jobs.runsPersistedJobs()).thenReturn(true);
        when(jobs.derivedReady(com.example.lms.jobs.JobService.FINALIZED_MEMORY_TYPE)).thenReturn(true);
        var sources = mock(com.example.lms.service.rag.graph.GeneralGraphSourceAuthority.class);
        when(sources.source(scope, 77L)).thenReturn(java.util.Optional.of(new com.example.lms.assist.MemoryEvidence(
                "user:77", "message:77", 1L, scope.ownerNamespace(), "USER", "USER_REPORTED", question,
                null, null, null, null, null, null, null)));
        var history = mock(ChatHistoryService.class);
        var memoryApproval = mock(MemoryReinforcementService.class);
        ReflectionTestUtils.setField(fixture.workflow(), "chatHistoryService", mock(ChatHistoryService.class));
        when(memoryApproval.understandingMemoryApproved()).thenReturn(true);
        var manager = mock(org.springframework.transaction.PlatformTransactionManager.class);
        when(manager.getTransaction(any())).thenAnswer(ignored -> new org.springframework.transaction.support.SimpleTransactionStatus());
        var commits = new com.example.lms.service.understanding.UnderstandingCommitService(jobs, sources, history,
                mock(com.example.lms.service.understanding.UnderstandingReceiptRepository.class), memoryApproval,
                new com.fasterxml.jackson.databind.ObjectMapper(), manager);
        var provider = mock(org.springframework.beans.factory.ObjectProvider.class);
        when(provider.getIfAvailable()).thenReturn(commits);
        ReflectionTestUtils.setField(fixture.workflow(), "understandingCommits", provider);
        var learning = new com.example.lms.service.understanding.DeferredUnderstandingTask.LearningApproval(0.5, null);
        when(fixture.learningWriteInterceptor().finalizedApproval(0.5)).thenReturn(learning);
        return new FinalizedIntentFixture(commits, registry, run, scope, history, learning);
    }

    @Test
    void completedAnswerSurvivesFinalPostprocessFailureWithoutKnowledgeWrites() {
        MemoryHoldFixture fixture = memoryHoldFixture();
        clearWorkflowState();
        try {
            String answer = "Position and momentum cannot both have arbitrarily small uncertainty.";
            when(fixture.model().chat(anyList())).thenReturn(ChatResponse.builder()
                    .aiMessage(AiMessage.from(answer)).build());
            FinalAnswerPostProcessor processor = mock(FinalAnswerPostProcessor.class);
            when(processor.process(any())).thenAnswer(invocation -> {
                FinalAnswerPostProcessor.Request input = invocation.getArgument(0);
                assertTrue(input.candidate().contains(answer));
                verify(fixture.model(), org.mockito.Mockito.atLeastOnce()).chat(anyList());
                throw new java.util.concurrent.CompletionException(
                        new IllegalStateException("synthetic-private-postprocess-message"));
            });
            ReflectionTestUtils.setField(fixture.workflow(), "finalAnswerPostProcessor", processor);
            ChatRequestDto request = ChatRequestDto.builder()
                    .message("Explain the uncertainty principle in one sentence.")
                    .model("release-gate-recording-fake").maxTokens(256).mode("FACT")
                    .memoryMode("FULL").searchMode(SearchMode.OFF)
                    .useWebSearch(false).useRag(false).useVerification(false).build();

            ChatResult result = org.junit.jupiter.api.Assertions.assertDoesNotThrow(
                    () -> fixture.workflow().continueChat(request, ignored -> List.of()));

            assertTrue(result.content().startsWith("[품질 저하]"));
            assertTrue(result.content().endsWith(answer));
            assertFalse(result.content().contains("synthetic-private-postprocess-message"));
            assertEquals("postprocess_failed", TraceStore.get("finalAnswer.postprocess.reason"));
            assertEquals(false, TraceStore.get("finalAnswer.memorySaveAllowed"));
            assertEquals("postprocess_failed", TraceStore.get("finalAnswer.memoryDenyReason"));
            verifyNoInteractions(fixture.learningWriteInterceptor(), fixture.memoryWriteInterceptor());
            verify(fixture.model(), org.mockito.Mockito.atLeastOnce()).chat(anyList());
        } finally {
            clearWorkflowState();
        }
    }

    @Test
    void postprocessFailurePreservesEvidenceHoldInsteadOfPublishingDraft() {
        MemoryHoldFixture fixture = memoryHoldFixture();
        clearWorkflowState();
        try {
            FinalAnswerPostProcessor processor = mock(FinalAnswerPostProcessor.class);
            when(processor.process(any())).thenThrow(new IllegalStateException("synthetic failure"));
            ReflectionTestUtils.setField(fixture.workflow(), "finalAnswerPostProcessor", processor);
            ChatRequestDto request = ChatRequestDto.builder()
                    .message("If no reliable evidence is available, reply with evidence_needed.")
                    .model("release-gate-recording-fake").maxTokens(256).mode("FACT")
                    .memoryMode("FULL").searchMode(SearchMode.AUTO)
                    .useWebSearch(false).useRag(false).useVerification(true)
                    .retrievalRequestIntent(new ChatRequestDto.RetrievalRequestIntent(null, null))
                    .attachmentIds(List.of("release-gate-local")).build();
            request.bindAttachmentOwnerIdentity(AttachmentOwnerIdentity.forAnonymous("release-gate-owner"));
            ChatResult result = org.junit.jupiter.api.Assertions.assertDoesNotThrow(
                    () -> fixture.workflow().continueChat(request, ignored -> List.of()));
            assertTrue(result.content().contains("evidence_needed"));
            assertFalse(result.content().contains("verified draft"));
            assertEquals(false, TraceStore.get("finalAnswer.releaseAllowed"));
            verifyNoInteractions(fixture.learningWriteInterceptor(), fixture.memoryWriteInterceptor());
        } finally {
            clearWorkflowState();
        }
    }

    @Test
    void finalPostprocessSalvageNeverConsumesWrappedControlExceptions() {
        var terminal = new com.example.lms.llm.gateway.LlmResponseTerminalException(
                "content_filter", com.example.lms.llm.gateway.LlmFailureClass.NONE,
                null, null, "incomplete", "content_filter", null);
        for (RuntimeException control : List.of(new java.util.concurrent.CancellationException(),
                new ChatHistoryService.SessionQuotaExceededException(), terminal)) {
            MemoryHoldFixture fixture = memoryHoldFixture();
            clearWorkflowState();
            try {
                var wrapped = new java.util.concurrent.CompletionException(control);
                FinalAnswerPostProcessor processor = mock(FinalAnswerPostProcessor.class);
                when(processor.process(any())).thenThrow(wrapped);
                ReflectionTestUtils.setField(fixture.workflow(), "finalAnswerPostProcessor", processor);
                ChatRequestDto request = ChatRequestDto.builder().message("Explain photosynthesis.")
                        .model("release-gate-recording-fake").maxTokens(256).mode("FACT")
                        .memoryMode("FULL").searchMode(SearchMode.OFF)
                        .useWebSearch(false).useRag(false).useVerification(false).build();
                RuntimeException failure = org.junit.jupiter.api.Assertions.assertThrows(RuntimeException.class,
                        () -> fixture.workflow().continueChat(request, ignored -> List.of()));
                org.junit.jupiter.api.Assertions.assertSame(wrapped, failure);
                verifyNoInteractions(fixture.learningWriteInterceptor(), fixture.memoryWriteInterceptor());
            } finally {
                clearWorkflowState();
            }
        }
    }

    @ParameterizedTest
    @ValueSource(strings = {"unknown", "rejected"})
    void chosenReleaseSurvivesPostprocessFailureWithoutMemoryWrites(String status) {
        MemoryHoldFixture fixture = memoryHoldFixture();
        clearWorkflowState();
        try {
            String draft = "Synthetic ordinary model draft.";
            String expected = "unknown".equals(status)
                    ? draft
                    : "Information unavailable: final verification rejected the draft.";
            when(fixture.model().chat(anyList())).thenReturn(ChatResponse.builder()
                    .aiMessage(AiMessage.from(draft)).build());
            when(fixture.verifier().verifyDetailed(anyString(), nullable(String.class),
                    nullable(String.class), anyString(), anyString(), anyBoolean()))
                    .thenReturn(new FactVerifierService.DetailedVerificationResult(
                            draft, status, !"unknown".equals(status), false));
            when(fixture.attribution().promoteForPromptDetailed(anyString(), nullable(List.class),
                    nullable(List.class), anyList(), any(), anyBoolean()))
                    .thenReturn(promoted(List.of(evidence("L1", "LOCAL_DOC", "release-gate-local",
                            "docs/fixture.txt")), 0, 0, 0, 0, 1, 1));
            when(fixture.attribution().appendFinalEvidenceAppendix(anyString(), anyList()))
                    .thenAnswer(invocation -> invocation.getArgument(0));
            FinalAnswerPostProcessor processor = mock(FinalAnswerPostProcessor.class);
            when(processor.process(any())).thenAnswer(invocation -> {
                FinalAnswerPostProcessor.Request input = invocation.getArgument(0);
                assertEquals(expected, input.candidate());
                verify(fixture.model(), org.mockito.Mockito.atLeastOnce()).chat(anyList());
                throw new java.util.concurrent.CompletionException(
                        new IllegalStateException("synthetic-private-postprocess-message"));
            });
            ReflectionTestUtils.setField(fixture.workflow(), "finalAnswerPostProcessor", processor);
            ChatRequestDto request = ChatRequestDto.builder()
                    .message("Explain the synthetic fixture.")
                    .model("release-gate-recording-fake").maxTokens(256).mode("FACT")
                    .memoryMode("FULL").searchMode(SearchMode.OFF)
                    .useWebSearch(false).useRag(false).useVerification(true)
                    .attachmentIds(List.of("release-gate-local"))
                    .retrievalRequestIntent(new ChatRequestDto.RetrievalRequestIntent(false, false)).build();
            request.bindAttachmentOwnerIdentity(AttachmentOwnerIdentity.forAnonymous("release-gate-owner"));

            ChatResult result = org.junit.jupiter.api.Assertions.assertDoesNotThrow(
                    () -> fixture.workflow().continueChat(request, ignored -> List.of()));

            if ("unknown".equals(status)) {
                assertTrue(result.content().endsWith(expected));
                assertTrue(result.content().contains("[품질 저하]"));
            } else {
                assertEquals(expected, result.content());
            }
            assertEquals("unknown".equals(status), result.content().contains(draft));
            assertFalse(result.content().contains("synthetic-private-postprocess-message"));
            assertEquals("unknown".equals(status) ? "UNVERIFIED" : "REJECT",
                    TraceStore.get("finalAnswer.releaseStatus"));
            assertEquals("unknown".equals(status) ? "verification_unknown_release" : "verification_rejected",
                    TraceStore.get("finalAnswer.releaseReason"));
            assertEquals("unknown".equals(status), TraceStore.get("finalAnswer.releaseAllowed"));
            assertEquals(false, TraceStore.get("finalAnswer.memorySaveAllowed"));
            assertEquals("postprocess_failed", TraceStore.get("finalAnswer.memoryDenyReason"));
            verify(fixture.verifier()).verifyDetailed(anyString(), nullable(String.class),
                    nullable(String.class), anyString(), anyString(), anyBoolean());
            verifyNoInteractions(fixture.learningWriteInterceptor(), fixture.memoryWriteInterceptor(),
                    ReflectionTestUtils.getField(fixture.workflow(), "understandAndMemorizeInterceptor"));
        } finally {
            clearWorkflowState();
        }
    }

    @ParameterizedTest
    @ValueSource(strings = {"gap", "rejected-recovery", "sufficient", "denied", "empty",
            "short-budget", "official-only", "policy-block", "rejected-missing", "rejected-two",
            "throw-missing", "throw-two", "cancel-missing", "cancel-two", "gap-filtered"})
    void reopensQualifiedJevNoneOnlyForAnAdmittedDraftGap(String scenario) {
        boolean seeded = scenario.endsWith("-missing") || scenario.endsWith("-two");
        boolean filtered = "gap-filtered".equals(scenario);
        boolean cancelled = scenario.startsWith("cancel-");
        boolean failedBuild = scenario.startsWith("throw-");
        Integer prior = scenario.endsWith("-two") ? 2 : null;
        var fixture = memoryHoldFixture();
        var candidateBuilt = new java.util.concurrent.atomic.AtomicBoolean();
        if (seeded) {
            ReflectionTestUtils.setField(fixture.workflow(), "promptBuilder", new StandardPromptBuilder() {
                @Override public String build(com.example.lms.prompt.PromptContext ctx) {
                    String prompt = super.build(ctx);
                    if (ctx.evidence() != null && !ctx.evidence().isEmpty()) {
                        candidateBuilt.set(true);
                        if (cancelled) throw new java.util.concurrent.CancellationException("test cancellation");
                        if (failedBuild) throw new IllegalStateException("test prompt failure");
                    }
                    return prompt;
                }
            });
        }
        ReflectionTestUtils.setField(fixture.workflow(), "chatHistoryService", mock(ChatHistoryService.class));
        if ("policy-block".equals(scenario)) {
            var classifier = mock(QueryDomainClassifier.class);
            when(classifier.classify(anyString())).thenAnswer(invocation -> {
                TraceStore.put("blackbox.risk.routingDecision", "BLOCK");
                return com.example.lms.rag.model.QueryDomain.GENERAL;
            });
            ReflectionTestUtils.setField(fixture.workflow(), "queryDomainClassifier", classifier);
        }
        var registry = new com.example.lms.service.chat.ChatRunRegistry();
        ReflectionTestUtils.setField(registry, "replayCapacity", 16);
        ReflectionTestUtils.setField(registry, "ttlSeconds", 60);
        var run = registry.beginOrJoin(63791L).context();
        run.installRequestDeadline(new com.abandonware.ai.addons.budget.TimeBudget(
                "short-budget".equals(scenario) ? 8_000L : 60_000L));
        var web = mock(com.example.lms.service.rag.WebSearchRetriever.class);
        ReflectionTestUtils.setField(fixture.workflow(), "webSearchRetriever", web);
        String question = "What does the synthetic Aster release provide?";
        if ("denied".equals(scenario)) question += " Do not search the web.";
        String locator = "https://example.test/aster-release";
        String statement = "The synthetic Aster release includes an offline viewer.";
        var doc = dev.langchain4j.rag.content.Content.from(dev.langchain4j.data.segment.TextSegment.from(statement,
                dev.langchain4j.data.document.Metadata.from(Map.of("url", locator, "kind", "WEB"))));
        var sources = List.of(new RagEvidenceMetadata("W1", "WEB", "Aster release", locator,
                null, null, null, 1, 0.9, "test"));
        var ineligible = dev.langchain4j.rag.content.Content.from(dev.langchain4j.data.segment.TextSegment.from(
                "Filtered result", dev.langchain4j.data.document.Metadata.from(Map.of(
                        "kind", "WEB", "url", locator + "-hidden", "grandas_managed", "true", "promptEligible", "false"))));
        when(web.retrieve(any(dev.langchain4j.rag.query.Query.class)))
                .thenReturn("empty".equals(scenario) ? List.of() : filtered ? List.of(doc, ineligible) : List.of(doc));
        when(fixture.attribution().promoteForPromptDetailed(eq(question), eq(List.of(doc)),
                nullable(List.class), nullable(List.class), any(), anyBoolean()))
                .thenAnswer(invocation -> {
                    TraceStore.put("rag.evidence.promotion.candidateCount", 1);
                    TraceStore.put("rag.evidence.promotion.promotedCount", 1);
                    TraceStore.put("prompt.citableEvidenceCount", 1);
                    return new RagEvidenceAttributionService.PromotionResult(
                            RagEvidenceAttributionService.PromotionStatus.PROMOTED,
                            RagEvidenceAttributionService.PromotionReason.PROMOTED, sources, 1, 1, 0, 0, 0, 0);
                });
        when(fixture.attribution().appendFinalEvidenceAppendix(anyString(), anyList())).thenCallRealMethod();
        var draft = ChatResponse.builder().aiMessage(AiMessage.from("sufficient".equals(scenario) ? statement
                : "There is insufficient evidence to answer.")).build();
        var revised = scenario.startsWith("rejected-") ? draft
                : ChatResponse.builder().aiMessage(AiMessage.from(statement + " [W1](" + locator + ")")).build();
        var promptCalls = new java.util.ArrayList<List<ChatMessage>>();
        when(fixture.model().chat(anyList())).thenAnswer(invocation -> {
            promptCalls.add(List.copyOf(invocation.getArgument(0)));
            if (filtered && promptCalls.size() == 1) TraceStore.put("rag.lineage.retrievedCount", 2);
            if (seeded && promptCalls.size() == 1) {
                TraceStore.put("prompt.citableEvidenceCount", prior);
                TraceStore.put("prompt.citableEvidenceRenderedCount", prior);
                TraceStore.put("prompt.searchEvidenceRenderedCount", prior);
                TraceStore.put("rag.evidence.promotion.candidateCount", prior);
                TraceStore.put("promptBuilder.evidenceEmpty", prior == null ? null : Boolean.FALSE);
            }
            return promptCalls.size() == 1 ? draft : revised;
        });
        clearWorkflowState();
        try (var binding = com.example.lms.service.chat.ChatRunExecutionContext.bind(run)) {
            TraceStore.putInternal("web.publicAdaptive", true);
            TraceStore.putInternal("chat.search.jevNoneRecheck", true);
            TraceStore.put("chat.search.autoDecision.initialWeb", false);
            var request = ChatRequestDto.builder().sessionId(63791L).message(question)
                    .model("release-gate-recording-fake").maxTokens(256).mode("FACT").memoryMode("OFF").polish(false)
                    .searchMode(SearchMode.AUTO).useWebSearch(false).useRag(false).useVerification(false)
                    .officialSourcesOnly("official-only".equals(scenario))
                    .retrievalRequestIntent(new ChatRequestDto.RetrievalRequestIntent(null, false)).build();
            if (seeded) {
                if (cancelled) {
                    org.junit.jupiter.api.Assertions.assertThrows(java.util.concurrent.CancellationException.class,
                            () -> fixture.workflow().continueChat(request, ignored -> List.of()));
                } else {
                    var rejected = fixture.workflow().continueChat(request, ignored -> List.of());
                    assertTrue(rejected.evidenceMetadata().isEmpty());
                }
                assertTrue(candidateBuilt.get());
                verify(web, times(1)).retrieve(any(dev.langchain4j.rag.query.Query.class));
                verify(fixture.model(), times(cancelled || failedBuild ? 1 : 2)).chat(anyList());
                assertNull(TraceStore.get("chat.search.autoDecision.draftRecoveryAccepted"));
                assertEquals(prior, TraceStore.get("prompt.citableEvidenceCount"));
                assertEquals(prior, TraceStore.get("prompt.citableEvidenceRenderedCount"));
                assertEquals(prior, TraceStore.get("prompt.searchEvidenceRenderedCount"));
                assertEquals(prior, TraceStore.get("rag.evidence.promotion.candidateCount"));
                assertEquals(prior == null ? null : Boolean.FALSE, TraceStore.get("promptBuilder.evidenceEmpty"));
                return;
            }
            var result = fixture.workflow().continueChat(request, ignored -> List.of());
            boolean regenerated = filtered || "gap".equals(scenario) || "rejected-recovery".equals(scenario);
            boolean searched = regenerated || "empty".equals(scenario) || "official-only".equals(scenario);
            if (searched) assertEquals(Boolean.TRUE, TraceStore.get("chat.search.autoDecision.draftGapSearch"),
                    () -> "admission marker=" + TraceStore.get("chat.search.jevNoneRecheck")
                            + ", cancellation=" + run.isCancellationRequested()
                            + ", risk=" + TraceStore.get("blackbox.risk.routingDecision"));
            verify(web, times(searched ? 1 : 0)).retrieve(any(dev.langchain4j.rag.query.Query.class));
            verify(fixture.model(), times(regenerated ? 2 : 1)).chat(anyList());
            if (filtered || "gap".equals(scenario)) {
                var recoveryMessages = promptCalls.get(1);
                assertTrue(recoveryMessages.stream().filter(UserMessage.class::isInstance)
                        .map(UserMessage.class::cast).map(UserMessage::singleText)
                        .anyMatch(text -> text.contains(statement) && text.contains("[W1]")));
                assertTrue(recoveryMessages.stream()
                        .filter(dev.langchain4j.data.message.SystemMessage.class::isInstance)
                        .map(dev.langchain4j.data.message.SystemMessage.class::cast)
                        .noneMatch(message -> message.text().contains(statement)));
                assertEquals(question, assertInstanceOf(UserMessage.class,
                        recoveryMessages.get(recoveryMessages.size() - 1)).singleText());
                assertEquals(true, TraceStore.get("chat.search.autoDecision.draftRecoveryAccepted"));
                assertEquals(List.of(locator), result.evidenceMetadata().stream().map(RagEvidenceMetadata::source).toList());
                assertEquals("evidence_present", TraceStore.get("finalAnswer.evidenceReleaseState"));
                assertTrue(result.content().contains(statement + " [W1](" + locator + ")"));
                assertEquals(filtered ? 4 : 1, TraceStore.get("rag.lineage.retrievedCount"));
                assertEquals(1, TraceStore.get("rag.lineage.promptEvidenceCount"));
                assertEquals(1, TraceStore.get("prompt.citableEvidenceCount"));
                assertEquals(1, TraceStore.get("prompt.searchEvidenceRenderedCount"));
                assertEquals(1, TraceStore.get("prompt.citableEvidenceRenderedCount"));
            } else {
                assertNull(TraceStore.get("chat.search.autoDecision.draftRecoveryAccepted"));
                if ("rejected-recovery".equals(scenario)) {
                    assertEquals(0, TraceStore.get("rag.lineage.retrievedCount"));
                    assertEquals(0, TraceStore.get("rag.lineage.promptEvidenceCount"));
                    assertEquals(0, TraceStore.get("prompt.citableEvidenceCount"));
                    assertEquals(0, TraceStore.get("prompt.searchEvidenceRenderedCount"));
                    assertEquals(0, TraceStore.get("prompt.citableEvidenceRenderedCount"));
                    assertEquals(Boolean.TRUE, TraceStore.get("promptBuilder.evidenceEmpty"));
                    assertTrue(result.evidenceMetadata().isEmpty());
                }
            }
        } finally {
            ReflectionTestUtils.invokeMethod(registry, "shutdown");
            clearWorkflowState();
        }
    }

    @ParameterizedTest
    @ValueSource(ints = {-1, 0, 2})
    void auxiliaryPromptLeavesSelectedEvidenceCountsUntouched(int seed) {
        var fixture = memoryHoldFixture();
        Integer prior = seed < 0 ? null : seed;
        clearWorkflowState();
        try {
            TraceStore.put("prompt.searchEvidenceRenderedCount", prior);
            TraceStore.put("prompt.citableEvidenceRenderedCount", prior);
            Boolean priorEmpty = prior == null ? null : prior == 0;
            TraceStore.put("promptBuilder.evidenceEmpty", priorEmpty);
            List<?> messages = ReflectionTestUtils.invokeMethod(fixture.workflow(),
                    "buildPostOrchestrationPromptMessages", "general.background", "system", "fixture");
            assertFalse(messages.isEmpty());
            assertEquals(priorEmpty, TraceStore.get("promptBuilder.evidenceEmpty"));
            assertEquals(prior, TraceStore.get("prompt.searchEvidenceRenderedCount"));
            assertEquals(prior, TraceStore.get("prompt.citableEvidenceRenderedCount"));

            var verifier = mock(FactVerifierService.class, org.mockito.Mockito.CALLS_REAL_METHODS);
            ReflectionTestUtils.setField(verifier, "promptBuilder", new StandardPromptBuilder());
            String correction = ReflectionTestUtils.invokeMethod(verifier, "buildVerifierPrompt",
                    "FACT_CORRECTION", "%s", (Object) new Object[]{"synthetic"});
            assertFalse(correction.isEmpty());
            assertEquals(priorEmpty, TraceStore.get("promptBuilder.evidenceEmpty"));
            assertEquals(prior, TraceStore.get("prompt.searchEvidenceRenderedCount"));
            assertEquals(prior, TraceStore.get("prompt.citableEvidenceRenderedCount"));
        } finally {
            clearWorkflowState();
        }
    }

    @ParameterizedTest
    @ValueSource(strings = {"failed", "cancelled", "empty", "success", "disabled"})
    void typedSupplierOutcomeDistinguishesLookupFailureEmptyAndSkippedWithoutRetry(String variant) {
        MemoryHoldFixture fixture = memoryHoldFixture();
        ReflectionTestUtils.setField(fixture.workflow(), "hybridTopK", 2);
        for (String field : List.of("keepNBrief", "keepNStd", "keepNDeep", "keepNUltra"))
            ReflectionTestUtils.setField(fixture.workflow(), field, 2);
        var plate = mock(com.example.lms.artplate.ArtPlateSpec.class);
        when(plate.webTopK()).thenReturn(2);
        when(plate.webBudgetMs()).thenReturn(2_000);
        var plateGate = mock(com.example.lms.artplate.NineArtPlateGate.class);
        when(plateGate.decide(any())).thenReturn(plate);
        ReflectionTestUtils.setField(fixture.workflow(), "nineArtPlateGate", plateGate);
        ReflectionTestUtils.setField(fixture.workflow(), "rescueCount", new java.util.concurrent.atomic.AtomicLong());
        ReflectionTestUtils.setField(fixture.workflow(), "disambiguationService",
                mock(com.example.lms.service.disambiguation.QueryDisambiguationService.class));
        var preprocessor = (QueryContextPreprocessor) ReflectionTestUtils.getField(fixture.workflow(), "qcPreprocessor");
        when(preprocessor.inferIntent(anyString())).thenReturn("GENERAL");
        var hybrid = mock(com.example.lms.service.rag.HybridRetriever.class);
        var web = mock(com.example.lms.service.rag.WebSearchRetriever.class);
        ReflectionTestUtils.setField(fixture.workflow(), "hybridRetriever", hybrid);
        ReflectionTestUtils.setField(fixture.workflow(), "webSearchRetriever", web);
        ReflectionTestUtils.setField(fixture.workflow(), "emptyTopDocsCount", new java.util.concurrent.atomic.AtomicLong());
        var calls = new java.util.concurrent.atomic.AtomicInteger();
        boolean enabled = !"disabled".equals(variant);
        clearWorkflowState();
        try {
            var request = ChatRequestDto.builder().message("Describe the current synthetic Aster weapon evidence.")
                    .model("release-gate-recording-fake").maxTokens(256).mode("FACT").memoryMode("OFF").polish(false)
                    .executionMode(com.example.lms.domain.enums.ExecutionMode.AUTO)
                    .searchMode(enabled ? SearchMode.AUTO : SearchMode.OFF).useWebSearch(enabled).useRag(false)
                    .retrievalRequestIntent(new ChatRequestDto.RetrievalRequestIntent(enabled, false))
                    .useVerification(true).build();
            var result = fixture.workflow().continueChat(request, (ChatWorkflow.WebEvidenceSupplier) ignored -> {
                calls.incrementAndGet();
                if ("failed".equals(variant)) throw new IllegalStateException();
                if ("cancelled".equals(variant)) throw new java.util.concurrent.CancellationException();
                if (!"success".equals(variant)) return List.of();
                return List.of(dev.langchain4j.rag.content.Content.from(dev.langchain4j.data.segment.TextSegment.from(
                        "Synthetic Aster uses Glacier foil; this is an unofficial test claim.",
                        dev.langchain4j.data.document.Metadata.from(Map.of("url", "https://example.test/supplier", "kind", "WEB")))));
            });
            assertEquals(enabled ? 1 : 0, calls.get());
            verify(fixture.model(), times(1)).chat(anyList());
            verifyNoInteractions(hybrid, web);
            assertFalse(result.content().isBlank());
            assertEquals(true, TraceStore.get("web.evidenceSupplier.present"));
            assertEquals(enabled, TraceStore.get("web.evidenceSupplier.webEnabled"));
            assertEquals(enabled, TraceStore.get("web.evidenceSupplier.invoked"));
            boolean failed = "failed".equals(variant) || "cancelled".equals(variant);
            assertEquals(failed, TraceStore.get("web.evidenceSupplier.failed"));
            assertEquals(enabled && !failed, TraceStore.get("web.evidenceSupplier.completed"));
            assertEquals("success".equals(variant) ? 1 : 0, TraceStore.get("web.evidenceSupplier.resultCount"));
            assertEquals("cancelled".equals(variant), TraceStore.get("web.evidenceSupplier.cancellationObserved"));
            assertEquals(true, TraceStore.get("finalAnswer.releaseAllowed"));
            assertEquals(false, TraceStore.get("finalAnswer.memorySaveAllowed"));
        } finally { clearWorkflowState(); }
    }

    @ParameterizedTest
    @ValueSource(strings = {"cited", "fail_soft", "uncited", "unknown_marker", "extra_marker",
            "revision_mismatch", "foreign_owner", "wrong_requested_id", "empty", "failed",
            "rejected", "insufficient", "explicit_required", "accepted_unknown",
            "unrendered", "label_spoof", "long_document", "budget_omitted", "timed", "markdown_heading",
            "mixed", "mixed_cited", "mixed_inline", "mixed_foreign_marker", "quote",
            "unsupported_cited", "paraphrase_unknown", "punctuation_collision", "shared_citation", "truncated_qualifier", "fallback_restore", "hidden_middle", "visible_tail", "two_doc_exact_bold", "two_doc_plain_bold"})
    void scopedCitedAttachmentUnknownVerdictReleasesOnlyCurrentOwnerEvidence(String variant) {
        MemoryHoldFixture fixture = memoryHoldFixture();
        ReflectionTestUtils.setField(fixture.workflow(), "disambiguationService",
                mock(com.example.lms.service.disambiguation.QueryDisambiguationService.class));
        var preprocessor = (QueryContextPreprocessor) ReflectionTestUtils.getField(fixture.workflow(), "qcPreprocessor");
        when(preprocessor.inferIntent(anyString())).thenReturn("GENERAL");
        var rag = mock(com.example.lms.service.rag.LangChainRAGService.class);
        var retriever = mock(dev.langchain4j.rag.content.retriever.ContentRetriever.class);
        when(rag.asContentRetriever(nullable(String.class))).thenReturn(retriever);
        when(retriever.retrieve(any())).thenReturn(List.of("foreign_owner", "fallback_restore").contains(variant)
                ? List.of(dev.langchain4j.rag.content.Content.from(
                        dev.langchain4j.data.segment.TextSegment.from("Unrelated public retrieval context.")))
                : List.of());
        ReflectionTestUtils.setField(fixture.workflow(), "ragSvc", rag);
        String sourceId = "733e4ea2-4fb1-45d2-92a0-054ee9d3eb4b";
        boolean twoDocs = variant.startsWith("two_doc_");
        String obsoleteId = "7cf031cb-313e-4082-8cdb-99c57fe6b189";
        String draft = "The fixture value is 42. [D1]";
        if ("uncited".equals(variant)) draft = "The fixture value is 42.";
        if ("unknown_marker".equals(variant)) draft = "The fixture value is 42. [D2]";
        if ("extra_marker".equals(variant)) draft += " [W99]";
        if ("mixed".equals(variant)) draft += "\nIt guarantees 99% reliability.";
        if ("mixed_cited".equals(variant)) draft += "\nIt guarantees 99% reliability. [D1]";
        if ("mixed_inline".equals(variant)) draft += " It guarantees 99% reliability.";
        if ("mixed_foreign_marker".equals(variant)) draft += "\nIt guarantees 99% reliability. [W99]";
        if ("quote".equals(variant)) draft = "\"The fixture value is 42.\" [D1]";
        if ("unsupported_cited".equals(variant)) draft = "The fixture value is 99. [D1]";
        if ("paraphrase_unknown".equals(variant)) draft = "The fixture value must be forty-two. [D1]";
        if ("punctuation_collision".equals(variant)) draft = "The fixture value is 4.2. [D1]";
        if ("shared_citation".equals(variant)) draft = "It guarantees 99% reliability. The fixture value is 42. [D1]";
        if ("truncated_qualifier".equals(variant)) draft = "The fixture value is 42 [D1]";
        if ("hidden_middle".equals(variant)) draft = "The fixture value is 42 [D1]";
        if ("fallback_restore".equals(variant)) {
            ReflectionTestUtils.setField(fixture.workflow(), "env", new org.springframework.mock.env.MockEnvironment());
            draft += "\nIt guarantees 99% reliability.";
            var guard = (EvidenceAwareGuard) ReflectionTestUtils.getField(fixture.workflow(), "evidenceAwareGuard");
            var preparation = mock(EvidenceAwareGuard.InteractionEvidencePreparation.class);
            when(preparation.cleanEvidence()).thenReturn(List.of());
            when(guard.prepareInteractionEvidence(any(), anyList(), any())).thenReturn(preparation);
            var decision = mock(EvidenceAwareGuard.GuardDecision.class);
            when(decision.action()).thenReturn(EvidenceAwareGuard.GuardAction.REWRITE);
            when(guard.guardWithEvidence(anyString(), anyList(), anyInt(), any())).thenReturn(decision);
            var composer = mock(com.example.lms.service.rag.EvidenceAnswerComposer.class);
            when(composer.compose(anyString(), anyList(), anyBoolean())).thenReturn(draft);
            ReflectionTestUtils.setField(fixture.workflow(), "evidenceAnswerComposer", composer);
        }
        var metadata = dev.langchain4j.data.document.Metadata.from(Map.of(
                "source", "attachment", "sourceId", "attachment:" + sourceId, "sourceRevision", 1L,
                "displayName", "fixture.txt", "documentRole", "reference", "locator", "line 1"));
        String documentBody = ("markdown_heading".equals(variant) ? "Intro\n### Details\n" : "")
                + "The fixture value is 42."
                + ("long_document".equals(variant) ? " Filler context.".repeat(500) : "");
        if ("truncated_qualifier".equals(variant)) documentBody =
                "x".repeat(2_000 - "The fixture value is 42".length() - 1) + "\n"
                + "The fixture value is 42 but only under condition X. " + "Filler context. ".repeat(500);
        if ("hidden_middle".equals(variant)) documentBody =
                "x".repeat(2_000 - "The fixture value is 42".length() - 1) + "\n"
                + "The fixture value is 42 but only under condition X. " + "Filler context. ".repeat(50)
                + "\nThe fixture value is 42\n" + "Filler context. ".repeat(500);
        if ("visible_tail".equals(variant)) documentBody = "Filler context. ".repeat(500) + "\nThe fixture value is 42.";
        if (twoDocs) {
            documentBody = "The fixture value is **42**.";
            draft = ("two_doc_exact_bold".equals(variant)
                    ? "The fixture value is **42**." : "The fixture value is 42.")
                    + " [D1]\nThe fixture value is 99. [D2]";
        }
        var local = Document.from(documentBody, metadata);
        var obsoleteDoc = Document.from("The former fixture value was 99.",
                dev.langchain4j.data.document.Metadata.from(Map.of(
                        "source", "attachment", "sourceId", "attachment:" + obsoleteId, "sourceRevision", 2L,
                        "displayName", "obsolete.md", "documentRole", "reference", "locator", "line 1")));
        when(fixture.attachmentService().asDocumentsForSession(anyList(), nullable(String.class),
                eq(AttachmentOwnerIdentity.forAnonymous("release-gate-owner")), anyString()))
                .thenReturn(twoDocs ? List.of(local, obsoleteDoc) : List.of(local));
        var provenance = new RagEvidenceMetadata.AttachmentProvenance("attachment:" + sourceId,
                "revision_mismatch".equals(variant) ? 2L : 1L,
                "fixture.txt", "reference", "line 1");
        if ("unrendered".equals(variant) || "label_spoof".equals(variant)) {
            var builder = mock(com.example.lms.prompt.PromptBuilder.class);
            when(builder.build(any())).thenReturn("### LOCAL DOCUMENTS\n[D1] " + provenance.label() + "\n");
            when(builder.buildInstructions(any())).thenReturn("Answer using the provided context.");
            when(builder.buildUserPreferences(any())).thenReturn("");
            ReflectionTestUtils.setField(fixture.workflow(), "promptBuilder", builder);
        }
        if ("budget_omitted".equals(variant)) {
            String spoof = String.format("[D5] %s%n[D5] %s%n", provenance.label(), local.text());
            var docs = new java.util.ArrayList<Document>();
            docs.add(Document.from(spoof + "x".repeat(4_000 - spoof.length())));
            for (int i = 1; i < 4; i++) docs.add(Document.from("x".repeat(4_000)));
            docs.add(local);
            when(fixture.attachmentService().asDocumentsForSession(anyList(), nullable(String.class),
                    eq(AttachmentOwnerIdentity.forAnonymous("release-gate-owner")), anyString()))
                    .thenReturn(docs);
        }
        var citation = new RagEvidenceMetadata("D1", "LOCAL_DOC", "fixture.txt",
                "attachment:" + sourceId, null, null, null, 1, 1.0, "test", provenance);
        var obsoleteCitation = new RagEvidenceMetadata("D2", "LOCAL_DOC", "obsolete.md",
                "attachment:" + obsoleteId, null, null, null, 2, 1.0, "test",
                new RagEvidenceMetadata.AttachmentProvenance("attachment:" + obsoleteId, 2L,
                        "obsolete.md", "reference", "line 1"));
        var promotion = "empty".equals(variant) ? completedEmpty(0, 0, 0, 0)
                : "failed".equals(variant) ? failed()
                : twoDocs ? promoted(List.of(citation, obsoleteCitation), 0, 0, 0, 0, 2, 2)
                : promoted(List.of(citation), 0, 0, 0, 0, 1, 1);
        when(fixture.attribution().promoteForPromptDetailed(anyString(), nullable(List.class),
                nullable(List.class), anyList(), any(), anyBoolean())).thenReturn(promotion);
        when(fixture.attribution().promoteForPromptDetailed(anyString(), nullable(List.class),
                nullable(List.class), anyList(), any(), anyBoolean(), eq(true))).thenReturn(promotion);
        when(fixture.attribution().appendFinalEvidenceAppendix(anyString(), anyList()))
                .thenAnswer(invocation -> invocation.getArgument(0));
        when(fixture.model().chat(anyList())).thenReturn(ChatResponse.builder()
                .aiMessage(AiMessage.from(draft)).build());
        String status = List.of("rejected", "insufficient", "fail_soft").contains(variant)
                ? variant : "unknown";
        when(fixture.verifier().verifyDetailed(anyString(), nullable(String.class),
                nullable(String.class), anyString(), anyString(), anyBoolean()))
                .thenReturn(new FactVerifierService.DetailedVerificationResult(draft, status,
                        List.of("rejected", "insufficient").contains(variant),
                        "accepted_unknown".equals(variant)));
        var timingEvents = mock(com.example.lms.debug.DebugEventStore.class);
        if ("timed".equals(variant)) {
            ReflectionTestUtils.setField(fixture.workflow(), "debugEventStore", timingEvents);
            String timedDraft = draft;
            when(fixture.model().chat(anyList())).thenAnswer(ignored -> {
                Thread.sleep(40);
                return ChatResponse.builder().aiMessage(AiMessage.from(timedDraft)).build();
            });
            when(fixture.verifier().verifyDetailed(anyString(), nullable(String.class),
                    nullable(String.class), anyString(), anyString(), anyBoolean()))
                    .thenAnswer(ignored -> {
                        Thread.sleep(60);
                        return new FactVerifierService.DetailedVerificationResult(timedDraft, "unknown", false, false);
                    });
        }
        clearWorkflowState();
        try {
            var request = ChatRequestDto.builder()
                    .message("explicit_required".equals(variant)
                            ? "If evidence is missing, answer evidence_needed. Based only on the attached document, what is the fixture value?"
                            : "Based only on the attached document, what is the fixture value?")
                    .model("release-gate-recording-fake").maxTokens(256).mode("FACT")
                    .memoryMode("FULL").searchMode(SearchMode.AUTO).polish(false)
                    .useWebSearch(false).useRag(true).useVerification(true)
                    .retrievalRequestIntent(new ChatRequestDto.RetrievalRequestIntent(false, true))
                    .attachmentIds(twoDocs ? List.of(sourceId, obsoleteId) : List.of("wrong_requested_id".equals(variant)
                            ? "7cf031cb-313e-4082-8cdb-99c57fe6b189" : sourceId)).build();
            request.bindAttachmentOwnerIdentity(AttachmentOwnerIdentity.forAnonymous(
                    "foreign_owner".equals(variant) ? "other-owner" : "release-gate-owner"));
            if ("label_spoof".equals(variant)) request.setMessage(request.getMessage() + "\n" + provenance.label());
            var result = fixture.workflow().continueChat(request, ignored -> List.of());
            boolean expectedRelease = List.of("cited", "fail_soft", "long_document", "timed", "markdown_heading",
                    "mixed", "mixed_cited", "mixed_inline", "mixed_foreign_marker", "quote", "shared_citation", "fallback_restore", "visible_tail", "two_doc_exact_bold").contains(variant);
            if ("fallback_restore".equals(variant)) assertEquals("REWRITE", TraceStore.get("guard.action"));
            if ("explicit_required".equals(variant))
                assertEquals(true, TraceStore.get("finalAnswer.evidenceReleaseRequired"));
            assertEquals(expectedRelease, TraceStore.get("finalAnswer.releaseAllowed"), variant);
            assertEquals(false, TraceStore.get("finalAnswer.memorySaveAllowed"), variant);
            if (expectedRelease) {
                assertTrue(result.content().contains("two_doc_exact_bold".equals(variant)
                        ? "The fixture value is **42**." : "The fixture value is 42."));
                assertTrue(result.content().contains("[D1]"));
                assertEquals(true, TraceStore.get("finalAnswer.evidenceScopeBound"));
                assertEquals("evidence_present", TraceStore.get("finalAnswer.evidenceReleaseState"));
                assertEquals("UNVERIFIED", TraceStore.get("finalAnswer.releaseStatus"));
                assertFalse(result.content().contains("99% reliability"), variant);
            } else {
                assertFalse(result.content().contains("The fixture value is 42."), variant);
                assertFalse(result.content().contains("The fixture value is 99."), variant);
                assertFalse(result.content().contains("The fixture value is 4.2."), variant);
            }
            if (twoDocs) {
                assertEquals(expectedRelease ? "verification_unknown_release" : "verification_outcome_unknown",
                        TraceStore.get("finalAnswer.releaseReason"), variant);
                assertFalse(result.content().contains("The fixture value is 99."), variant);
                assertFalse(result.content().contains("[D2]"), variant);
                if (!expectedRelease) assertFalse(result.content().contains("The fixture value is **42**."), variant);
            }
            verifyNoInteractions(fixture.learningWriteInterceptor(), fixture.memoryWriteInterceptor());
            if ("timed".equals(variant)) {
                for (String stage : List.of("attachment_parsing", "preparation", "generation", "post_generation", "verification", "finalization"))
                    assertTrue(TraceStore.get("rag.pipeline." + stage + ".latencyMs") instanceof Number, stage);
                assertTrue(((Number) TraceStore.get("rag.pipeline.generation.latencyMs")).longValue() >= 40);
                assertTrue(((Number) TraceStore.get("rag.pipeline.verification.latencyMs")).longValue() >= 60);
                ArgumentCaptor<Map<String, Object>> timings = ArgumentCaptor.forClass(Map.class);
                verify(timingEvents, times(6)).emit(eq(com.example.lms.debug.DebugProbeType.ORCHESTRATION),
                        eq(com.example.lms.debug.DebugEventLevel.INFO), anyString(),
                        eq("chat_stage_duration"), timings.capture(), org.mockito.ArgumentMatchers.isNull());
                assertEquals(java.util.Set.of("attachment_parsing", "preparation", "generation", "post_generation", "verification", "finalization"),
                        timings.getAllValues().stream().map(item -> item.get("stage")).collect(java.util.stream.Collectors.toSet()));
                for (var item : timings.getAllValues()) {
                    assertEquals(java.util.Set.of("stage", "durationMs", "stageExecution"), item.keySet());
                    assertEquals("executed", item.get("stageExecution"));
                }
                verify(fixture.model(), times(1)).chat(anyList());
                verify(fixture.verifier(), times(1)).verifyDetailed(anyString(), nullable(String.class),
                        nullable(String.class), anyString(), anyString(), anyBoolean());
            }
        } finally {
            clearWorkflowState();
        }
    }

    @ParameterizedTest
    @ValueSource(strings = {"ordinary", "ordinary-default-verification", "ordinary-uncited-regeneration",
            "official", "strict", "safe"})
    void ordinaryAutoSearchKeepsTheAnswerWhenTheGuardOnlyHasCandidates(String mode) {
        var fixture = memoryHoldFixture();
        var workflow = fixture.workflow();
        ReflectionTestUtils.setField(workflow, "env", new MockEnvironment());
        ReflectionTestUtils.setField(workflow, "verificationEnabled", true);
        ReflectionTestUtils.setField(workflow, "officialDomainsCsv", "genshin.hoyoverse.com");
        var domains = mock(com.example.lms.service.rag.auth.DomainProfileLoader.class);
        when(domains.isAllowedByProfile(anyString(), eq("official"))).thenReturn(true);
        ReflectionTestUtils.setField(workflow, "promptDomainProfiles", domains);
        ReflectionTestUtils.setField(workflow, "hybridTopK", 2);
        for (String field : List.of("keepNBrief", "keepNStd", "keepNDeep", "keepNUltra"))
            ReflectionTestUtils.setField(workflow, field, 2);
        var plate = mock(com.example.lms.artplate.ArtPlateSpec.class);
        when(plate.webTopK()).thenReturn(2);
        when(plate.webBudgetMs()).thenReturn(2_000);
        var plateGate = mock(com.example.lms.artplate.NineArtPlateGate.class);
        when(plateGate.decide(any())).thenReturn(plate);
        ReflectionTestUtils.setField(workflow, "nineArtPlateGate", plateGate);
        ReflectionTestUtils.setField(workflow, "disambiguationService",
                mock(com.example.lms.service.disambiguation.QueryDisambiguationService.class));
        var preprocessor = (QueryContextPreprocessor) ReflectionTestUtils.getField(workflow, "qcPreprocessor");
        when(preprocessor.inferIntent(anyString())).thenReturn("GENERAL");
        var guard = (EvidenceAwareGuard) ReflectionTestUtils.getField(workflow, "evidenceAwareGuard");
        var realGuard = new EvidenceAwareGuard();
        when(guard.prepareInteractionEvidence(any(), anyList(), any())).thenAnswer(call ->
                realGuard.prepareInteractionEvidence(call.getArgument(0), call.getArgument(1), call.getArgument(2)));
        var decision = mock(EvidenceAwareGuard.GuardDecision.class);
        when(decision.action()).thenReturn(EvidenceAwareGuard.GuardAction.REWRITE);
        when(guard.guardWithEvidence(anyString(), anyList(), anyInt(), any())).thenReturn(decision);
        var composer = mock(com.example.lms.service.rag.EvidenceAnswerComposer.class);
        when(composer.compose(anyString(), anyList(), anyBoolean()))
                .thenReturn("## 검색 결과 요약\n아래 자료의 **스니펫/근거**만 확인했습니다.");
        ReflectionTestUtils.setField(workflow, "evidenceAnswerComposer", composer);
        String draft = "별빛 왕국의 리안은 항로를 개척한 탐험가입니다. 동료들과 지도를 만드는 역할을 맡습니다.";
        boolean regenerate = "ordinary-uncited-regeneration".equals(mode);
        String providerDraft = regenerate ? draft + " [W1]" : draft;
        var backgroundMetadata = dev.langchain4j.model.chat.response.ChatResponseMetadata.builder()
                .modelName("release-gate-background-observed").build();
        when(fixture.model().chat(anyList())).thenReturn(
                ChatResponse.builder().aiMessage(AiMessage.from(providerDraft)).build(),
                ChatResponse.builder().aiMessage(AiMessage.from(draft)).metadata(backgroundMetadata).build());
        var raw = List.of(releaseDoc("https://genshin.hoyoverse.com/archive", "왕국의 산과 옛 왕궁을 소개하는 별빛 왕국 기록입니다."));
        clearWorkflowState();
        try {
            if ("strict".equals(mode) || "safe".equals(mode)) {
                var context = com.example.lms.service.guard.GuardContext.defaultContext();
                context.setHeaderMode(mode);
                context.setPlanId(mode);
                com.example.lms.service.guard.GuardContextHolder.set(context);
            }
            var request = ChatRequestDto.builder().message("별빛왕국에 리안이 뭐냐?")
                    .model("release-gate-recording-fake").maxTokens(256).mode("FACT").memoryMode("FULL")
                    .polish(false).searchMode(SearchMode.AUTO).useWebSearch(true).useRag(false)
                    .executionMode(com.example.lms.domain.enums.ExecutionMode.AUTO)
                    .officialSourcesOnly("official".equals(mode))
                    .retrievalRequestIntent(new ChatRequestDto.RetrievalRequestIntent(true, false))
                    .useVerification("ordinary-default-verification".equals(mode) ? null : Boolean.FALSE).build();
            ChatResult result = workflow.continueChat(request, (ChatWorkflow.WebEvidenceSupplier) ignored -> raw);

            verify(guard).guardWithEvidence(eq(providerDraft), anyList(), eq(2), any());
            assertEquals(mode.startsWith("ordinary"), result.content().contains(draft), result::content);
            if (mode.startsWith("ordinary")) {
                assertTrue(result.content().startsWith("> ⚠️ 주의: 외부 검색 근거가 충분하지 않아 모델의 사전학습 지식"));
                assertEquals("verification_insufficient_parametric_release", TraceStore.get("finalAnswer.releaseReason"));
                assertEquals("UNVERIFIED", TraceStore.get("finalAnswer.releaseStatus"));
                assertFalse(result.content().contains("[W"));
                assertTrue(result.evidenceMetadata().isEmpty());
                assertEquals(regenerate ? "release-gate-background-observed" : "release-gate-recording-fake",
                        result.modelUsed());
                verifyNoInteractions(fixture.verifier());
            }
            assertEquals(false, TraceStore.get("finalAnswer.memorySaveAllowed"));
            verifyNoInteractions(fixture.learningWriteInterceptor(), fixture.memoryWriteInterceptor());
        } finally {
            clearWorkflowState();
        }
    }

    @ParameterizedTest
    @ValueSource(strings = {"Using the numbers in my previous message, calculate the amount including tax.",
            "Could you calculate the amount including tax using the numbers in my previous message?",
            "Using the figures in my previous message please calculate the total including tax.",
            "What did I just say? Calculate the total including tax using those numbers.",
            "이전 메시지에서 내가 보낸 금액에 세율을 적용해 합계를 계산해 주세요."})
    void calculationUsingPriorValuesDoesNotReturnAHistoryCopy(String query) {
        String facts = "Invoice net amount is 13847 KRW and the tax rate is 17 percent.";
        String recentHistory = "User: " + facts;
        assertNull(ChatWorkflow.composeRecentHistoryFallback(query, recentHistory),
                "a prior-value calculation must reach generation");
        for (String recall : List.of("What did I just say?",
                "What did I just say: calculate the tax or round it?",
                "In my previous message, did I ask you to calculate the tax?",
                "내가 직전 메시지에서 \"계산해 주세요\"라고 했는지 알려줘.")) {
            assertTrue(ChatWorkflow.composeRecentHistoryFallback(recall, recentHistory).contains(facts), recall);
        }
    }

    @Test
    void askingForThePriorAnswersSourceDoesNotCopyTheUsersQuestion() {
        String priorQuestion = "Spring Boot 3.3 라인의 최신 패치 버전은?";
        String history = "User: " + priorQuestion;
        String sourceFollowUp = "방금 답변의 버전과 그 근거를 한 문장으로 다시 설명해 줘. "
                + "방금 참고한 원문 링크도 같이 적어 줘. 같은 질문이니 이미 확인한 근거를 활용해 줘.";

        assertNull(ChatWorkflow.composeRecentHistoryFallback(sourceFollowUp, history));
        assertTrue(ChatWorkflow.composeRecentHistoryFallback("방금 내가 보낸 질문을 그대로 다시 말해줘.", history)
                .contains(priorQuestion));
    }

    @Test
    void attributedFollowupSkipsHistoryCopyAndPreservesReportedRecall() {
        String history = "User: PostgreSQL 19 정식 출시 날짜와 REPACK CONCURRENTLY를 공식 발표에서 확인해 주세요.";
        assertNull(ChatWorkflow.composeRecentHistoryFallback(
                "방금 확인한 같은 PostgreSQL 공식 발표를 근거로 REPACK의 일반 실행과 CONCURRENTLY 실행의 차이만 더 설명하고 그 출처를 다시 인용해 주세요.",
                history));
        assertNull(ChatWorkflow.composeRecentHistoryFallback(
                "What did I just say? Please cite the official documentation.", history));
        for (String recall : List.of("방금 내가 보낸 질문을 그대로 다시 말해줘.",
                "내가 직전 메시지에서 \"공식 출처를 인용해 주세요\"라고 했는지 알려줘.",
                "In my last message, did I say: Please cite the official documentation?",
                "In my last message, did I say—please cite the official documentation?",
                "In my last message, did I say：Please cite the official documentation?")) {
            assertNotNull(ChatWorkflow.composeRecentHistoryFallback(recall, history), recall);
        }
    }

    private static final String PRIOR_KAFKA_QUESTION = "붕괴 스타레일에서 카프카가 누구야?";
    private static final String PRIOR_KAFKA_ANSWER = "카프카는 스텔라론 헌터 소속이야.";
    private static final String KAFKA_HISTORY = "User: " + PRIOR_KAFKA_QUESTION + "\nAssistant: " + PRIOR_KAFKA_ANSWER;

    @Test
    void inventedEntityLookupDoesNotRecallUnrelatedHistory() {
        String lookup = "이전에 출시한 별빛노바사의 첫 제품을 한 문장으로 말해 줘.";
        org.junit.jupiter.api.Assertions.assertAll(
                () -> assertNull(ChatWorkflow.composeRecentHistoryFallback(lookup, KAFKA_HISTORY)),
                () -> {
                    try {
                        ChatResult result = continueWithKafkaHistory(lookup);
                        assertNull(TraceStore.get("chat.historyFallback.shortCircuit"));
                        assertFalse("history:fallback:recent".equals(result.modelUsed()));
                        assertFalse(result.content().contains("카프카"));
                    } finally {
                        clearWorkflowState();
                    }
                });
    }

    @Test
    void oneLineAnswerFormatDoesNotRequestRecentHistoryRecall() {
        String history = "User: 포트는 19950, 타임아웃은 30초로 두고 초안을 적어줘.\n"
                + "User: 포트는 28410으로 정정하고 타임아웃도 12초로 고쳐야 해.";
        assertNull(ChatWorkflow.composeRecentHistoryFallback(
                "좋아, 그럼 방금 정정한 포트 28410이랑 타임아웃 12초로 헬스체크 명령 예시 한 줄만 다시 써 줘.",
                history));
        assertNull(ChatWorkflow.composeRecentHistoryFallback(
                "방금 정정한 값으로 헬스체크 명령을 1줄만 다시 써 줘.", history));
        assertTrue(ChatWorkflow.composeRecentHistoryFallback(
                "방금 내가 보낸 질문을 그대로 다시 말해줘.", history).contains("28410"));
    }

    @Test
    void quotedCurrentPhraseAfterCancellationDoesNotRecallStoppedRequest() {
        String stoppedRequest = "긴 글 테스트용으로 20단계 체크리스트를 번호를 매겨서 아주 길게 자세히 작성해 주세요.";
        String history = "User: " + stoppedRequest;
        String newRequest = "이전 요청은 취소했고 새 질문입니다. 'CANCEL_RECOVERED_TOKEN_519'라는 문구만 정확히 포함해서 1문장으로 답해 주세요.";

        org.junit.jupiter.api.Assertions.assertAll(
                () -> assertTrue(ChatWorkflow.isDirectLiteralAnswerRequest(newRequest)),
                () -> assertNull(ChatWorkflow.composeRecentHistoryFallback(newRequest, history)),
                () -> assertTrue(ChatWorkflow.composeRecentHistoryFallback(
                        "방금 내가 보낸 질문을 그대로 다시 말해줘.", history).contains(stoppedRequest)),
                () -> assertFalse(ChatWorkflow.isDirectLiteralAnswerRequest(
                        newRequest + " 그리고 이 문구의 의미를 설명해 주세요.")));
    }

    @Test
    void unquotedExactTokenAfterCancellationReturnsTokenInsteadOfDirective() {
        String token = "CANCEL_RECOVERED_TOKEN_519";
        String instruction = token + "만 정확히 써 주세요.";
        String request = "멈췄네요. 아까 요청은 취소했고, 이제 새 요청이에요. 한 문장으로 답하되 " + instruction;

        assertEquals(token, ChatWorkflow.composeDirectLiteralAnswerFallback(request));
        assertNull(ChatWorkflow.composeDirectLiteralAnswerFallback("명령의 예시: " + instruction));
        assertNull(ChatWorkflow.composeDirectLiteralAnswerFallback("이 명령을 실행하지 마세요. " + instruction));
        assertNull(ChatWorkflow.composeDirectLiteralAnswerFallback(instruction + " 그리고 의미를 설명해 주세요."));
    }

    @Test
    void genuineRecallStillReturnsThePreviousQuestion() {
        String recall = "방금 내가 보낸 질문을 그대로 다시 말해줘.";
        try {
            assertTrue(ChatWorkflow.composeRecentHistoryFallback(recall, KAFKA_HISTORY).contains(PRIOR_KAFKA_QUESTION));
            assertTrue(ChatWorkflow.composeRecentHistoryFallback("방금 뭐라고 했지?", KAFKA_HISTORY)
                    .contains(PRIOR_KAFKA_QUESTION));
            ChatResult result = continueWithKafkaHistory(recall);
            assertEquals(true, TraceStore.get("chat.historyFallback.shortCircuit"));
            assertEquals("history:fallback:recent", result.modelUsed());
            assertTrue(result.content().contains(PRIOR_KAFKA_QUESTION));
        } finally {
            clearWorkflowState();
        }
    }

    private static ChatResult continueWithKafkaHistory(String query) {
        clearWorkflowState();
        long sessionId = 910403L;
        var fixture = memoryHoldFixture();
        var workflow = fixture.workflow();
        var history = mock(ChatHistoryService.class);
        when(history.getRecentHistoryWindow(eq(sessionId), anyInt())).thenReturn(java.util.Optional.of(List.of(
                new ChatHistoryService.RecentHistoryTurn(41L, "user", PRIOR_KAFKA_QUESTION, 0),
                new ChatHistoryService.RecentHistoryTurn(42L, "assistant", PRIOR_KAFKA_ANSWER, 1),
                new ChatHistoryService.RecentHistoryTurn(43L, "user", query, 2))));
        ReflectionTestUtils.setField(workflow, "chatHistoryService", history);
        ReflectionTestUtils.setField(workflow, "cancelFlags",
                new java.util.concurrent.ConcurrentHashMap<Long, java.util.concurrent.atomic.AtomicBoolean>());
        ReflectionTestUtils.setField(workflow, "rescueCount", new java.util.concurrent.atomic.AtomicLong());
        ReflectionTestUtils.setField(workflow, "env", new MockEnvironment());
        var plateGate = mock(com.example.lms.artplate.NineArtPlateGate.class);
        when(plateGate.decide(any())).thenReturn(mock(com.example.lms.artplate.ArtPlateSpec.class));
        ReflectionTestUtils.setField(workflow, "nineArtPlateGate", plateGate);
        ReflectionTestUtils.setField(workflow, "disambiguationService",
                mock(com.example.lms.service.disambiguation.QueryDisambiguationService.class));
        var registry = new com.example.lms.service.chat.ChatRunRegistry();
        ReflectionTestUtils.setField(registry, "replayCapacity", 16);
        var run = registry.beginOrJoin(sessionId).context();
        assertTrue(run.bindPersistedUserMessage(43L));
        var request = ChatRequestDto.builder().sessionId(sessionId).message(query)
                .model("release-gate-recording-fake").maxTokens(256).mode("FACT").memoryMode("FULL")
                .polish(false).searchMode(SearchMode.OFF).useWebSearch(false).useRag(false)
                .useVerification(false).build();
        try (var ignored = com.example.lms.service.chat.ChatRunExecutionContext.bind(run)) {
            return workflow.continueChat(request, (ChatWorkflow.WebEvidenceSupplier) hints -> List.of());
        }
    }

    private static MemoryHoldFixture memoryHoldFixture() {
        ChatModel model = mock(ChatModel.class);
        when(model.chat(anyList())).thenReturn(ChatResponse.builder()
                .aiMessage(AiMessage.from("unsupported draft"))
                .build());

        ModelRouter modelRouter = mock(ModelRouter.class);
        when(modelRouter.route(
                anyString(), nullable(String.class), anyString(), anyInt(), anyString()))
                .thenReturn(model);
        when(modelRouter.routeMain(
                anyString(), nullable(String.class), nullable(String.class), anyInt(),
                nullable(String.class), anyString(), anyBoolean()))
                .thenReturn(model);
        when(modelRouter.resolveModelName(model)).thenReturn("release-gate-recording-fake");

        SubjectResolver subjectResolver = mock(SubjectResolver.class);
        when(subjectResolver.analyze(anyString(), anyList(), any())).thenReturn(
                SubjectAnalysis.builder().category(SubjectCategory.GENERAL).build());
        UniversalDomainDetector domainDetector = mock(UniversalDomainDetector.class);
        when(domainDetector.detect(anyString(), any())).thenReturn("GENERAL");
        QueryContextPreprocessor preprocessor = mock(QueryContextPreprocessor.class);
        when(preprocessor.getInteractionRules(anyString())).thenReturn(Map.of());

        AttachmentService attachmentService = mock(AttachmentService.class);
        when(attachmentService.asDocumentsForSession(
                anyList(),
                nullable(String.class),
                org.mockito.ArgumentMatchers.eq(
                        AttachmentOwnerIdentity.forAnonymous("release-gate-owner")),
                anyString()))
                .thenReturn(List.of(Document.from("trusted local verification context")));

        RagEvidenceAttributionService attribution = mock(RagEvidenceAttributionService.class);
        when(attribution.promoteForPromptDetailed(
                anyString(), nullable(List.class), nullable(List.class), anyList(), any(), anyBoolean()))
                .thenReturn(RagEvidenceAttributionService.PromotionResult.unavailable());

        FactVerifierService verifier = mock(FactVerifierService.class);
        when(verifier.verifyDetailed(
                anyString(), nullable(String.class), nullable(String.class),
                anyString(), anyString(), anyBoolean()))
                .thenReturn(new FactVerifierService.DetailedVerificationResult(
                        "verified draft", "pass", true, true));

        LearningWriteInterceptor learningWriter = mock(LearningWriteInterceptor.class);
        MemoryWriteInterceptor memoryWriter = mock(MemoryWriteInterceptor.class);
        ChatWorkflow workflow = mock(ChatWorkflow.class, CALLS_REAL_METHODS);
        ReflectionTestUtils.setField(workflow, "interactionPolicyMode", "off");
        ReflectionTestUtils.setField(workflow, "promptContextRefinerEnabled", false);
        ReflectionTestUtils.setField(workflow, "queryDomainClassifier", new QueryDomainClassifier());
        ReflectionTestUtils.setField(workflow, "guardProfileProps", new GuardProfileProps());
        ReflectionTestUtils.setField(workflow, "subjectResolver", subjectResolver);
        ReflectionTestUtils.setField(workflow, "domainDetector", domainDetector);
        ReflectionTestUtils.setField(workflow, "domainStrategyFactory", new DomainStrategyFactory());
        ReflectionTestUtils.setField(workflow, "verbosityDetector", new VerbosityDetector());
        ReflectionTestUtils.setField(workflow, "sectionSpecGenerator", new SectionSpecGenerator());
        ReflectionTestUtils.setField(workflow, "qcPreprocessor", preprocessor);
        ReflectionTestUtils.setField(workflow, "evidenceAwareGuard", mock(EvidenceAwareGuard.class));
        ReflectionTestUtils.setField(workflow, "promptBuilder", new StandardPromptBuilder());
        ReflectionTestUtils.setField(workflow, "modelRouter", modelRouter);
        ReflectionTestUtils.setField(workflow, "lengthVerifier",
                mock(com.example.lms.service.answer.LengthVerifierService.class));
        ReflectionTestUtils.setField(workflow, "answerExpander",
                mock(com.example.lms.service.answer.AnswerExpanderService.class));
        ReflectionTestUtils.setField(workflow, "verifier", verifier);
        ReflectionTestUtils.setField(workflow, "attachmentService", attachmentService);
        ReflectionTestUtils.setField(workflow, "memoryHandler", mock(MemoryHandler.class));
        ReflectionTestUtils.setField(workflow, "ragEvidenceAttributionService", attribution);
        ReflectionTestUtils.setField(workflow, "learningWriteInterceptor", learningWriter);
        ReflectionTestUtils.setField(workflow, "memoryWriteInterceptor", memoryWriter);
        ReflectionTestUtils.setField(workflow, "understandAndMemorizeInterceptor", mock(UnderstandAndMemorizeInterceptor.class));
        ReflectionTestUtils.setField(workflow, "finalAnswerPostProcessor",
                new FinalAnswerPostProcessor(new OutputSanitizer()));
        ReflectionTestUtils.setField(workflow, "chatUsageLedger", new ChatUsageLedger());
        ReflectionTestUtils.setField(workflow, "llmProvider", "local");
        ReflectionTestUtils.setField(workflow, "defaultModel", "release-gate-recording-fake");
        ReflectionTestUtils.setField(workflow, "llmTimeoutSeconds", 2);
        ReflectionTestUtils.setField(workflow, "requestedModelTimeoutSeconds", 2);
        ReflectionTestUtils.setField(workflow, "llmMaxAttempts", 0);
        ReflectionTestUtils.setField(workflow, "llmBackoffMs", 0L);
        ReflectionTestUtils.setField(workflow, "llmRetryMaxTotalMs", 5_000L);
        ReflectionTestUtils.setField(workflow, "llmFastBailoutMinTimeoutHitsWithEvidence", 10);
        ReflectionTestUtils.setField(workflow, "openAiFallbackToCompletions", false);
        ReflectionTestUtils.setField(workflow, "openAiFallbackToResponses", false);

        return new MemoryHoldFixture(
                workflow,
                modelRouter,
                model,
                verifier,
                attachmentService,
                attribution,
                learningWriter,
                memoryWriter);
    }

    @ParameterizedTest
    @org.junit.jupiter.params.provider.CsvSource({"true,false,false", "false,false,false", "false,true,false",
            "true,true,true", "false,true,true"})
    void weakCoverageKeepsStrictRepairAndRecoversOrdinaryDefinitions(boolean approved, boolean ordinary,
            boolean currentFeatures) {
        MemoryHoldFixture fixture = memoryHoldFixture();
        ReflectionTestUtils.setField(fixture.workflow(), "env", new org.springframework.mock.env.MockEnvironment());
        ReflectionTestUtils.setField(fixture.workflow(), "verificationEnabled", true);
        ReflectionTestUtils.setField(fixture.workflow(), "hybridTopK", 2);
        for (String field : List.of("keepNBrief", "keepNStd", "keepNDeep", "keepNUltra"))
            ReflectionTestUtils.setField(fixture.workflow(), field, 2);
        var plate = mock(com.example.lms.artplate.ArtPlateSpec.class);
        when(plate.webTopK()).thenReturn(2);
        when(plate.webBudgetMs()).thenReturn(2_000);
        var plateGate = mock(com.example.lms.artplate.NineArtPlateGate.class);
        when(plateGate.decide(any())).thenReturn(plate);
        ReflectionTestUtils.setField(fixture.workflow(), "nineArtPlateGate", plateGate);
        ReflectionTestUtils.setField(fixture.workflow(), "rescueCount", new java.util.concurrent.atomic.AtomicLong());
        ReflectionTestUtils.setField(fixture.workflow(), "disambiguationService",
                mock(com.example.lms.service.disambiguation.QueryDisambiguationService.class));
        var preprocessor = (QueryContextPreprocessor) ReflectionTestUtils.getField(fixture.workflow(), "qcPreprocessor");
        when(preprocessor.inferIntent(anyString())).thenReturn("GENERAL");
        var guard = (EvidenceAwareGuard) ReflectionTestUtils.getField(fixture.workflow(), "evidenceAwareGuard");
        var coverage = new EvidenceAwareGuard();
        ReflectionTestUtils.setField(coverage, "degradeWeakDraftInsteadOfEscalate", true);
        ReflectionTestUtils.setField(coverage, "degradeWeakDraftMinEvidenceQuality", 0.75);
        String draft = "There are a few important points.";
        var composer = mock(com.example.lms.service.rag.EvidenceAnswerComposer.class);
        ReflectionTestUtils.setField(fixture.workflow(), "evidenceAnswerComposer", composer);
        when(guard.prepareInteractionEvidence(any(), anyList(), any())).thenAnswer(invocation ->
                coverage.prepareInteractionEvidence(invocation.getArgument(0), invocation.getArgument(1),
                        invocation.getArgument(2)));
        var guardDecision = mock(EvidenceAwareGuard.GuardDecision.class);
        when(guardDecision.action()).thenReturn(EvidenceAwareGuard.GuardAction.REWRITE);
        when(guard.guardWithEvidence(anyString(), anyList(), anyInt(), any())).thenReturn(guardDecision);
        String first = currentFeatures ? "Orion Editor 4.2 marks Smart Merge as Preview."
                : "The inventory handbook says equipment can be reused after inspection.";
        String second = currentFeatures ? "Orion Editor 4.2 marks Batch Import as Production Ready."
                : "The maintenance handbook says broken controls must be repaired before use.";
        var evidence = List.of(evidence("W1", "WEB", "https://example.org/inventory", null),
                evidence("W2", "WEB", "https://example.org/maintenance", null));
        var rawWeb = List.of(
                dev.langchain4j.rag.content.Content.from(dev.langchain4j.data.segment.TextSegment.from(first, dev.langchain4j.data.document.Metadata.from(Map.of(
                        "url", evidence.get(0).source(), "kind", "WEB")))),
                dev.langchain4j.rag.content.Content.from(dev.langchain4j.data.segment.TextSegment.from(second, dev.langchain4j.data.document.Metadata.from(Map.of(
                        "url", evidence.get(1).source(), "kind", "WEB")))));
        String corrected = first + " [W1](https://example.org/inventory)\n"
                + second + " [W2](https://example.org/maintenance)";
        String query = currentFeatures ? "오리온 에디터의 최근 기능 중 우선순위별로 괜찮은 기능이 무엇인가요?"
                : ordinary ? "원신에서 스커크가 뭐냐" : "How should equipment be reused and repaired?";
        String background = "스커크는 원신에 등장하는 검사이자 타르탈리아의 스승입니다.";
        var coverageResult = coverage.ensureCoverage(draft, List.of(
                new EvidenceAwareGuard.EvidenceDoc("https://news.naver.com/example", "Inventory handbook", first),
                new EvidenceAwareGuard.EvidenceDoc("https://example.org/maintenance", "Maintenance handbook", second)),
                null, null, 2, true);
        assertTrue(coverageResult.weakDraftDeferred());
        when(guard.ensureCoverage(anyString(), anyList(), any(), any(), eq(2), eq(true)))
                .thenReturn(coverageResult);
        when(fixture.model().chat(anyList())).thenReturn(
                ChatResponse.builder().aiMessage(AiMessage.from(draft)).build(),
                ChatResponse.builder().aiMessage(AiMessage.from(background)).build());
        when(fixture.attribution().promoteForPromptDetailed(anyString(), nullable(List.class),
                nullable(List.class), anyList(), any(), anyBoolean()))
                .thenReturn(promoted(evidence, 2, 2, 0, 0, 0, 0));
        when(fixture.attribution().appendFinalEvidenceAppendix(anyString(), anyList()))
                .thenAnswer(invocation -> invocation.getArgument(0));
        when(fixture.verifier().verifyDetailed(anyString(), anyString(), eq(""), eq(draft),
                anyString(), anyBoolean(), anyMap(), eq(false), eq(false)))
                .thenReturn(ordinary && !currentFeatures
                        ? new FactVerifierService.DetailedVerificationResult(draft, "unknown", false, false, true)
                        : new FactVerifierService.DetailedVerificationResult(corrected,
                                "corrected", true, true, false, false, approved));

        clearWorkflowState();
        try {
            var request = ChatRequestDto.builder().message(query).model("release-gate-recording-fake")
                    .maxTokens(256).mode("FACT").memoryMode("FULL").polish(false)
                    .executionMode(com.example.lms.domain.enums.ExecutionMode.AUTO)
                    .searchMode(SearchMode.AUTO).useWebSearch(true).useRag(false)
                    .retrievalRequestIntent(new ChatRequestDto.RetrievalRequestIntent(true, false))
                    .useVerification(ordinary ? null : Boolean.TRUE).build();
            ChatResult result = fixture.workflow().continueChat(request,
                    (ChatWorkflow.WebEvidenceSupplier) ignored -> rawWeb);

            verify(guard).guardWithEvidence(eq(draft), anyList(), eq(2), any());
            if (ordinary && !currentFeatures) {
                assertTrue(result.content().contains(background));
                assertTrue(result.content().startsWith("> ⚠️ 주의: 외부 검색 근거가 충분하지 않아 모델의 사전학습 지식"));
                assertEquals("verification_insufficient_parametric_release", TraceStore.get("finalAnswer.releaseReason"));
                assertTrue(result.evidenceMetadata().isEmpty());
                assertEquals("UNVERIFIED", TraceStore.get("finalAnswer.releaseStatus"));
                verifyNoInteractions(fixture.verifier(), fixture.learningWriteInterceptor(), fixture.memoryWriteInterceptor());
                return;
            }
            verify(fixture.verifier()).verifyDetailed(anyString(), anyString(), eq(""), eq(draft),
                    anyString(), anyBoolean(), anyMap(), eq(false), eq(false));
            verifyNoInteractions(composer);
            assertEquals(approved, result.content().contains(first));
            assertEquals(approved, result.content().contains(second));
            assertEquals(approved ? "verified" : "withheld", TraceStore.get("guard.coverage.recoveryOutcome"));
            if (currentFeatures) {
                assertFalse(result.content().contains(background));
                assertEquals(approved, result.evidenceMetadata().stream()
                        .anyMatch(item -> evidence.get(0).source().equals(item.source())));
            }
            verifyNoInteractions(fixture.learningWriteInterceptor(), fixture.memoryWriteInterceptor());
        } finally {
            clearWorkflowState();
        }
    }

    @ParameterizedTest
    @org.junit.jupiter.params.provider.CsvSource({"pass,false,false", "corrected,false,false",
            "insufficient,false,false", "rejected,false,false", "unknown,false,false",
            "pass,true,false", "pass,false,true"})
    void sourceSupportedComparisonMustReachSoleVerifierWithItsOwnVerdict(
            String subsetStatus, boolean blankDraft, boolean middleBody) {
        MemoryHoldFixture fixture = memoryHoldFixture();
        ReflectionTestUtils.setField(fixture.workflow(), "hybridTopK", 2);
        for (String field : List.of("keepNBrief", "keepNStd", "keepNDeep", "keepNUltra"))
            ReflectionTestUtils.setField(fixture.workflow(), field, 2);
        var plate = mock(com.example.lms.artplate.ArtPlateSpec.class);
        when(plate.webTopK()).thenReturn(2);
        when(plate.webBudgetMs()).thenReturn(2_000);
        var plateGate = mock(com.example.lms.artplate.NineArtPlateGate.class);
        when(plateGate.decide(any())).thenReturn(plate);
        ReflectionTestUtils.setField(fixture.workflow(), "nineArtPlateGate", plateGate);
        ReflectionTestUtils.setField(fixture.workflow(), "rescueCount", new java.util.concurrent.atomic.AtomicLong());
        var composer = mock(com.example.lms.service.rag.EvidenceAnswerComposer.class);
        when(composer.compose(anyString(), anyList(), anyBoolean()))
                .thenThrow(new IllegalStateException("synthetic composer unavailable"));
        ReflectionTestUtils.setField(fixture.workflow(), "evidenceAnswerComposer", composer);
        var guard = (EvidenceAwareGuard) ReflectionTestUtils.getField(fixture.workflow(), "evidenceAwareGuard");
        when(guard.degradeToEvidenceList(anyList()))
                .thenThrow(new IllegalStateException("synthetic degradation unavailable"));
        String query = "원신에서 루미단이 쎄냐?하늘꽃이 쎄냐?";
        String originalDraft = blankDraft ? " " : "정보 없음: 루미단이 항상 더 강하다는 주장을 확인할 수 없습니다.";
        String left = "루미단은 원신 버전 9.9에서 기본 무기와 단독 파티 조건의 근접 공격을 사용한다.";
        String right = "하늘꽃은 원신 버전 9.9에서 기본 무기와 단독 파티 조건의 원거리 공격을 사용한다.";
        var rawWeb = List.of(
                dev.langchain4j.rag.content.Content.from(dev.langchain4j.data.segment.TextSegment.from(
                        middleBody ? "Left navigation. ".repeat(210) + "\n" + left + "\n" + "Left footer. ".repeat(260) : left,
                        dev.langchain4j.data.document.Metadata.from(Map.of("url", "https://example.org/left", "kind", "WEB")))),
                dev.langchain4j.rag.content.Content.from(dev.langchain4j.data.segment.TextSegment.from(
                        middleBody ? "Right menu. ".repeat(260) + "\n" + right + "\n" + "Right footer. ".repeat(260) : right,
                        dev.langchain4j.data.document.Metadata.from(Map.of("url", "https://example.org/right", "kind", "WEB")))));
        var evidence = List.of(evidence("W1", "WEB", "https://example.org/left", null),
                evidence("W2", "WEB", "https://example.org/right", null));
        String supported = com.example.lms.service.rag.EvidenceAnswerComposer
                .supportedDescriptionExcerpt(query, rawWeb, evidence).orElseThrow().content();
        when(fixture.model().chat(anyList())).thenReturn(ChatResponse.builder()
                .aiMessage(AiMessage.from(originalDraft)).build());
        ReflectionTestUtils.setField(fixture.workflow(), "disambiguationService",
                mock(com.example.lms.service.disambiguation.QueryDisambiguationService.class));
        var preprocessor = (QueryContextPreprocessor) ReflectionTestUtils.getField(fixture.workflow(), "qcPreprocessor");
        when(preprocessor.inferIntent(anyString())).thenReturn("GENERAL");
        when(fixture.attribution().promoteForPromptDetailed(anyString(), nullable(List.class),
                nullable(List.class), anyList(), any(), anyBoolean()))
                .thenReturn(promoted(evidence, 2, 2, 0, 0, 0, 0));
        when(fixture.attribution().appendFinalEvidenceAppendix(anyString(), anyList()))
                .thenAnswer(invocation -> invocation.getArgument(0));
        when(fixture.verifier().verifyDetailed(anyString(), nullable(String.class), nullable(String.class),
                anyString(), anyString(), anyBoolean())).thenAnswer(invocation -> {
            String answer = invocation.getArgument(3);
            if ("corrected".equals(subsetStatus)) answer = answer.replace(
                    "> " + left + "\n\n[W1](https://example.org/left)\n", "");
            return new FactVerifierService.DetailedVerificationResult(answer, subsetStatus,
                    !"unknown".equals(subsetStatus), "pass".equals(subsetStatus) || "corrected".equals(subsetStatus), false);
        });
        clearWorkflowState();
        try {
            var request = ChatRequestDto.builder().message(query).model("release-gate-recording-fake")
                    .maxTokens(256).mode("FACT").memoryMode("FULL").polish(false)
                    .searchMode(SearchMode.AUTO).useWebSearch(true).useRag(false)
                    .retrievalRequestIntent(new ChatRequestDto.RetrievalRequestIntent(true, false))
                    .useVerification(true).build();
            ChatResult result = fixture.workflow().continueChat(request,
                    (ChatWorkflow.WebEvidenceSupplier) ignored -> rawWeb);
            if (blankDraft) {
                // Blank model output is rejected at the generation boundary before final verification.
                verify(fixture.verifier(), never()).verifyDetailed(anyString(), nullable(String.class),
                        nullable(String.class), anyString(), anyString(), anyBoolean());
                assertFalse(result.content().isBlank());
                assertFalse(result.content().contains("항상 더 강"));
                verifyNoInteractions(fixture.learningWriteInterceptor(), fixture.memoryWriteInterceptor());
                assertEquals(com.example.lms.service.verification.FactVerificationStatus.INSUFFICIENT,
                        new com.example.lms.service.verification.FactStatusClassifier(null)
                                .classify(query, left + right, originalDraft, "synthetic"));
                return;
            }
            ArgumentCaptor<String> candidate = ArgumentCaptor.forClass(String.class);
            ArgumentCaptor<String> verifierContext = ArgumentCaptor.forClass(String.class);
            verify(fixture.verifier(), times(1)).verifyDetailed(anyString(), verifierContext.capture(),
                    nullable(String.class), candidate.capture(), anyString(), anyBoolean());
            assertEquals(supported, candidate.getValue(), "supported features must be verified separately from the unsupported winner");
            if (!blankDraft) assertFalse(candidate.getValue().contains(originalDraft));
            assertTrue(verifierContext.getValue().contains(left));
            assertTrue(verifierContext.getValue().contains(right));
            assertTrue(verifierContext.getValue().contains("https://example.org/left"));
            assertTrue(verifierContext.getValue().contains("https://example.org/right"));
            assertTrue(verifierContext.getValue().length() <= 8_000);
            assertFalse(verifierContext.getValue().contains("정보 없음"));
            assertFalse(verifierContext.getValue().contains("우열은 확인되지"));
            assertEquals("heuristic_insufficient", TraceStore.get("finalAnswer.originalDraftStatus"));
            assertEquals(false, TraceStore.get("finalAnswer.memorySaveAllowed"));
            verifyNoInteractions(fixture.learningWriteInterceptor(), fixture.memoryWriteInterceptor());
            if ("pass".equals(subsetStatus)) {
                assertTrue(result.content().contains(left)); assertTrue(result.content().contains(right));
                assertTrue(result.content().contains("[W1](https://example.org/left)"));
                assertTrue(result.content().contains("[W2](https://example.org/right)"));
                assertTrue(result.content().contains("9.9"));
            } else if ("corrected".equals(subsetStatus)) {
                assertFalse(result.content().contains(left), "final verifier correction must not be undone by prior-fallback restoration");
                assertTrue(result.content().contains(right));
                assertEquals(List.of("W2"), result.evidenceMetadata().stream().map(RagEvidenceMetadata::marker).toList());
            } else if ("unknown".equals(subsetStatus)) {
                assertEquals(true, TraceStore.get("finalAnswer.releaseAllowed"));
                assertEquals("verification_unknown_release", TraceStore.get("finalAnswer.releaseReason"));
                assertTrue(result.content().contains(left)); assertTrue(result.content().contains(right));
                assertFalse(result.content().contains(originalDraft));
            } else if ("insufficient".equals(subsetStatus)) {
                assertEquals(true, TraceStore.get("finalAnswer.releaseAllowed"));
                assertEquals("insufficient", TraceStore.get("finalAnswer.verificationStatus"));
                assertEquals("verification_insufficient_excerpt", TraceStore.get("finalAnswer.releaseReason"));
                assertTrue(result.content().contains(left)); assertTrue(result.content().contains(right));
                assertEquals(List.of("W1", "W2"), result.evidenceMetadata().stream().map(RagEvidenceMetadata::marker).toList());
                assertFalse(result.content().contains(originalDraft));
            } else {
                assertEquals(false, TraceStore.get("finalAnswer.releaseAllowed"));
                assertFalse(result.content().contains(left)); assertFalse(result.content().contains(right));
                assertFalse(String.valueOf(TraceStore.get("finalAnswer.releaseReason")).startsWith("verification_unavailable"));
            }
        } finally { clearWorkflowState(); }
    }

    @Test
    void selfAskBackgroundRequiresAnIsolatedConcept() {
        assertTrue(ChatWorkflow.isStandaloneConceptQuestion("What is a Bloom filter and when is it useful?"));
        assertTrue(ChatWorkflow.isStandaloneConceptQuestion("What is an iterator and how does it work?"));
        assertFalse(ChatWorkflow.isStandaloneConceptQuestion("What is it?"));
        assertTrue(ChatWorkflow.isStandaloneConceptQuestion("데이터를 넣는 속도가 꺼내는 속도보다 빠를 때 중간 대기 공간이 어떤 역할을 하는지 설명해 줘."));
        assertTrue(ChatWorkflow.isStandaloneConceptQuestion("먼저 들어온 일을 먼저 처리하는 줄과 마지막에 넣은 걸 먼저 꺼내는 더미는 어떻게 달라?"));
        assertFalse(ChatWorkflow.isStandaloneConceptQuestion("버퍼의 개념과 우리 팀 서비스의 실제 대기열 크기를 설명해 줘."));
        assertFalse(ChatWorkflow.isStandaloneConceptQuestion("현재 최신 버전의 공개 날짜를 설명해 줘."));
        assertFalse(ChatWorkflow.isStandaloneConceptQuestion("Explain the quarterly sales of Acme."));
    }

    @ParameterizedTest
    @ValueSource(strings = {"automatic-plan", "automatic-plan-optional-vector", "explicit-plan", "strict-guard", "contradiction",
            "self-ask-partial-strict-guard", "self-ask-partial-unbound", "blank-self-ask", "self-ask-conflict",
            "self-ask", "self-ask-blank", "self-ask-contradiction", "self-ask-strict-guard", "self-ask-explicit-verification",
            "blank-auto", "blank-forced", "blank-forced-explicit-verification", "blank-forced-contradiction",
            "blank-forced-fact", "blank-forced-strict-guard", "blank-forced-verifier-block"})
    void ordinarySearchRecoversBackgroundOrAnIndependentlyBoundExcerpt(String variant) {
        MemoryHoldFixture fixture = memoryHoldFixture();
        ChatWorkflow workflow = fixture.workflow();
        ReflectionTestUtils.setField(workflow, "env", new MockEnvironment());
        ReflectionTestUtils.setField(workflow, "verificationEnabled", true);
        ReflectionTestUtils.setField(workflow, "hybridTopK", 2);
        for (String field : List.of("keepNBrief", "keepNStd", "keepNDeep", "keepNUltra")) {
            ReflectionTestUtils.setField(workflow, field, 2);
        }
        var rag = mock(com.example.lms.service.rag.LangChainRAGService.class);
        var vector = mock(dev.langchain4j.rag.content.retriever.ContentRetriever.class);
        when(rag.asContentRetriever(nullable(String.class))).thenReturn(vector);
        when(vector.retrieve(any())).thenReturn(List.of());
        ReflectionTestUtils.setField(workflow, "ragSvc", rag);
        ReflectionTestUtils.setField(workflow, "rescueCount", new java.util.concurrent.atomic.AtomicLong());
        ReflectionTestUtils.setField(workflow, "disambiguationService",
                mock(com.example.lms.service.disambiguation.QueryDisambiguationService.class));
        var plate = mock(com.example.lms.artplate.ArtPlateSpec.class);
        when(plate.webTopK()).thenReturn(2);
        when(plate.webBudgetMs()).thenReturn(2_000);
        var plateGate = mock(com.example.lms.artplate.NineArtPlateGate.class);
        when(plateGate.decide(any())).thenReturn(plate);
        ReflectionTestUtils.setField(workflow, "nineArtPlateGate", plateGate);
        ReflectionTestUtils.setField(workflow, "planHintApplier", new com.example.lms.plan.PlanHintApplier(
                new org.springframework.core.io.DefaultResourceLoader()));
        var preprocessor = (QueryContextPreprocessor) ReflectionTestUtils.getField(workflow, "qcPreprocessor");
        when(preprocessor.inferIntent(anyString())).thenReturn("GENERAL");

        boolean optionalVector = "automatic-plan-optional-vector".equals(variant);
        boolean additionalSearch = variant.contains("self-ask");
        boolean blankAnswer = variant.startsWith("blank-");
        String url = blankAnswer ? "https://example.org/characters/risena" : "https://example.org/planting";
        String passage = blankAnswer ? "리세나는 모라의 서부 항로를 담당하는 선장이다."
                : "Garden soil should be watered when it is dry.";
        var profiles = mock(com.example.lms.service.rag.auth.DomainProfileLoader.class);
        when(profiles.isAllowedByProfile(eq(url), anyString())).thenReturn(true);
        ReflectionTestUtils.setField(workflow, "promptDomainProfiles", profiles);
        var source = currentReleaseSource("W1", url);
        when(fixture.attribution().promoteForPromptDetailed(anyString(), nullable(List.class),
                nullable(List.class), anyList(), any(), anyBoolean()))
                .thenReturn(promoted(List.of(source), 1, 1, 0, 0, 0, 0));
        when(fixture.attribution().appendFinalEvidenceAppendix(anyString(), anyList()))
                .thenAnswer(call -> call.getArgument(0));
        String background = "A Bloom filter tests whether an item may belong to a set. "
                + "It is useful for avoiding expensive lookups when it reports that an item is absent.";
        String draft = blankAnswer ? "The assistant initially proposed an unverified explanation about the character."
                : "A Bloom filter is a database index that requires a fresh scan on every lookup. [W1]";
        when(fixture.model().chat(anyList())).thenReturn(recordedReply(draft), recordedReply(background));
        var verifier = mock(FactVerifierService.class, call -> {
            if (call.getMethod().getReturnType() != FactVerifierService.DetailedVerificationResult.class) {
                return org.mockito.Answers.RETURNS_DEFAULTS.answer(call);
            }
            TraceStore.put("factVerifier.terminalStage", "meta_check");
            boolean contradicted = variant.endsWith("contradiction");
            if ("self-ask-conflict".equals(variant)) TraceStore.put("selfAsk.conflict.possible", true);
            if (variant.startsWith("self-ask-partial")) {
                return new FactVerifierService.DetailedVerificationResult("Unattributed partial text.", "partial", true, false);
            }
            if ("blank-forced-verifier-block".equals(variant)) {
                return new FactVerifierService.DetailedVerificationResult("", "unknown", false, false, false, true);
            }
            TraceStore.put("factVerifier.meta.status", contradicted ? "CONTRADICTED" : "INSUFFICIENT");
            return new FactVerifierService.DetailedVerificationResult(blankAnswer || variant.equals("self-ask-blank") ? "" : "The source does not establish the answer.",
                    contradicted ? "rejected" : "insufficient", true, false, false, contradicted);
        });
        ReflectionTestUtils.setField(workflow, "verifier", verifier);

        clearWorkflowState();
        var guard = com.example.lms.service.guard.GuardContext.defaultContext();
        if ("explicit-plan".equals(variant)) guard.setHeaderMode("safe");
        if (variant.endsWith("strict-guard")) guard.setGuardLevel("STRICT");
        GuardContextHolder.set(guard);
        try {
            String question = blankAnswer ? "모라에 리세나가 뭐냐" : "What is a Bloom filter and when is it useful?";
            String mode = "blank-forced-fact".equals(variant) ? "FACT" : "BALANCED";
            var request = ChatRequestDto.builder().message(question)
                    .model("release-gate-recording-fake").maxTokens(256).mode(mode).polish(false).memoryMode("FULL")
                    .executionMode(additionalSearch ? com.example.lms.domain.enums.ExecutionMode.SELF_ASK
                            : com.example.lms.domain.enums.ExecutionMode.AUTO)
                    .searchMode("blank-auto".equals(variant) ? SearchMode.AUTO : SearchMode.FORCE_LIGHT)
                    .useWebSearch(true).useRag(true)
                    .useVerification(variant.endsWith("explicit-verification") ? Boolean.TRUE : null)
                    .retrievalRequestIntent(new ChatRequestDto.RetrievalRequestIntent(
                            true, optionalVector ? null : Boolean.TRUE)).build();
            ChatResult result = workflow.continueChat(request,
                    (ChatWorkflow.WebEvidenceSupplier) ignored -> List.of(releaseDoc(url, passage)));
            assertTrue(guard.isOfficialOnly(), "the safe plan scopes retrieval to approved sources");
            assertEquals("meta_check", TraceStore.get("factVerifier.terminalStage"),
                    () -> "verification=" + TraceStore.get("finalAnswer.verificationStatus")
                            + ", prompt.webCount=" + TraceStore.get("prompt.webCount"));
            assertEquals(1, org.mockito.Mockito.mockingDetails(verifier).getInvocations().size());
            assertFalse(result.content().contains(draft));
            if (variant.startsWith("self-ask-partial")) {
                assertFalse(result.content().contains("Unattributed partial text."));
                assertFalse(result.content().contains(background));
                assertFalse(result.content().contains("[W1]"));
            } else if ("blank-auto".equals(variant) || "blank-forced".equals(variant) || "blank-self-ask".equals(variant)) {
                assertEquals("verification_insufficient_excerpt", TraceStore.get("finalAnswer.releaseReason"));
                assertTrue(result.content().contains(passage));
                assertTrue(result.content().contains("[W1](" + url + ")"));
                assertEquals(List.of(source), result.evidenceMetadata());
            } else if (blankAnswer) {
                assertFalse(result.content().contains(passage));
                assertTrue(result.evidenceMetadata().isEmpty());
            } else if ("automatic-plan".equals(variant) || optionalVector
                    || "self-ask".equals(variant) || "self-ask-blank".equals(variant)) {
                assertEquals("verification_insufficient_parametric_release", TraceStore.get("finalAnswer.releaseReason"));
                assertEquals("UNVERIFIED", TraceStore.get("finalAnswer.releaseStatus"));
                assertEquals(true, TraceStore.get("finalAnswer.releaseAllowed"));
                assertTrue(result.content().startsWith("> ⚠️ "));
                assertEquals(result.content().indexOf("⚠️"), result.content().lastIndexOf("⚠️"));
                assertTrue(result.content().contains(background));
                assertEquals("insufficient", TraceStore.get("finalAnswer.verificationStatus"));
                assertTrue(result.evidenceMetadata().isEmpty());
                if (optionalVector) {
                    verifyNoInteractions(vector);
                    assertEquals("web_evidence_ready", TraceStore.get("search.mode.lightVector.skipReason"));
                } else {
                    verify(vector).retrieve(any());
                    assertNull(TraceStore.get("search.mode.lightVector.skipReason"));
                }
            } else {
                assertFalse(result.content().contains(background));
            }
            assertEquals(false, TraceStore.get("finalAnswer.memorySaveAllowed"));
            verifyNoInteractions(fixture.learningWriteInterceptor(), fixture.memoryWriteInterceptor());
        } finally {
            clearWorkflowState();
        }
    }

    @Test
    void mixedSearchKeepsVerifiedWebAnswerWhenVectorHasNoResults() {
        String url = "https://example.org/official";
        var source = evidence("W1", "WEB", url, null);
        var promotion = promoted(List.of(source), 1, 1, 0, 0, 0, 0);
        var contract = new ChatWorkflow.RetrievalReleaseContract(true, true, true, true, true, false);
        var receipts = new ChatWorkflow.RetrievalLaneReceipts(ChatWorkflow.LaneOutcome.EVIDENCE_AVAILABLE,
                ChatWorkflow.LaneOutcome.CONFIRMED_EMPTY, ChatWorkflow.LaneOutcome.NOT_REQUESTED);
        var state = ChatWorkflow.deriveEvidenceReleaseState(promotion, List.of(source), false, contract, receipts);
        assertEquals(ChatWorkflow.EvidenceReleaseState.METADATA_INCOMPLETE, state);

        String body = "The official guide describes the lookup. [W1](" + url + ")";
        var approved = new ChatWorkflow.FinalVerificationReleaseDecision(
                body, "APPROVE", "verification_accepted", true, false, true, List.of(source));
        var ordinary = ChatWorkflow.applyEvidenceReleasePolicy(
                approved, state, false, false, false, promotion, contract, receipts);
        assertTrue(ordinary.releaseAllowed());
        assertEquals(body, ordinary.content());
        assertEquals("UNVERIFIED", ordinary.releaseStatus());
        assertFalse(ordinary.knowledgeWriteAllowed());

        assertFalse(ChatWorkflow.applyEvidenceReleasePolicy(
                approved, state, true, false, false, promotion, contract, receipts).releaseAllowed());
        assertFalse(ChatWorkflow.applyEvidenceReleasePolicy(
                approved, state, false, false, true, promotion, contract, receipts).releaseAllowed());
        var unrelated = new ChatWorkflow.FinalVerificationReleaseDecision(
                body.replace(url, "https://example.org/other"), "APPROVE", "verification_accepted",
                true, false, true, List.of(source));
        assertFalse(ChatWorkflow.applyEvidenceReleasePolicy(
                unrelated, state, false, false, false, promotion, contract, receipts).releaseAllowed());
        assertFalse(ChatWorkflow.applyEvidenceReleasePolicy(
                approved, state, false, false, false, promotion, contract, receipts, List.of()).releaseAllowed());
    }

    @Test
    void ordinaryAutoWorkflowPublishesBoundExcerptAfterJudgeTimeout() {
        MemoryHoldFixture fixture = memoryHoldFixture();
        var ragService = mock(com.example.lms.service.rag.LangChainRAGService.class);
        var vectorRetriever = mock(dev.langchain4j.rag.content.retriever.ContentRetriever.class);
        when(ragService.asContentRetriever(nullable(String.class))).thenReturn(vectorRetriever);
        when(vectorRetriever.retrieve(any())).thenReturn(List.of());
        ReflectionTestUtils.setField(fixture.workflow(), "ragSvc", ragService);
        ReflectionTestUtils.setField(fixture.workflow(), "hybridTopK", 2);
        for (String field : List.of("keepNBrief", "keepNStd", "keepNDeep", "keepNUltra")) {
            ReflectionTestUtils.setField(fixture.workflow(), field, 2);
        }
        var plate = mock(com.example.lms.artplate.ArtPlateSpec.class);
        when(plate.webTopK()).thenReturn(2);
        when(plate.webBudgetMs()).thenReturn(2_000);
        var plateGate = mock(com.example.lms.artplate.NineArtPlateGate.class);
        when(plateGate.decide(any())).thenReturn(plate);
        ReflectionTestUtils.setField(fixture.workflow(), "nineArtPlateGate", plateGate);
        ReflectionTestUtils.setField(fixture.workflow(), "rescueCount", new java.util.concurrent.atomic.AtomicLong());
        ReflectionTestUtils.setField(fixture.workflow(), "disambiguationService",
                mock(com.example.lms.service.disambiguation.QueryDisambiguationService.class));
        var preprocessor = (QueryContextPreprocessor) ReflectionTestUtils.getField(fixture.workflow(), "qcPreprocessor");
        when(preprocessor.inferIntent(anyString())).thenReturn("GENERAL");
        var guard = (EvidenceAwareGuard) ReflectionTestUtils.getField(fixture.workflow(), "evidenceAwareGuard");
        var rewrite = mock(EvidenceAwareGuard.GuardDecision.class);
        when(rewrite.action()).thenReturn(EvidenceAwareGuard.GuardAction.REWRITE);
        when(guard.guardWithEvidence(anyString(), anyList(), anyInt(), any())).thenReturn(rewrite);
        String report = "## 검색 결과 요약\n아래 자료의 **스니펫/근거**를 확인하세요.";
        var composer = mock(com.example.lms.service.rag.EvidenceAnswerComposer.class);
        ReflectionTestUtils.setField(fixture.workflow(), "evidenceAnswerComposer", composer);
        when(composer.compose(anyString(), anyList(), anyBoolean())).thenReturn(report);

        String url = "https://example.org/characters/risena";
        String secondUrl = "https://example.org/characters/rovena";
        String statement = "리세나는 모라의 서부 항로를 담당하는 선장이다.";
        var docs = List.of(releaseDoc(url, statement),
                releaseDoc(secondUrl, "로베나는 모라의 동부 숲을 관리하는 수호자다."));
        var expected = currentReleaseSource("W1", url);
        when(fixture.attribution().promoteForPromptDetailed(anyString(), nullable(List.class),
                nullable(List.class), anyList(), any(), anyBoolean()))
                .thenReturn(promoted(List.of(expected, currentReleaseSource("W2", secondUrl)), 2, 2, 0, 0, 0, 0));
        when(fixture.verifier().verifyDetailed(anyString(), nullable(String.class), nullable(String.class),
                eq(report), anyString(), anyBoolean()))
                .thenReturn(new FactVerifierService.DetailedVerificationResult(report, "unknown", false, false, true));

        clearWorkflowState();
        try {
            var request = ChatRequestDto.builder().message("모라에 리세나가 뭐냐")
                    .model("release-gate-recording-fake").maxTokens(256).mode("FACT").polish(false)
                    .executionMode(com.example.lms.domain.enums.ExecutionMode.AUTO)
                    .searchMode(SearchMode.AUTO).useWebSearch(true).useRag(true).useVerification(true).build();
            ChatResult result = fixture.workflow().continueChat(request,
                    (ChatWorkflow.WebEvidenceSupplier) ignored -> docs);

            assertTrue(result.content().contains(statement));
            assertTrue(result.content().contains("[W1](" + url + ")"));
            assertEquals(List.of(expected), result.evidenceMetadata());
            assertEquals("verification_unavailable_excerpt", TraceStore.get("finalAnswer.releaseReason"));
            assertEquals(false, TraceStore.get("finalAnswer.memorySaveAllowed"));
            verifyNoInteractions(fixture.learningWriteInterceptor(), fixture.memoryWriteInterceptor());
        } finally {
            clearWorkflowState();
        }
    }

    @ParameterizedTest
    @ValueSource(strings = {"standalone", "dependent", "clipped", "scoped", "malformed", "initial", "initial-wrong",
            "initial-ambiguous", "initial-identity-malformed", "initial-preference", "initial-clipped",
            "initial-multiword", "initial-multiword-ambiguous",
            "initial-multiword-entity-mismatch", "initial-multiword-entity-mismatch-ambiguous",
            "initial-multiword-entity-mismatch-conflicting", "initial-multiword-title-ending",
            "later-standalone", "later-dependent", "later-inherited-scope", "later-conflicting-duplicate",
            "later-conflicting-spacing", "first-conflicting-spacing", "later-conflicting-repeated-marker",
            "first-conflicting-repeated-marker", "later-uncited-standalone", "first-uncited-suffix-scope",
            "later-wrong-url-rejected"})
    void retainedSevenSourcesKeepAnIndependentlyVerifiedParagraphAndItsCitation(String caseName) {
        MemoryHoldFixture fixture = memoryHoldFixture();
        ChatWorkflow workflow = fixture.workflow();
        ReflectionTestUtils.setField(workflow, "verificationEnabled", true);
        ReflectionTestUtils.setField(workflow, "hybridTopK", 7);
        for (String field : List.of("keepNBrief", "keepNStd", "keepNDeep", "keepNUltra")) {
            ReflectionTestUtils.setField(workflow, field, 7);
        }
        var plate = mock(com.example.lms.artplate.ArtPlateSpec.class);
        when(plate.webTopK()).thenReturn(7);
        when(plate.webBudgetMs()).thenReturn(2_000);
        var plateGate = mock(com.example.lms.artplate.NineArtPlateGate.class);
        when(plateGate.decide(any())).thenReturn(plate);
        ReflectionTestUtils.setField(workflow, "nineArtPlateGate", plateGate);
        ReflectionTestUtils.setField(workflow, "disambiguationService",
                mock(com.example.lms.service.disambiguation.QueryDisambiguationService.class));
        ReflectionTestUtils.setField(workflow, "rescueCount", new java.util.concurrent.atomic.AtomicLong());
        ReflectionTestUtils.setField(workflow, "cancelFlags",
                new java.util.concurrent.ConcurrentHashMap<Long, java.util.concurrent.atomic.AtomicBoolean>());
        ReflectionTestUtils.setField(workflow, "chatHistoryService", mock(ChatHistoryService.class));
        var rag = mock(com.example.lms.service.rag.LangChainRAGService.class);
        when(rag.asContentRetriever(nullable(String.class))).thenReturn(query -> List.of());
        ReflectionTestUtils.setField(workflow, "ragSvc", rag);
        ReflectionTestUtils.setField(workflow, "env", new MockEnvironment());
        ReflectionTestUtils.setField(workflow, "ragEvidenceAttributionService",
                new RagEvidenceAttributionService(null, null, null));
        var preprocessor = (QueryContextPreprocessor) ReflectionTestUtils.getField(workflow, "qcPreprocessor");
        when(preprocessor.inferIntent(anyString())).thenReturn("GENERAL");

        boolean multiword = caseName.startsWith("initial-multiword");
        boolean titleEnding = caseName.endsWith("-title-ending");
        String topic = titleEnding ? "달빛 아래 고양이" : multiword ? "별빛 기록관" : "리세나";
        boolean scoped = "scoped".equals(caseName);
        boolean laterLead = caseName.startsWith("later-");
        boolean dependent = caseName.endsWith("dependent");
        boolean inheritedScope = "later-inherited-scope".equals(caseName);
        boolean uncited = caseName.contains("-uncited-");
        boolean suffixScope = "first-uncited-suffix-scope".equals(caseName);
        boolean wrongCorrectionUrl = "later-wrong-url-rejected".equals(caseName);
        boolean conflictingDuplicate = caseName.contains("-conflicting-");
        boolean clipped = "clipped".equals(caseName);
        boolean malformed = "malformed".equals(caseName);
        boolean firstTurn = caseName.startsWith("initial");
        boolean wrongSource = "initial-wrong".equals(caseName);
        boolean ambiguousIdentity = caseName.endsWith("-ambiguous");
        boolean malformedIdentity = "initial-identity-malformed".equals(caseName);
        boolean explicitPreference = "initial-preference".equals(caseName);
        boolean clippedInitial = "initial-clipped".equals(caseName);
        String seedQuestion = topic + (multiword && !titleEnding ? "이 뭐냐" : "가 뭐냐");
        if (titleEnding) {
            assertEquals(topic, com.example.lms.util.QueryTypeHeuristics.currentDefinitionSubject(topic + " 뭐냐"));
            assertNull(com.example.lms.util.QueryTypeHeuristics.currentDefinitionSubject("이진 탐색 알고리즘이 뭐냐"));
        }
        var subjectResolver = (SubjectResolver) ReflectionTestUtils.getField(workflow, "subjectResolver");
        when(subjectResolver.resolveMultipleEntities(seedQuestion)).thenReturn(List.of(topic));
        String supported = dependent ? topic + "는 이 두 조건에서만 활동합니다."
                : topic + (multiword && !titleEnding ? "은" : "는") + " 모라에 도서관의 기록 담당자입니다.";
        String ambiguousExcerpt = topic + (multiword ? "은" : "는") + " 가수의 예명입니다.";
        String sourceLead = clipped ? supported + " 이 설명은 2021년판에만 적용됩니다." : supported;
        String primaryExcerpt = clippedInitial
                ? supported + " 추가 기록이 있습니다.".repeat(130) + " 이 설명은 2021년판에만 적용됩니다."
                : sourceLead;
        String unsupported = suffixScope ? "앞서 설명한 내용은 2021년판에만 해당합니다."
                : dependent ? "리세나는 비행합니다." : "리세나는 모든 판본에서 비행합니다.";
        String firstUrl = "https://example.org/risena/1";
        int sourceCount = firstTurn ? 3 : 7;
        var docs = java.util.stream.IntStream.rangeClosed(1, sourceCount).mapToObj(i ->
                dev.langchain4j.rag.content.Content.from(dev.langchain4j.data.segment.TextSegment.from(
                        i == 1 ? primaryExcerpt : i == 3 && ambiguousIdentity ? ambiguousExcerpt
                                : topic + " 기록 " + i + "에는 보존 위치가 적혀 있습니다.",
                        dev.langchain4j.data.document.Metadata.from(Map.of("url", "https://example.org/risena/" + i,
                                "kind", "WEB"))))).toList();
        String citedSupported = supported + (wrongSource ? " [W2]" : " [W1]");
        String citedUnsupported = unsupported + (uncited ? ""
                : wrongCorrectionUrl ? " [W2](https://example.org/other-source)" : " [W2]");
        String repeatedSupported = caseName.endsWith("-spacing") ? supported + "  [W1]"
                : caseName.endsWith("-repeated-marker") ? citedSupported + " [W1]" : citedSupported;
        String correctedDraft = inheritedScope ? "이하 인물 설명은 2021년판에만 적용됩니다. [W2]"
                + "\\n\\n" + citedSupported + "\\n\\n" + unsupported + " [W3]"
                : conflictingDuplicate ? (laterLead ? citedUnsupported + "\\n\\n" + citedSupported + "\\n\\n" + repeatedSupported
                        : citedSupported + "\\n\\n" + repeatedSupported + "\\n\\n" + citedUnsupported)
                : laterLead ? citedUnsupported + "\\n\\n" + citedSupported
                : citedSupported + "\\n\\n" + citedUnsupported;
        String correction = "{\"status\":\"CORRECTED\",\"content\":\"" + correctedDraft + "\"}";
        var correctionPrompts = new java.util.ArrayList<String>();
        var judgePrompts = new java.util.ArrayList<String>();
        ChatModel repairModel = new ChatModel() {
            @Override public ChatResponse chat(List<ChatMessage> messages) {
                String prompt = ((UserMessage) messages.get(0)).singleText();
                if (!prompt.contains(firstTurn ? "current excerpts" : "retained excerpts")) {
                    return recordedReply(firstTurn && prompt.contains("meta fact-checker")
                            ? "{\"verdict\":\"CONSISTENT\"}" : "{\"verdict\":\"INSUFFICIENT\"}");
                }
                correctionPrompts.add(prompt);
                return recordedReply(correction);
            }
        };
        ChatModel claimModel = new ChatModel() {
            @Override public ChatResponse chat(List<ChatMessage> messages) {
                String prompt = ((UserMessage) messages.get(0)).singleText();
                judgePrompts.add(prompt);
                if (firstTurn && prompt.contains("CANDIDATE IDENTITY EXCERPTS:")) {
                    if (ambiguousIdentity) assertTrue(prompt.contains(ambiguousExcerpt));
                    if (wrongSource) return recordedReply("{\"verdicts\":[false,false],\"identityResolved\":true}");
                    if (malformedIdentity) return recordedReply(
                            "{\"verdicts\":[true,false],\"standaloneLead\":true,\"identityResolved\":\"true\"}");
                    return recordedReply("{\"verdicts\":[true,false],\"standaloneLead\":true,\"identityResolved\":"
                            + !ambiguousIdentity + "}");
                }
                if (malformed) return recordedReply("{\"verdicts\":[true,false],\"standaloneLead\":\"true\"}");
                String verdicts = uncited ? "[true,true]" : inheritedScope ? "[true,true,false]"
                        : conflictingDuplicate ? (laterLead ? "[false,true,false]" : "[true,false,false]")
                        : laterLead ? "[false,true]" : "[true,false]";
                boolean selfContained = !dependent
                        && !(inheritedScope && prompt.contains("Review all earlier CLAIMS for inherited scope"))
                        && !(suffixScope && prompt.contains("Review all other CLAIMS before and after"));
                String standaloneVerdict = prompt.contains("Decide standaloneLead separately")
                        ? ",\"standaloneLead\":" + selfContained : "";
                return recordedReply("{\"verdicts\":" + verdicts + standaloneVerdict + "}");
            }
        };
        var factGate = mock(com.example.lms.service.rag.guard.EvidenceGate.class);
        when(factGate.hasSufficientCoverage(anyString(), anyList(), anyList(), anyList(), anyBoolean()))
                .thenReturn(true);
        var classifier = mock(com.example.lms.service.verification.FactStatusClassifier.class);
        when(classifier.classify(anyString(), anyString(), anyString(), anyString()))
                .thenReturn(com.example.lms.service.verification.FactVerificationStatus.PASS);
        var sourceAnalyzer = mock(com.example.lms.service.verification.SourceAnalyzerService.class);
        boolean conflictingSources = caseName.endsWith("-mismatch-conflicting");
        if (conflictingSources) {
            when(sourceAnalyzer.analyze(anyString(), anyString()))
                    .thenReturn(com.example.lms.domain.enums.SourceCredibility.CONFLICTING);
        }
        var verifier = new FactVerifierService(repairModel, classifier, sourceAnalyzer,
                new com.example.lms.service.verification.ClaimVerifierService(claimModel, null), factGate,
                new StandardPromptBuilder());
        ReflectionTestUtils.setField(workflow, "verifier", verifier);
        String draft = supported + "\n\n" + unsupported;
        if (caseName.contains("-entity-mismatch")) {
            draft += "\n\nThe device has a Snapdragon 888.";
            var validator = new com.example.lms.service.verification.NamedEntityValidator();
            assertTrue(validator.validateAnswerEntities(draft, List.of(supported)).isEntityMismatch());
            ReflectionTestUtils.setField(verifier, "namedEntityValidator", validator);
        }
        when(fixture.model().chat(anyList())).thenReturn(recordedReply(draft));

        clearWorkflowState();
        try {
            var seed = new ChatConversationContext.Turn(seedQuestion, supported);
            var turns = scoped ? List.of(new ChatConversationContext.Turn("2021년 설정만 설명해 줘.",
                    "2021년판으로 범위를 한정합니다."), seed) : List.of(seed);
            var history = new ChatConversationContext(turns, "", List.of());
            var request = ChatRequestDto.builder().sessionId(910397L).message(firstTurn ? seedQuestion : "자세히 설명해 줘.")
                    .model("release-gate-recording-fake").maxTokens(512).mode("FACT").memoryMode("FULL")
                    .executionMode(com.example.lms.domain.enums.ExecutionMode.AUTO)
                    .searchMode(SearchMode.AUTO).useWebSearch(true).useRag(true).useVerification(true);
            if (explicitPreference) request.responseLanguage("en").responseLength("brief");
            ChatResult result = workflow.continueChat(request.build(),
                    firstTurn ? (ChatWorkflow.WebEvidenceSupplier) ignored -> docs : ChatWorkflow.priorWebEvidenceSupplier(docs),
                    firstTurn ? ChatConversationContext.empty() : history);

            assertEquals(!firstTurn, Boolean.TRUE.equals(TraceStore.get("web.evidenceSupplier.priorEvidenceReused")), "evidence route");
            assertEquals(sourceCount, TraceStore.get("prompt.citableEvidenceCount"), "exact prompt evidence count");
            if (conflictingSources) {
                assertTrue(correctionPrompts.isEmpty());
                assertTrue(judgePrompts.isEmpty());
                assertEquals(0, TraceStore.get("factVerifier.corrective.attempts"));
                assertFalse(result.content().contains("Snapdragon"));
                assertTrue(result.evidenceMetadata().isEmpty());
                return;
            }
            if (explicitPreference || clippedInitial) {
                assertTrue(correctionPrompts.isEmpty());
                verify(classifier).classify(anyString(), anyString(), anyString(), anyString());
                return;
            }
            assertEquals(1, correctionPrompts.size(), () -> "retained correction must run, stages="
                    + TraceStore.get("factVerifier.terminalStage") + "/" + TraceStore.get("factVerifier.terminalReason")
                    + ", first=" + TraceStore.get("factVerifier.corrective.firstReason")
                    + ", meta=" + TraceStore.get("factVerifier.meta.status")
                    + ", release=" + TraceStore.get("finalAnswer.releaseReason")
                    + ", topic=" + TraceStore.get("topicCarry.resolvedSubjectLen"));
            if (caseName.contains("-entity-mismatch")) {
                assertEquals(1, TraceStore.get("factVerifier.corrective.attempts"));
                assertEquals("current_definition_entity_recheck", TraceStore.get("factVerifier.corrective.firstReason"));
                assertFalse(result.content().contains("Snapdragon"));
            }
            for (int i = 1; i <= sourceCount; i++) {
                assertTrue(correctionPrompts.get(0).contains("https://example.org/risena/" + i));
            }
            if (wrongCorrectionUrl) {
                assertTrue(judgePrompts.isEmpty());
                assertEquals("source_recheck_citation_invalid", TraceStore.get("factVerifier.attributedRepair.stopReason"));
                assertTrue(result.evidenceMetadata().isEmpty());
                assertFalse(result.content().contains(unsupported));
                assertEquals(false, TraceStore.get("finalAnswer.memorySaveAllowed"));
                return;
            }
            assertEquals(1, judgePrompts.size(), () -> "one claim judge call for " + caseName
                    + ", repair=" + TraceStore.get("factVerifier.attributedRepair.stopReason")
                    + ", boundSpans=" + TraceStore.get("claimVerifier.boundSpanCount")
                    + ", judgeDisabled=" + TraceStore.get("claimVerifier.judge.disabledReason")
                    + ", judgeObservations=" + TraceStore.get("judge.call.observations"));
            assertTrue(judgePrompts.get(0).contains(supported));
            assertTrue(judgePrompts.get(0).contains(unsupported));
            boolean standalone = caseName.endsWith("standalone") || "initial".equals(caseName)
                    || "initial-multiword".equals(caseName) || "initial-multiword-entity-mismatch".equals(caseName)
                    || titleEnding;
            if (conflictingDuplicate) {
                assertEquals("no_eligible_paragraph", TraceStore.get("claimVerifier.standaloneLeadStatus"));
            } else if (laterLead) {
                assertTrue(judgePrompts.get(0).contains("claim (label 1)"));
                assertTrue(judgePrompts.get(0).contains("CONTEXT[1]"));
                assertEquals(dependent || inheritedScope ? "independence_rejected" : "approved",
                        TraceStore.get("claimVerifier.standaloneLeadStatus"));
            } else if (standalone || dependent) {
                assertTrue(judgePrompts.get(0).contains("first claim (label 0) and\nCONTEXT[0]"));
            }
            if (uncited) {
                assertEquals(1, TraceStore.get("claimVerifier.boundSpanCount"));
                assertEquals(1, TraceStore.get("claimVerifier.rejectedSpanCount"));
                assertTrue(judgePrompts.get(0).contains("Review all other CLAIMS before and after"));
                if (suffixScope) {
                    assertEquals("independence_rejected", TraceStore.get("claimVerifier.standaloneLeadStatus"));
                }
            }
            if (scoped) {
                assertFalse(judgePrompts.get(0).contains("Decide standaloneLead separately"));
            }
            if (firstTurn) {
                verifyNoInteractions(classifier);
            } else if (standalone) {
                assertEquals("retained_topic_verification", TraceStore.get("answer.expansion.skipped"));
            }
            assertEquals(standalone, result.content().contains(supported + " [W1](" + firstUrl + ")"),
                    () -> "release reason: " + TraceStore.get("finalAnswer.releaseReason"));
            assertFalse(result.content().contains(unsupported));
            assertEquals(standalone ? List.of(firstUrl) : List.of(),
                    result.evidenceMetadata().stream().map(RagEvidenceMetadata::source).toList());
            if (ambiguousIdentity || malformedIdentity) {
                assertTrue(result.retainedWebEvidence().isEmpty(), "unresolved identity cannot seed the next turn");
            }
            assertEquals(false, TraceStore.get("finalAnswer.memorySaveAllowed"));
            verifyNoInteractions(fixture.learningWriteInterceptor(), fixture.memoryWriteInterceptor());
        } finally {
            clearWorkflowState();
        }
    }

    private static ChatResponse recordedReply(String text) {
        return ChatResponse.builder().aiMessage(AiMessage.from(text)).build();
    }

    @Test
    void twoTurnEvidenceIdentitySurvivesFinalFit() throws Exception {
        MemoryHoldFixture fixture = memoryHoldFixture();
        ReflectionTestUtils.setField(fixture.workflow(), "hybridTopK", 2);
        for (String field : List.of("keepNBrief", "keepNStd", "keepNDeep", "keepNUltra"))
            ReflectionTestUtils.setField(fixture.workflow(), field, 2);
        var plate = mock(com.example.lms.artplate.ArtPlateSpec.class);
        when(plate.webTopK()).thenReturn(2);
        when(plate.webBudgetMs()).thenReturn(2_000);
        var plateGate = mock(com.example.lms.artplate.NineArtPlateGate.class);
        when(plateGate.decide(any())).thenReturn(plate);
        ReflectionTestUtils.setField(fixture.workflow(), "nineArtPlateGate", plateGate);
        ReflectionTestUtils.setField(fixture.workflow(), "disambiguationService", mock(com.example.lms.service.disambiguation.QueryDisambiguationService.class));
        ReflectionTestUtils.setField(fixture.workflow(), "cancelFlags", new java.util.concurrent.ConcurrentHashMap<Long, java.util.concurrent.atomic.AtomicBoolean>());
        ReflectionTestUtils.setField(fixture.workflow(), "chatHistoryService", mock(ChatHistoryService.class));
        ReflectionTestUtils.setField(fixture.workflow(), "rescueCount", new java.util.concurrent.atomic.AtomicLong());
        ReflectionTestUtils.setField(fixture.workflow(), "env", new MockEnvironment());
        String bodyA = "Synthetic Alpha is the fixture character.";
        String bodyB = "Synthetic Bravo is the recommended fixture weapon.";
        String locatorA = "https://example.org/identity-alpha";
        String locatorB = "https://example.org/weapon-bravo";
        var draftInputs = new java.util.ArrayList<List<dev.langchain4j.data.message.ChatMessage>>();
        var verifierInputs = new java.util.ArrayList<List<String>>();
        var appendixInputs = new java.util.ArrayList<List<RagEvidenceMetadata>>();
        when(fixture.model().chat(anyList())).thenAnswer(invocation -> {
            draftInputs.add(List.copyOf(invocation.getArgument(0)));
            return ChatResponse.builder().aiMessage(AiMessage.from(
                    (draftInputs.size() == 1 ? bodyA : bodyB) + " [W1]")).build();
        });
        when(fixture.verifier().verifyDetailed(anyString(), nullable(String.class), nullable(String.class),
                anyString(), anyString(), anyBoolean())).thenAnswer(invocation -> {
            verifierInputs.add(List.of(invocation.getArgument(0), invocation.getArgument(1),
                    java.util.Objects.toString(invocation.getArgument(2), ""), invocation.getArgument(3)));
            return new FactVerifierService.DetailedVerificationResult(invocation.getArgument(3), "pass", true, true);
        });
        when(fixture.attribution().appendFinalEvidenceAppendix(anyString(), anyList())).thenAnswer(invocation -> {
            List<RagEvidenceMetadata> evidence = List.copyOf(invocation.getArgument(1));
            appendixInputs.add(evidence);
            return invocation.<String>getArgument(0) + "\n[W1](" + evidence.get(0).source() + ")";
        });
        var preprocessor = (QueryContextPreprocessor) ReflectionTestUtils.getField(fixture.workflow(), "qcPreprocessor");
        when(preprocessor.inferIntent(anyString())).thenReturn("GENERAL");
        var specs = mock(com.example.lms.llm.spec.ModelSpecRegistry.class);
        ReflectionTestUtils.setField(fixture.workflow(), "focusModelSpecs", specs);
        var results = new java.util.ArrayList<ChatResult>();
        clearWorkflowState();
        try {
            for (int turn = 0; turn < 2; turn++) {
                String body = turn == 0 ? bodyA : bodyB;
                String locator = turn == 0 ? locatorA : locatorB;
                var currentEvidence = List.of(evidence("W1", "WEB", locator, null));
                when(fixture.attribution().promoteForPromptDetailed(anyString(), nullable(List.class),
                        nullable(List.class), anyList(), any(), anyBoolean()))
                        .thenReturn(promoted(currentEvidence, 1, 1, 0, 0, 0, 0));
                var rawWeb = List.of(dev.langchain4j.rag.content.Content.from(
                        dev.langchain4j.data.segment.TextSegment.from(body,
                                dev.langchain4j.data.document.Metadata.from(Map.of("url", locator, "kind", "WEB")))));
                var request = ChatRequestDto.builder().sessionId(910392L)
                        .message(turn == 0 ? "Describe Synthetic Alpha." : "Which fixture weapon is recommended?")
                        .model("release-gate-recording-fake").maxTokens(256).mode("FACT")
                        .memoryMode("FULL").polish(false).searchMode(SearchMode.AUTO)
                        .useWebSearch(true).useRag(false).useVerification(true).build();
                ChatConversationContext history = turn == 0 ? ChatConversationContext.empty()
                        : new ChatConversationContext(List.of(new ChatConversationContext.Turn(
                                "Describe Synthetic Alpha.", bodyA)), "old summary ".repeat(49), List.of());
                if (turn == 1) {
                    int cap = Math.toIntExact(ChatConversationContext.conservativeInput(draftInputs.get(0))) + 768;
                    when(specs.snapshots()).thenReturn(List.of(com.example.lms.llm.spec.ModelSpecSnapshot.of(
                            "synthetic", "release-gate-recording-fake", "example.org", cap, null, List.of(), Map.of())));
                }
                results.add(fixture.workflow().continueChat(request, (ChatWorkflow.WebEvidenceSupplier) ignored -> rawWeb, history));
            }
            assertEquals(2, draftInputs.size(), "both turns must reach the actual draft model");
            assertEquals(2, verifierInputs.size(), "both turns must reach the sole verifier");
            assertEquals(2, appendixInputs.size(), "both turns must bind their own citations");
            String promptA = draftInputs.get(0).stream().map(Object::toString).collect(java.util.stream.Collectors.joining("\n"));
            String promptB = draftInputs.get(1).stream().map(Object::toString).collect(java.util.stream.Collectors.joining("\n"));
            assertTrue(promptA.contains(bodyA) && promptA.contains(locatorA));
            assertTrue(promptB.contains(bodyB) && promptB.contains(locatorB), "B must survive final context fitting");
            assertFalse(promptB.contains("old summary"), "the fixture must exercise actual fitting");
            assertNotNull(TraceStore.get("focus.context.modelCap"));
            assertTrue(verifierInputs.get(1).get(1).contains(bodyB));
            assertFalse(verifierInputs.get(1).get(1).contains(bodyA), "history A cannot become current verifier evidence");
            assertEquals("Which fixture weapon is recommended?", verifierInputs.get(1).get(0));
            assertTrue(verifierInputs.get(1).get(3).contains(bodyB), "the judge must receive the same current draft");
            assertEquals(locatorB, appendixInputs.get(1).get(0).source());
            assertEquals(List.of(locatorB), results.get(1).evidenceMetadata().stream().map(RagEvidenceMetadata::source).toList());
            assertTrue(results.get(1).content().contains("[W1](" + locatorB + ")"));
            assertFalse(results.get(1).content().contains(locatorA));

            // Consume those actual workflow results at the existing controller persistence seam.
            var persisted = mock(ChatHistoryService.class);
            var chat = mock(ChatService.class);
            var settings = mock(SettingsService.class);
            var owners = mock(com.example.lms.web.ClientOwnerKeyResolver.class);
            var runs = new com.example.lms.service.chat.ChatRunRegistry();
            var renderer = mock(com.example.lms.service.trace.TraceHtmlBuilder.class);
            var beans = new org.springframework.beans.factory.support.DefaultListableBeanFactory();
            beans.registerSingleton("traceHtmlBuilder", renderer);
            var snapshots = new com.example.lms.trace.TraceSnapshotStore(
                    beans.getBeanProvider(com.example.lms.service.trace.TraceHtmlBuilder.class));
            for (var entry : Map.<String, Object>of("enabled", true, "htmlEnabled", true, "maxSize", 5,
                    "maxValueLen", 1000, "maxEntries", 100, "maxPerTrace", 10, "captureSample", 1.0d).entrySet())
                ReflectionTestUtils.setField(snapshots, entry.getKey(), entry.getValue());
            ReflectionTestUtils.setField(snapshots, "budgetWindowMs", 600000L);
            for (String name : List.of("allowReasonsCsv", "denyReasonsCsv", "allowKeysCsv", "denyKeysCsv"))
                ReflectionTestUtils.setField(snapshots, name, "");
            ReflectionTestUtils.setField(snapshots, "allowKeysMode", "any");
            ReflectionTestUtils.setField(runs, "replayCapacity", 32);
            ReflectionTestUtils.setField(runs, "ttlSeconds", 60);
            var controller = new com.example.lms.api.ChatApiController(persisted, chat, null, settings, null,
                    null, null, null, null, null, null, null, null, null, null, null,
                    new com.fasterxml.jackson.databind.ObjectMapper(), null, runs, owners);
            ReflectionTestUtils.setField(controller, "traceHtmlBuilder", renderer);
            ReflectionTestUtils.setField(controller, "traceSnapshotStore", snapshots);
            var session = new com.example.lms.domain.ChatSession("synthetic", "synthetic-owner", "ANON");
            session.setId(910392L);
            when(persisted.getSessionForRequest(910392L)).thenReturn(session);
            when(persisted.getSessionWithMessages(910392L, 1)).thenReturn(session);
            when(settings.getAllSettings()).thenReturn(Map.of());
            when(owners.ownerKey()).thenReturn("synthetic-owner");
            when(persisted.appendMessageReturningId(eq(910392L), eq("user"), anyString())).thenReturn(39201L, 39204L);
            when(persisted.appendMessageReturningId(eq(910392L), eq("assistant"), anyString())).thenReturn(39202L, 39205L);
            when(persisted.appendMessageReturningId(eq(910392L), eq("system"), anyString())).thenReturn(39203L, 39206L);
            var persistedTurn = new java.util.concurrent.atomic.AtomicInteger();
            when(chat.continueChat(any(ChatRequestDto.class), any())).thenAnswer(invocation -> {
                int turn = persistedTurn.getAndIncrement();
                ChatRequestDto intercepted = invocation.getArgument(0);
                assertEquals(turn == 0 ? "Describe Synthetic Alpha." : "Which fixture weapon is recommended?",
                        intercepted.getMessage(), "the persisted result must belong to this exact request");
                assertEquals(910392L, intercepted.getSessionId());
                TraceStore.put("rag.evidence.public", List.of(Map.of("source", turn == 0 ? locatorA : locatorB,
                        "snippet", turn == 0 ? bodyA : bodyB)));
                return results.get(turn);
            });
            try {
                for (int turn = 0; turn < 2; turn++) {
                    var request = ChatRequestDto.builder().message(turn == 0 ? "Describe Synthetic Alpha." :
                            "Which fixture weapon is recommended?").sessionId(910392L).useRag(false).useWebSearch(false).build();
                    var response = controller.chatSync(request, null, new org.springframework.mock.web.MockHttpServletRequest());
                    assertNotNull(response.getBody());
                    assertEquals(results.get(turn).content(), response.getBody().getContent());
                    assertEquals(List.of(turn == 0 ? locatorA : locatorB),
                            response.getBody().getEvidence().stream().map(RagEvidenceMetadata::source).toList());
                }
                var texts = org.mockito.ArgumentCaptor.forClass(String.class);
                verify(persisted, org.mockito.Mockito.times(2)).appendMessageReturningId(eq(910392L), eq("assistant"), texts.capture());
                assertEquals(results.stream().map(ChatResult::content).toList(), texts.getAllValues());
                var pointers = org.mockito.ArgumentCaptor.forClass(String.class);
                verify(persisted, org.mockito.Mockito.times(2)).appendMessageReturningId(eq(910392L), eq("system"), pointers.capture());
                var restorer = Class.forName("com.example.lms.api.ChatTraceMetaMessageRestorer");
                var ids = new java.util.HashSet<String>();
                for (int turn = 0; turn < 2; turn++) {
                    java.util.Optional<?> parsed = ReflectionTestUtils.invokeMethod(restorer, "parseSnapshotPointer",
                            pointers.getAllValues().get(turn), turn == 0 ? 39203L : 39206L);
                    assertNotNull(parsed);
                    Object pointer = parsed.orElseThrow();
                    assertEquals(turn == 0 ? 39202L : 39205L,
                            ReflectionTestUtils.<Long>invokeMethod(pointer, "assistantMessageId"));
                    String id = ReflectionTestUtils.invokeMethod(pointer, "snapshotId");
                    assertTrue(ids.add(id), "each assistant must own a different snapshot");
                    assertTrue(snapshots.get(id).isPresent());
                    Map<?, ?> diagnostics = ReflectionTestUtils.invokeMethod(pointer, "diagnostics");
                    assertNotNull(diagnostics);
                    assertFalse(diagnostics.containsKey("rag.evidence.public"));
                    String decoded = new com.fasterxml.jackson.databind.ObjectMapper().writeValueAsString(diagnostics);
                    for (String rawIdentity : List.of(bodyA, bodyB, locatorA, locatorB))
                        assertFalse(decoded.contains(rawIdentity), "typed durable diagnostics must omit raw evidence identity");
                }
                verifyNoInteractions(renderer);
            } finally {
                ReflectionTestUtils.invokeMethod(runs, "shutdown");
                com.example.lms.trace.TraceContext.cleanupCurrentThread();
            }
        } finally {
            clearWorkflowState();
        }
    }

    private static void clearWorkflowState() {
        GuardContextHolder.clear();
        TimeBudgetContext.clear();
        TraceStore.clear();
    }

    private record MemoryHoldFixture(
            ChatWorkflow workflow,
            ModelRouter modelRouter,
            ChatModel model,
            FactVerifierService verifier,
            AttachmentService attachmentService,
            RagEvidenceAttributionService attribution,
            LearningWriteInterceptor learningWriteInterceptor,
            MemoryWriteInterceptor memoryWriteInterceptor) {
    }

    private static ChatWorkflow.FinalVerificationReleaseDecision decide(
            String candidate,
            boolean verificationRequired,
            String verificationStatus,
            boolean outcomeKnown,
            boolean acceptedForMemory) {
        return ChatWorkflow.applyFinalVerificationReleaseGate(
                candidate,
                verificationRequired,
                verificationStatus,
                outcomeKnown,
                acceptedForMemory);
    }

    private static RagEvidenceAttributionService.PromotionResult completedEmpty(
            int webCandidates,
            int webLocators,
            int vectorCandidates,
            int vectorLocators) {
        return new RagEvidenceAttributionService.PromotionResult(
                RagEvidenceAttributionService.PromotionStatus.CONFIRMED_EMPTY,
                webCandidates + vectorCandidates == 0
                        ? RagEvidenceAttributionService.PromotionReason.NO_CITABLE_LOCATOR
                        : RagEvidenceAttributionService.PromotionReason.CITATION_GATE_BLOCKED,
                List.of(),
                webCandidates,
                webLocators,
                vectorCandidates,
                vectorLocators,
                0,
                0);
    }

    private static RagEvidenceAttributionService.PromotionResult failed() {
        return new RagEvidenceAttributionService.PromotionResult(
                RagEvidenceAttributionService.PromotionStatus.FAILED,
                RagEvidenceAttributionService.PromotionReason.GATE_EXCEPTION,
                List.of(),
                1, 1, 0, 0, 0, 0);
    }

    private static RagEvidenceAttributionService.PromotionResult promoted(
            List<RagEvidenceMetadata> evidence,
            int webCandidates,
            int webLocators,
            int vectorCandidates,
            int vectorLocators,
            int localCandidates,
            int localLocators) {
        return new RagEvidenceAttributionService.PromotionResult(
                RagEvidenceAttributionService.PromotionStatus.PROMOTED,
                RagEvidenceAttributionService.PromotionReason.PROMOTED,
                evidence,
                webCandidates,
                webLocators,
                vectorCandidates,
                vectorLocators,
                localCandidates,
                localLocators);
    }

    private static RagEvidenceMetadata evidence(
            String marker,
            String kind,
            String source,
            String filePath) {
        return new RagEvidenceMetadata(
                marker, kind, "title", source, filePath,
                null, null, 1, null, "unavailable");
    }

    // ---------- m21222ain: scope-bound release + exact-output expansion guard ----------

    private static ChatWorkflow.FinalVerificationReleaseDecision releasedBase() {
        return new ChatWorkflow.FinalVerificationReleaseDecision(
                "\uc77c\ubc18 \uc9c0\uc2dd \ucd08\uc548", "PASS", "verified", true, false, true);
    }

    private static ChatWorkflow.RetrievalReleaseContract ragOnlyContract() {
        return new ChatWorkflow.RetrievalReleaseContract(true, false, true, false, true, false);
    }

    @Test
    void scopeBoundExecutedEmptyHoldsWithScopeEmptyNotice() {
        var d = ChatWorkflow.applyEvidenceReleasePolicy(
                releasedBase(), ChatWorkflow.EvidenceReleaseState.CONFIRMED_EMPTY,
                false, false, true, completedEmpty(0, 0, 0, 0), ragOnlyContract());
        assertEquals("HOLD", d.releaseStatus());
        assertEquals("evidence_scope_empty", d.reasonCode());
        assertFalse(d.releaseAllowed());
        assertFalse(d.knowledgeWriteAllowed());
        assertTrue(d.content().contains("\uadfc\uac70\ub97c \ucc3e\uc9c0 \ubabb\ud588\uc2b5\ub2c8\ub2e4"));
    }

    @Test
    void scopeBoundGateRejectedIsNotReportedAsEmpty() {
        var d = ChatWorkflow.applyEvidenceReleasePolicy(
                releasedBase(), ChatWorkflow.EvidenceReleaseState.CONFIRMED_EMPTY,
                false, false, true, completedEmpty(3, 0, 2, 0), ragOnlyContract());
        assertEquals("HOLD", d.releaseStatus());
        assertEquals("evidence_scope_unverified", d.reasonCode());
        assertFalse(d.releaseAllowed());
        assertFalse(d.knowledgeWriteAllowed());
    }

    @Test
    void scopeBoundAttributionUnavailableHoldsWithUnverifiedNotice() {
        var d = ChatWorkflow.applyEvidenceReleasePolicy(
                releasedBase(), ChatWorkflow.EvidenceReleaseState.METADATA_INCOMPLETE,
                false, false, true, failed(), ragOnlyContract());
        assertEquals("HOLD", d.releaseStatus());
        assertEquals("evidence_scope_unverified", d.reasonCode());
        assertFalse(d.releaseAllowed());
        assertFalse(d.knowledgeWriteAllowed());
    }

    @Test
    void scopeBoundEvidencePresentStillReleases() {
        var promotion = promoted(
                List.of(evidence("L1", "LOCAL_DOC", "src", "docs/a.txt")), 0, 0, 0, 0, 1, 1);
        var state = ChatWorkflow.deriveEvidenceReleaseState(
                promotion, promotion.evidence(), false, ragOnlyContract());
        assertEquals(ChatWorkflow.EvidenceReleaseState.EVIDENCE_PRESENT, state);
        var d = ChatWorkflow.applyEvidenceReleasePolicy(
                releasedBase(), state,
                false, false, true, promotion, ragOnlyContract());
        assertTrue(d.releaseAllowed());
        assertEquals("\uc77c\ubc18 \uc9c0\uc2dd \ucd08\uc548", d.content());
    }

    @Test
    void generalScopeEmptyStillReleasesAdaptiveDraft() {
        var d = ChatWorkflow.applyEvidenceReleasePolicy(
                releasedBase(), ChatWorkflow.EvidenceReleaseState.CONFIRMED_EMPTY,
                false, false, false, completedEmpty(0, 0, 0, 0), ragOnlyContract());
        assertTrue(d.releaseAllowed());
        assertEquals("UNVERIFIED", d.releaseStatus());
        assertEquals("evidence_unverified_release", d.reasonCode());
        assertFalse(d.knowledgeWriteAllowed());
        assertEquals("\uc77c\ubc18 \uc9c0\uc2dd \ucd08\uc548", d.content());
    }

    @Test
    void explicitEvidenceRequiredWinsOverScopeBound() {
        var d = ChatWorkflow.applyEvidenceReleasePolicy(
                releasedBase(), ChatWorkflow.EvidenceReleaseState.CONFIRMED_EMPTY,
                true, false, true, completedEmpty(0, 0, 0, 0), ragOnlyContract());
        assertEquals("evidence_needed", d.content());
        assertEquals("evidence_required_empty", d.reasonCode());
        assertFalse(d.releaseAllowed());
    }

    @Test
    void legacyFourArgPolicyKeepsAdaptiveRelease() {
        var d = ChatWorkflow.applyEvidenceReleasePolicy(
                releasedBase(), ChatWorkflow.EvidenceReleaseState.CONFIRMED_EMPTY,
                false, false);
        assertTrue(d.releaseAllowed());
        assertEquals("\uc77c\ubc18 \uc9c0\uc2dd \ucd08\uc548", d.content());
    }

    @Test
    void retrievalExecutionClassifiesGateRejectSeparatelyFromEmpty() {
        var contract = ragOnlyContract();
        assertEquals(ChatWorkflow.RetrievalExecution.EXECUTED_EMPTY,
                ChatWorkflow.classifyRetrievalExecution(completedEmpty(0, 0, 0, 0), contract));
        assertEquals(ChatWorkflow.RetrievalExecution.GATE_REJECTED,
                ChatWorkflow.classifyRetrievalExecution(completedEmpty(2, 0, 0, 0), contract));
        assertEquals(ChatWorkflow.RetrievalExecution.CITATION_UNAVAILABLE,
                ChatWorkflow.classifyRetrievalExecution(failed(), contract));
        var offContract = new ChatWorkflow.RetrievalReleaseContract(
                false, false, false, false, false, true);
        assertEquals(ChatWorkflow.RetrievalExecution.NOT_REQUESTED,
                ChatWorkflow.classifyRetrievalExecution(null, offContract));
        var disabledContract = new ChatWorkflow.RetrievalReleaseContract(
                true, true, true, false, true, false);
        assertEquals(ChatWorkflow.RetrievalExecution.NOT_EXECUTED,
                ChatWorkflow.classifyRetrievalExecution(null, disabledContract));
    }

    @Test
    void separatesTerminalProviderFailureAndEmptyEvidenceAtRelease() {
        var request = new ChatWebRetrievalStep.Request("PostgreSQL MVCC", List.of("PostgreSQL MVCC"), 4, 42L,
                new java.util.HashMap<>(Map.of("searchMode", "FORCE_DEEP", "rag.dynamic.route",
                        com.example.lms.gptsearch.decision.DynamicRagRoutePolicy.DynamicRagRoute.GRAPH_RAG)),
                com.example.lms.orchestration.OrchestrationHints.builder().allowWeb(true).build(),
                false, null, false, false);
        var fallback = mock(dev.langchain4j.rag.content.retriever.ContentRetriever.class);
        try {
            for (int status : List.of(401, 403, 429)) {
                TraceStore.clear();
                var attempts = new java.util.concurrent.atomic.AtomicInteger();
                var hits = ChatWebRetrievalStep.run(request, (query, limit, session, metadata) -> {
                    attempts.incrementAndGet();
                    TraceStore.put("web.brave.attempt.runs", List.of(Map.of("httpStatus", status)));
                    return List.of();
                }, fallback, fallback, () -> true);
                assertEquals(1, attempts.get(), "Terminal HTTP " + status + " must not replay the provider");
                assertTrue(hits.isEmpty(), "Terminal HTTP " + status + " must not create fallback evidence");
                assertEquals("terminalProviderReceipt", TraceStore.get("fallback.webOnly.skipped.reason"));
                verifyNoInteractions(fallback);
            }

            var contract = ChatWorkflow.buildRetrievalReleaseContract(new ChatRequestDto(),
                    new ChatRequestDto.RetrievalRequestIntent(true, false), true, false, true);
            var promotion = completedEmpty(0, 0, 0, 0);
            for (var entry : Map.of(
                    ChatWorkflow.LaneOutcome.CONFIRMED_EMPTY, List.of("empty", ""),
                    ChatWorkflow.LaneOutcome.FAILED, List.of("error", "provider_error"),
                    ChatWorkflow.LaneOutcome.EXHAUSTED, List.of("empty", "timeout_or_budget"),
                    ChatWorkflow.LaneOutcome.DISABLED, List.of("disabled", "provider_disabled")).entrySet()) {
                TraceStore.clear();
                TraceStore.put("webSearch.resultState", entry.getValue().get(0));
                TraceStore.put("webSearch.failureClass", entry.getValue().get(1));
                var receipts = ChatWorkflow.currentRetrievalLaneReceipts(new ChatRequestDto(), contract, List.of());
                var web = receipts.web();
                assertEquals(entry.getKey(), web);
                var state = ChatWorkflow.deriveEvidenceReleaseState(promotion, List.of(), false, contract, receipts);
                var release = ChatWorkflow.applyEvidenceReleasePolicy(releasedBase(), state, true, false, false,
                        promotion, contract, receipts);
                assertEquals("HOLD", release.releaseStatus(), web.name());
                assertFalse(release.knowledgeWriteAllowed(), web.name());
                assertTrue(release.releasedEvidence().isEmpty(), web.name());
                assertFalse(release.content().contains("https://"), web.name());
                assertFalse(release.releaseAllowed(), web.name());
                assertTrue(release.evidencePolicyApplied(), web.name());
                if (web == ChatWorkflow.LaneOutcome.CONFIRMED_EMPTY) {
                    assertEquals(ChatWorkflow.EvidenceReleaseState.CONFIRMED_EMPTY, state);
                    assertEquals("evidence_required_empty", release.reasonCode());
                    assertEquals("evidence_needed", release.content());
                } else {
                    assertEquals(ChatWorkflow.EvidenceReleaseState.METADATA_INCOMPLETE, state, web.name());
                    assertEquals("evidence_release_metadata_incomplete", release.reasonCode(), web.name());
                    assertEquals("evidence_needed: attribution unavailable / verify retrieval evidence",
                            release.content(), web.name());
                }
            }
        } finally {
            TraceStore.clear();
        }
    }

    @Test
    void requestedButDisabledSourceAndAttributionFailureDoNotProveProviderFailure() {
        var disabled = new ChatWorkflow.RetrievalReleaseContract(true, true, true, false, true, false);
        assertNotEquals(ChatWorkflow.RetrievalExecution.EXECUTION_FAILED,
                ChatWorkflow.classifyRetrievalExecution(null, disabled));
        assertNotEquals(ChatWorkflow.RetrievalExecution.EXECUTION_FAILED,
                ChatWorkflow.classifyRetrievalExecution(failed(), ragOnlyContract()));
        assertEquals(ChatWorkflow.RetrievalExecution.METADATA_GAP,
                ChatWorkflow.classifyRetrievalExecution(null, ragOnlyContract()));
    }

    @Test
    void documentScopePolicyDetectsBoundAndGeneralQueries() {
        assertTrue(DocumentScopeQuestionPolicy.isDocumentScopeBound(
                "\ucca8\ubd80 \ubb38\uc11c\ub9cc \uadfc\uac70\ub85c \ub2f5\ud574\uc918", 0));
        assertTrue(DocumentScopeQuestionPolicy.isDocumentScopeBound(
                "\uc774 \ubb38\uc11c\ub97c \uc694\uc57d\ud574\uc918", 1));
        assertFalse(DocumentScopeQuestionPolicy.isDocumentScopeBound(
                "\uc774 \ubb38\uc11c\ub97c \uc694\uc57d\ud574\uc918", 0));
        assertTrue(DocumentScopeQuestionPolicy.isDocumentScopeBound(
                "based only on the attached document, what is the total?", 0));
        assertFalse(DocumentScopeQuestionPolicy.isDocumentScopeBound(
                "\ube44\uac00 \uc624\ub294 \uc774\uc720\ub97c \uc124\uba85\ud574\uc918", 0));
        assertFalse(DocumentScopeQuestionPolicy.isDocumentScopeBound(
                "\ubb38\uc11c \uc791\uc131\ubc95\uc744 \uc54c\ub824\uc918", 0));
    }

    @ParameterizedTest
    @ValueSource(booleans = {true, false})
    void exactJsonContractPreservesBodyWhileProseStillAppendsEvidence(boolean exactOutput) throws Exception {
        MemoryHoldFixture fixture = memoryHoldFixture();
        String query = exactOutput
                ? "Return ONLY JSON: {\"correct\":true|false,\"citationCorrect\":true|false|null}."
                : "Explain the synthetic fixture with sources.";
        String answer = "{\"correct\":true,\"citationCorrect\":null}";
        String footer = "\n\n---\n### Sources\n- https://example.org/synthetic";
        var promotedEvidence = List.of(evidence("W1", "WEB", "https://example.org/synthetic", null));
        assertEquals(exactOutput,
                com.example.lms.service.answer.ExactOutputContractGuard.suppressesExpansion(query));
        when(fixture.attribution().appendFinalEvidenceAppendix(anyString(), anyList()))
                .thenAnswer(invocation -> invocation.<String>getArgument(0) + footer);
        clearWorkflowState();
        try {
            String result = ReflectionTestUtils.invokeMethod(fixture.workflow(), "appendFinalEvidenceOnce",
                    answer, List.of(), List.of(), query, fixture.attribution(), promotedEvidence);
            if (exactOutput) {
                assertEquals(answer, result);
                new com.fasterxml.jackson.databind.ObjectMapper()
                        .enable(com.fasterxml.jackson.databind.DeserializationFeature.FAIL_ON_TRAILING_TOKENS)
                        .readTree(result);
                verify(fixture.attribution(), never()).appendFinalEvidenceAppendix(anyString(), anyList());
                assertEquals("exact_output_contract", TraceStore.get("rag.evidence.appendix.skipped"));
            } else {
                assertEquals(answer + footer, result);
                verify(fixture.attribution(), times(1)).appendFinalEvidenceAppendix(answer, promotedEvidence);
            }
        } finally {
            clearWorkflowState();
        }
    }

    @Test
    void emptyPromotedEvidenceDoesNotLeakRawCandidateSources() throws Exception {
        MemoryHoldFixture fixture = memoryHoldFixture();
        String query = "Explain the synthetic fixture with sources.";
        String answer = "Prose answer body without citations.";
        String leakW1 = "https://candidate-leak.example/w1";
        String leakW2 = "https://candidate-leak.example/w2";
        var rawWeb = List.of(
                dev.langchain4j.rag.content.Content.from(dev.langchain4j.data.segment.TextSegment.from(
                        "synthetic raw web body one",
                        dev.langchain4j.data.document.Metadata.from(Map.of("url", leakW1, "kind", "WEB")))),
                dev.langchain4j.rag.content.Content.from(dev.langchain4j.data.segment.TextSegment.from(
                        "synthetic raw web body two",
                        dev.langchain4j.data.document.Metadata.from(Map.of("url", leakW2, "kind", "WEB")))));
        clearWorkflowState();
        try {
            String result = ReflectionTestUtils.invokeMethod(fixture.workflow(), "appendFinalEvidenceOnce",
                    answer, rawWeb, List.of(), query, fixture.attribution(), List.of());
            assertEquals(answer, result, "empty promoted evidence must not leak raw candidate sources");
            assertFalse(result.contains("Sources"), "raw candidates must not produce a Sources appendix");
            assertFalse(result.contains(leakW1), "raw candidate URL must not leak");
            assertFalse(result.contains(leakW2), "raw candidate URL must not leak");
            assertEquals("no_promoted_evidence", TraceStore.get("rag.evidence.appendix.skipped"));
            verify(fixture.attribution(), never()).appendFinalEvidenceAppendix(anyString(), anyList());
        } finally {
            clearWorkflowState();
        }
    }

    @Test
    void releasedProviderCompletionRetainsMetadataFromTheValidatedResponse() {
        var result = workflowWithCompletion(verifiedResponsesCompletion(
                "{\"status\":\"completed\",\"id\":\"resp_receipt_fixture\",\"model\":\"observed-fixture-model\","
                + "\"output_text\":\"Rain forms when water vapor condenses into droplets.\","
                + "\"usage\":{\"input_tokens\":13,\"output_tokens\":9,\"total_tokens\":22}}"), false);
        Object receipt = providerCompletion(result);
        assertNotNull(receipt);
        assertEquals("resp_receipt_fixture", ReflectionTestUtils.invokeMethod(receipt, "providerResponseId"));
        assertEquals("observed-fixture-model", ReflectionTestUtils.invokeMethod(receipt, "observedModel"));
        assertEquals(dev.langchain4j.model.output.FinishReason.STOP,
                ReflectionTestUtils.invokeMethod(receipt, "finishReason"));
        dev.langchain4j.model.output.TokenUsage usage = ReflectionTestUtils.invokeMethod(receipt, "usage");
        assertNotNull(usage);
        assertEquals(22, usage.totalTokenCount());
    }

    @Test
    void plainStopWithTextCannotProveProviderCompletion() {
        var response = ChatResponse.builder()
                .aiMessage(AiMessage.from("Rain forms when water vapor condenses into droplets."))
                .id("resp_unverified_fixture").modelName("observed-fixture-model")
                .finishReason(dev.langchain4j.model.output.FinishReason.STOP).build();
        assertNull(providerCompletion(workflowWithCompletion(response, false)));
    }

    @Test
    void replacedAnswerCannotInheritProviderCompletion() {
        var response = verifiedResponsesCompletion(
                "{\"status\":\"completed\",\"id\":\"resp_replaced_fixture\",\"model\":\"observed-fixture-model\","
                + "\"output_text\":\"Rain forms when water vapor condenses into droplets.\"}");
        var result = workflowWithCompletion(response, true);
        assertTrue(result.content().contains("Replacement text"));
        assertNull(providerCompletion(result));
    }

    @Test
    void stitchedStopCannotProveSingleProviderCompletion() throws Exception {
        var complete = verifiedResponsesCompletion(
                "{\"status\":\"completed\",\"id\":\"resp_tail_fixture\",\"model\":\"observed-fixture-model\","
                + "\"output_text\":\"condenses into droplets.\"}");
        var initial = ChatResponse.builder().aiMessage(AiMessage.from("Rain forms when water vapor "))
                .finishReason(dev.langchain4j.model.output.FinishReason.LENGTH).build();
        var calls = new java.util.concurrent.atomic.AtomicInteger();
        ChatModel model = new ChatModel() {
            @Override public ChatResponse doChat(dev.langchain4j.model.chat.request.ChatRequest request) {
                return calls.incrementAndGet() == 1 ? initial : complete;
            }
        };
        clearWorkflowState();
        try {
            var stitched = com.example.lms.llm.TimedChatModelCaller.chatResponse(model,
                    List.of(dev.langchain4j.data.message.UserMessage.from("Why does rain form?")),
                    java.time.Duration.ofSeconds(5), "chat_draft", "gpt-5.6-sol", null, null);
            assertEquals(2, calls.get());
            assertEquals(dev.langchain4j.model.output.FinishReason.STOP, stitched.finishReason());
            assertEquals("resp_tail_fixture", stitched.id());
            assertEquals("Rain forms when water vapor condenses into droplets.", stitched.aiMessage().text());
            assertNull(providerCompletion(workflowWithCompletion(stitched, false)));
        } finally {
            clearWorkflowState();
        }
    }

    @Test
    void cancellationDuringFinalizationWithholdsCompletion() {
        var response = verifiedResponsesCompletion(
                "{\"status\":\"completed\",\"model\":\"observed-fixture-model\","
                + "\"output_text\":\"Rain forms when water vapor condenses into droplets.\"}");
        var budget = new com.abandonware.ai.addons.budget.TimeBudget(10_000L);
        var result = workflowWithCompletion(response, false, budget);
        assertTrue(budget.cancelled());
        assertNull(providerCompletion(result));
    }

    @Test
    void responsesTerminalStatesKeepTheirExistingFailureTypes() {
        var statuses = Map.of(
                "{\"status\":\"incomplete\",\"output_text\":\"Incomplete text\","
                + "\"incomplete_details\":{\"reason\":\"max_output_tokens\"}}", "output_limit_reached",
                "{\"status\":\"completed\",\"output_text\":\"Refused text\","
                + "\"output\":[{\"content\":[{\"type\":\"refusal\"}]}]}", "refusal",
                "{\"status\":\"cancelled\",\"output_text\":\"Cancelled text\"}", "responses_cancelled",
                "{\"output_text\":\"Unknown terminal text\"}", "responses_contract_error");
        for (var scenario : statuses.entrySet()) {
            var failure = org.junit.jupiter.api.Assertions.assertThrows(
                    com.example.lms.llm.gateway.LlmResponseTerminalException.class,
                    () -> verifiedResponsesCompletion(scenario.getKey()));
            assertEquals(scenario.getValue(), failure.reasonCode());
        }
    }

    @Test
    void completedEnvelopeWithCodeLessErrorRetainsTextWithoutProof() {
        var response = verifiedResponsesCompletion(
                "{\"status\":\"completed\",\"model\":\"observed-model\",\"output_text\":\"fixture answer\","
                + "\"error\":{\"message\":\"fixture error\"}}");
        assertEquals("fixture answer", response.aiMessage().text());
        assertEquals(dev.langchain4j.model.output.FinishReason.STOP, response.finishReason());
        assertFalse(ai.abandonware.nova.orch.llm.OpenAiResponsesChatModel.hasVerifiedTextCompletion(response));
    }

    @Test
    void explicitNullTerminalFieldsStillAllowProof() {
        var response = verifiedResponsesCompletion(
                "{\"status\":\"completed\",\"model\":\"observed-model\",\"output_text\":\"fixture answer\","
                + "\"error\":null,\"incomplete_details\":null}");
        assertEquals("fixture answer", response.aiMessage().text());
        assertEquals("observed-model", response.modelName());
        assertTrue(ai.abandonware.nova.orch.llm.OpenAiResponsesChatModel.hasVerifiedTextCompletion(response));
    }

    @Test
    void missingBlankOrUnknownObservedModelCannotProveCompletion() {
        String base = "{\"status\":\"completed\",\"output_text\":\"fixture answer\"";
        org.junit.jupiter.api.Assertions.assertAll(
                () -> assertUnverifiedModelResponse(base + "}"),
                () -> assertUnverifiedModelResponse(base + ",\"model\":null}"),
                () -> assertUnverifiedModelResponse(base + ",\"model\":\" \"}"),
                () -> assertUnverifiedModelResponse(base + ",\"model\":\"UnKnOwN\"}"));
    }

    private static void assertUnverifiedModelResponse(String json) {
        var response = verifiedResponsesCompletion(json);
        assertEquals("fixture answer", response.aiMessage().text());
        assertEquals(dev.langchain4j.model.output.FinishReason.STOP, response.finishReason());
        assertFalse(ai.abandonware.nova.orch.llm.OpenAiResponsesChatModel.hasVerifiedTextCompletion(response));
    }

    private static Object providerCompletion(ChatResult result) {
        // The same test compiles against both the original and the new result record.
        try {
            return ChatResult.class.getMethod("providerCompletion").invoke(result);
        } catch (NoSuchMethodException missingOnBaseline) {
            return null;
        } catch (ReflectiveOperationException failure) {
            throw new AssertionError(failure);
        }
    }

    private static ChatResponse verifiedResponsesCompletion(String json) {
        var adapter = new ai.abandonware.nova.orch.llm.OpenAiResponsesChatModel(
                "http://127.0.0.1:1/v1", "fixture", "requested-fixture-model", 1000L);
        return ReflectionTestUtils.invokeMethod(adapter, "oauthResponse", json);
    }

    private static ChatResult workflowWithCompletion(ChatResponse response, boolean replace) {
        return workflowWithCompletion(response, replace, null);
    }

    private static ChatResult workflowWithCompletion(ChatResponse response, boolean replace,
            com.abandonware.ai.addons.budget.TimeBudget budget) {
        MemoryHoldFixture fixture = memoryHoldFixture();
        when(fixture.model().chat(anyList())).thenReturn(response);
        if (replace || budget != null) {
            var processor = mock(FinalAnswerPostProcessor.class);
            when(processor.process(any(FinalAnswerPostProcessor.Request.class))).thenAnswer(invocation -> {
                if (budget != null) budget.cancel();
                return new FinalAnswerPostProcessor.Result(
                        replace ? "Replacement text." : response.aiMessage().text(), replace,
                        "fixture_finalized", null, 0, null, false, null, "fixture_finalized");
            });
            ReflectionTestUtils.setField(fixture.workflow(), "finalAnswerPostProcessor", processor);
        }
        clearWorkflowState();
        if (budget != null) com.abandonware.ai.addons.budget.TimeBudgetContext.set(budget);
        try {
            var request = ChatRequestDto.builder().message("Why does rain form?")
                    .model("release-gate-recording-fake").maxTokens(256)
                    .mode("FACT").memoryMode("EPHEMERAL").searchMode(SearchMode.OFF)
                    .useWebSearch(false).useRag(false).useVerification(false).polish(false)
                    .retrievalRequestIntent(new ChatRequestDto.RetrievalRequestIntent(false, false))
                    .build();
            var result = fixture.workflow().continueChat(request, null,
                    new ChatConversationContext(List.of(), "", List.of(), true));
            verify(fixture.model(), times(1)).chat(anyList());
            return result;
        } finally {
            com.abandonware.ai.addons.budget.TimeBudgetContext.clear();
            clearWorkflowState();
        }
    }

    @Test
    void exactNumericContractSkipsExpansionAndKeepsDraft() {
        MemoryHoldFixture fixture = memoryHoldFixture();
        var lengthVerifier = (com.example.lms.service.answer.LengthVerifierService)
                ReflectionTestUtils.getField(fixture.workflow(), "lengthVerifier");
        var expander = (com.example.lms.service.answer.AnswerExpanderService)
                ReflectionTestUtils.getField(fixture.workflow(), "answerExpander");
        when(lengthVerifier.isShort(anyString(), anyInt())).thenReturn(true);
        when(expander.expandWithLc(anyString(), any(), any()))
                .thenReturn("\ud3b8\uc9d1\ud560 \uc6d0\ubb38\uc774 \ubd80\uc871\ud569\ub2c8\ub2e4.");
        when(fixture.model().chat(anyList())).thenReturn(ChatResponse.builder()
                .aiMessage(AiMessage.from("7")).build());
        clearWorkflowState();
        try {
            ChatRequestDto request = ChatRequestDto.builder()
                    .message("3 + 4\uc758 \ub2f5\uc744 \uc22b\uc790 \ud558\ub098\ub85c\ub9cc \ub2f5\ud574\uc918")
                    .model("release-gate-recording-fake").maxTokens(256)
                    .mode("FACT").memoryMode("EPHEMERAL").searchMode(SearchMode.OFF)
                    .useWebSearch(false).useRag(false).useVerification(false)
                    .retrievalRequestIntent(new ChatRequestDto.RetrievalRequestIntent(false, false))
                    .build();
            ChatResult result = fixture.workflow().continueChat(request, ignored -> List.of());
            verify(expander, never()).expandWithLc(anyString(), any(), any());
            assertEquals("exact_output_contract", TraceStore.get("answer.expansion.skipped"));
            assertNotNull(result.content());
            assertTrue(result.content().contains("7"));
            assertFalse(result.content().contains("\ubd80\uc871\ud569\ub2c8\ub2e4"));
        } finally {
            clearWorkflowState();
        }
    }

    @ParameterizedTest
    @ValueSource(booleans = {true, false})
    void polishToggleControlsExpansionCall(boolean polishEnabled) {
        MemoryHoldFixture fixture = memoryHoldFixture();
        var lengthVerifier = (com.example.lms.service.answer.LengthVerifierService)
                ReflectionTestUtils.getField(fixture.workflow(), "lengthVerifier");
        var expander = (com.example.lms.service.answer.AnswerExpanderService)
                ReflectionTestUtils.getField(fixture.workflow(), "answerExpander");
        when(lengthVerifier.isShort(anyString(), anyInt())).thenReturn(true);
        when(expander.expandWithLc(anyString(), any(), any()))
                .thenReturn("synthetic expanded answer");
        clearWorkflowState();
        try {
            ChatRequestDto request = ChatRequestDto.builder()
                    .message("\ube44\uac00 \uc624\ub294 \uc774\uc720\ub97c \uc124\uba85\ud574\uc918")
                    .model("release-gate-recording-fake").maxTokens(256)
                    .mode("FACT").memoryMode("EPHEMERAL").searchMode(SearchMode.OFF)
                    .useWebSearch(false).useRag(false).useVerification(false)
                    .retrievalRequestIntent(new ChatRequestDto.RetrievalRequestIntent(false, false))
                    .polish(polishEnabled)
                    .build();
            ChatResult result = fixture.workflow().continueChat(request, ignored -> List.of());
            if (polishEnabled) {
                verify(expander).expandWithLc(anyString(), any(), any());
            } else {
                verify(expander, never()).expandWithLc(anyString(), any(), any());
                assertEquals("polish_disabled", TraceStore.get("answer.expansion.skipped"));
                assertFalse(result.content() != null
                        && result.content().contains("synthetic expanded answer"));
            }
        } finally {
            clearWorkflowState();
        }
    }

    @Test
    void expansionRefusalMarkerKeepsOriginalDraft() {
        clearWorkflowState();
        try {
            var expander = new com.example.lms.service.answer.AnswerExpanderService(
                    new com.example.lms.prompt.StandardPromptBuilder());
            ChatModel model = mock(ChatModel.class);
            when(model.chat(anyList())).thenReturn(ChatResponse.builder()
                    .aiMessage(AiMessage.from("\ud3b8\uc9d1\ud560 \uc6d0\ubb38\uc774 \ubd80\uc871\ud569\ub2c8\ub2e4.")).build());
            var vp = new com.example.lms.service.verbosity.VerbosityProfile(
                    "standard", 20, 256, "enduser", "inline", List.of());
            // 숫자 없는 초안으로 refusal 표식 분기만 검증한다(숫자 초안은 draft_number_dropped가 먼저 잡는다).
            assertNull(expander.expandWithLc("간단한 초안입니다", vp, model));
            assertEquals("expansion_refusal_marker", TraceStore.get("answer.expansion.rejected"));
        } finally {
            clearWorkflowState();
        }
    }

    @Test
    void expansionThatDropsDraftNumberIsRejected() {
        clearWorkflowState();
        try {
            var expander = new com.example.lms.service.answer.AnswerExpanderService(
                    new com.example.lms.prompt.StandardPromptBuilder());
            ChatModel model = mock(ChatModel.class);
            when(model.chat(anyList())).thenReturn(ChatResponse.builder()
                    .aiMessage(AiMessage.from("\uc815\ub2f5\uc740 \uc77c\uacf1\uc774\uba70 \uac04\ub2e8\ud55c \ub367\uc148 \uacb0\uacfc\uc785\ub2c8\ub2e4.")).build());
            var vp = new com.example.lms.service.verbosity.VerbosityProfile(
                    "standard", 20, 256, "enduser", "inline", List.of());
            assertNull(expander.expandWithLc("7", vp, model));
            assertEquals("draft_number_dropped", TraceStore.get("answer.expansion.rejected"));
        } finally {
            clearWorkflowState();
        }
    }

    @Test
    void ambiguousTermFallbackGuidesWithoutWithholdingWhileOfficialGateRemainsStrict() {
        clearWorkflowState();
        try {
            var autoReq = ChatRequestDto.builder().message("로스트가 뭐야?").searchMode(SearchMode.AUTO).build();
            assertTrue(NoEvidenceChatFallback.allowsNonBlockingAutoConceptRelease(autoReq, autoReq.getMessage(), false, false));
            assertFalse(NoEvidenceChatFallback.allowsNonBlockingAutoConceptRelease(
                    autoReq.toBuilder().mode("STRICT").build(), "로스트가 뭐야?", false, false));
            assertFalse(NoEvidenceChatFallback.allowsNonBlockingAutoConceptRelease(autoReq, "공식 출처 example.org를 인용해줘", false, false));

            var result = NoEvidenceChatFallback.orEvidenceFallback(
                    "로스트가 뭐야?", "model", false, List.of(), List.of(), List.of(), "", List.of(), null);
            assertTrue(result.content().contains("로스트"));
            assertTrue(result.content().contains("미확인"));
            assertFalse(result.content().contains("확정 답변은 제한됩니다"));
        } finally {
            clearWorkflowState();
        }
    }
}
