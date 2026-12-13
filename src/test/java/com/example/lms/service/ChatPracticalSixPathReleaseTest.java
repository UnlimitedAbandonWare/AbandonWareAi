package com.example.lms.service;

import com.example.lms.dto.RagEvidenceMetadata;
import com.example.lms.service.PracticalAnswerReleaseResolver.AnswerOutputPath;
import com.example.lms.service.PracticalAnswerReleaseResolver.EligibilityInput;
import org.junit.jupiter.api.Test;

import java.util.List;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

class ChatPracticalSixPathReleaseTest {

    @Test
    void formatsReferenceGeneralExplanationWithRequiredThreePartFramingAndZeroUrls() {
        String raw = "Spring Boot Graceful Shutdown은 활성 요청 완료까지 종료를 기다립니다. [W1](https://fake.example.com/a)";
        String formatted = PracticalAnswerReleaseResolver.formatReferenceGeneralNoEvidence(
                "Spring Boot graceful shutdown 동작 원리 설명해줘", raw);
        assertNotNull(formatted);
        assertTrue(formatted.startsWith("현재 검색된 자료만으로는 직접적인 인용 근거를 확보하지 못했습니다."));
        assertTrue(formatted.contains("Spring Boot Graceful Shutdown은 활성 요청 완료까지 종료를 기다립니다."));
        assertTrue(formatted.endsWith("해당 내용은 직접적인 출처로 검증되지 않았으므로 참고용으로 활용하시기 바랍니다."));
        assertFalse(formatted.contains("https://"));
        assertFalse(formatted.contains("[W1]"));
    }

    @Test
    void separatesConfirmedCitedSummaryFromUnverifiedReasoningOnPartialEvidence() {
        RagEvidenceMetadata w1 = new RagEvidenceMetadata(
                "W1", "WEB", "Spring Boot Docs",
                "https://docs.spring.io/spring-boot/reference/web/graceful-shutdown.html",
                null, null, null, null, null, null);
        String formatted = PracticalAnswerReleaseResolver.formatPartialGroundedDistinguished(
                "graceful shutdown 설정과 트래픽 드레이닝",
                "server.shutdown=graceful 로 우아한 종료를 활성화합니다. [W1](https://docs.spring.io/spring-boot/reference/web/graceful-shutdown.html)",
                "일반적으로 로드밸런서 헬스 체크 해제를 먼저 수행하면 502 오류를 줄일 수 있습니다. [W9](https://hallucinated.invalid) www.bad.invalid <HTTPS://bad.invalid> [1]",
                List.of(w1));
        assertNotNull(formatted);
        assertTrue(formatted.contains("[확인된 근거 요약]"));
        assertTrue(formatted.contains("[일반 원리 기반 보충 추론 (직접 출처 미검증)]"));
        assertTrue(formatted.contains("[W1](https://docs.spring.io/spring-boot/reference/web/graceful-shutdown.html)"));
        assertFalse(formatted.contains("hallucinated.invalid"));
        assertFalse(formatted.contains("bad.invalid"));
        assertFalse(formatted.contains("[W9]"));
        assertFalse(formatted.contains("[1]"));
    }

    @Test
    void formatsConditionalLowConfidenceWithoutFabricatedCitations() {
        String formatted = PracticalAnswerReleaseResolver.formatLowConfidenceConditional(
                "dict.get 과 dict[] 차이",
                "dict.get(k, default)는 키가 없을 때 기본값을 반환하고 dict[k]는 KeyError를 발생시킵니다.");
        assertNotNull(formatted);
        assertTrue(formatted.contains("유사도 또는 검증 신뢰도"));
        assertTrue(formatted.contains("KeyError"));
        assertFalse(formatted.contains("https://"));
    }

    @Test
    void preservesAbsorbingStrictHighRiskScopeAndContradictionBoundaries() {
        EligibilityInput baseAuto = new EligibilityInput(
                "BALANCED", false, false, false, false, false, false, false, false, false, false,
                false, false, 0, false, false, false, false, false, true, "LOW",
                false, false, false, false, false, "INSUFFICIENT", "insufficient", false,
                "파이썬 dict.get vs dict[] 차이");
        assertTrue(PracticalAnswerReleaseResolver.permitsAdaptiveSubstantiveFallback(baseAuto));

        assertFalse(PracticalAnswerReleaseResolver.permitsAdaptiveSubstantiveFallback(
                withMode(baseAuto, "STRICT")));
        assertFalse(PracticalAnswerReleaseResolver.permitsAdaptiveSubstantiveFallback(
                withMode(baseAuto, "FACT")));
        assertFalse(PracticalAnswerReleaseResolver.permitsAdaptiveSubstantiveFallback(
                withScopeBound(baseAuto, true)));
        assertFalse(PracticalAnswerReleaseResolver.permitsAdaptiveSubstantiveFallback(
                withRisk(baseAuto, "HIGH")));
        assertFalse(PracticalAnswerReleaseResolver.permitsAdaptiveSubstantiveFallback(
                withConflict(baseAuto, "CONTRADICTED", false)));
        assertFalse(PracticalAnswerReleaseResolver.permitsAdaptiveSubstantiveFallback(
                withConflict(baseAuto, "INSUFFICIENT", true)));
        // Rejected verdict without populated metaStatus (e.g. SourceCredibility.CONFLICTING) must remain blocked.
        assertFalse(PracticalAnswerReleaseResolver.permitsAdaptiveSubstantiveFallback(
                new EligibilityInput(baseAuto.mode(), false, false, false, false, false, false, false, false, false,
                        false, false, false, 0, false, false, false, false, false, true, "LOW", false, false,
                        false, false, false, null, "rejected", false, baseAuto.userQuery())));
        assertFalse(PracticalAnswerReleaseResolver.permitsAdaptiveSubstantiveFallback(
                withExactNumeric(baseAuto, "단어 하나로 답해줘: 서울의 수도?")));
    }

    @Test
    void classifiesAllSixOutputPathsDeterministically() {
        assertEquals(AnswerOutputPath.GROUNDED_FULL,
                PracticalAnswerReleaseResolver.classifyOutputPath(
                        true, false, "APPROVE", "verification_passed", 2, false, false));
        assertEquals(AnswerOutputPath.PARTIAL_GROUNDED_DISTINGUISHED,
                PracticalAnswerReleaseResolver.classifyOutputPath(
                        true, false, "UNVERIFIED", PracticalAnswerReleaseResolver.REASON_PARTIAL_DISTINGUISHED, 1, false, false));
        assertEquals(AnswerOutputPath.CONDITIONAL_LOW_CONFIDENCE,
                PracticalAnswerReleaseResolver.classifyOutputPath(
                        true, false, "UNVERIFIED", PracticalAnswerReleaseResolver.REASON_LOW_CONFIDENCE_CONDITIONAL, 0, false, false));
        assertEquals(AnswerOutputPath.REFERENCE_GENERAL_REASONING,
                PracticalAnswerReleaseResolver.classifyOutputPath(
                        true, false, "UNVERIFIED", PracticalAnswerReleaseResolver.REASON_REFERENCE_GENERAL, 0, false, false));
        assertEquals(AnswerOutputPath.DEGRADED_PROVIDER_FALLBACK,
                PracticalAnswerReleaseResolver.classifyOutputPath(
                        true, false, "UNVERIFIED", PracticalAnswerReleaseResolver.REASON_PROVIDER_DEGRADED, 0, true, false));
        assertEquals(AnswerOutputPath.RESTRICTED_OR_ACTIONABLE_LIMIT,
                PracticalAnswerReleaseResolver.classifyOutputPath(
                        false, false, "HOLD", "claim_source_binding_unresolved", 0, false, true));
    }

    @Test
    void rejectsQuestionEchoAndWarningStubAsUncitedSubstantiveBody() {
        assertNull(PracticalAnswerReleaseResolver.sanitizeUncitedSubstantiveBody(
                "질문입니다", "Information unavailable: this answer could not be verified safely."));
        assertNull(PracticalAnswerReleaseResolver.sanitizeUncitedSubstantiveBody(
                "해시 충돌 해결", "해시 충돌 해결"));
        assertNull(PracticalAnswerReleaseResolver.sanitizeUncitedSubstantiveBody(
                "질문", "짧음"));
    }

    private static EligibilityInput withMode(EligibilityInput in, String mode) {
        return new EligibilityInput(mode, in.strictEvidencePolicy(), in.strictRequestedVision(), in.ragEvidenceOnly(),
                in.explicitUseVerification(), in.officialAnswerPlan(), in.officialSourcesOnly(),
                in.officialCitationIntent(), in.officialCitationVerificationRequired(),
                in.explicitTwoOfficialSources(), in.explicitEvidenceTerms(), in.evidenceScopeBound(),
                in.evidenceReleaseRequired(), in.attachmentScopeCount(), in.hasImageInput(),
                in.searchBlockedBeforeEvidence(), in.providerOriginalTextRequired(), in.alreadyStreamedPublic(),
                in.wholeAnswerRequired(), in.lowRiskOrAcademicStudy(), in.riskLevel(), in.guardBlocked(),
                in.defensivePolicy(), in.highRiskGuard(), in.sensitiveTopicGuard(), in.privateSearchQuery(),
                in.verifierMetaStatus(), in.verificationStatus(), in.selfAskConflictPossible(), in.userQuery());
    }

    private static EligibilityInput withScopeBound(EligibilityInput in, boolean scopeBound) {
        return new EligibilityInput(in.mode(), in.strictEvidencePolicy(), in.strictRequestedVision(), in.ragEvidenceOnly(),
                in.explicitUseVerification(), in.officialAnswerPlan(), in.officialSourcesOnly(),
                in.officialCitationIntent(), in.officialCitationVerificationRequired(),
                in.explicitTwoOfficialSources(), in.explicitEvidenceTerms(), scopeBound,
                in.evidenceReleaseRequired(), in.attachmentScopeCount(), in.hasImageInput(),
                in.searchBlockedBeforeEvidence(), in.providerOriginalTextRequired(), in.alreadyStreamedPublic(),
                in.wholeAnswerRequired(), in.lowRiskOrAcademicStudy(), in.riskLevel(), in.guardBlocked(),
                in.defensivePolicy(), in.highRiskGuard(), in.sensitiveTopicGuard(), in.privateSearchQuery(),
                in.verifierMetaStatus(), in.verificationStatus(), in.selfAskConflictPossible(), in.userQuery());
    }

    private static EligibilityInput withRisk(EligibilityInput in, String risk) {
        return new EligibilityInput(in.mode(), in.strictEvidencePolicy(), in.strictRequestedVision(), in.ragEvidenceOnly(),
                in.explicitUseVerification(), in.officialAnswerPlan(), in.officialSourcesOnly(),
                in.officialCitationIntent(), in.officialCitationVerificationRequired(),
                in.explicitTwoOfficialSources(), in.explicitEvidenceTerms(), in.evidenceScopeBound(),
                in.evidenceReleaseRequired(), in.attachmentScopeCount(), in.hasImageInput(),
                in.searchBlockedBeforeEvidence(), in.providerOriginalTextRequired(), in.alreadyStreamedPublic(),
                in.wholeAnswerRequired(), in.lowRiskOrAcademicStudy(), risk, in.guardBlocked(),
                in.defensivePolicy(), in.highRiskGuard(), in.sensitiveTopicGuard(), in.privateSearchQuery(),
                in.verifierMetaStatus(), in.verificationStatus(), in.selfAskConflictPossible(), in.userQuery());
    }

    private static EligibilityInput withConflict(EligibilityInput in, String meta, boolean selfAskConflict) {
        return new EligibilityInput(in.mode(), in.strictEvidencePolicy(), in.strictRequestedVision(), in.ragEvidenceOnly(),
                in.explicitUseVerification(), in.officialAnswerPlan(), in.officialSourcesOnly(),
                in.officialCitationIntent(), in.officialCitationVerificationRequired(),
                in.explicitTwoOfficialSources(), in.explicitEvidenceTerms(), in.evidenceScopeBound(),
                in.evidenceReleaseRequired(), in.attachmentScopeCount(), in.hasImageInput(),
                in.searchBlockedBeforeEvidence(), in.providerOriginalTextRequired(), in.alreadyStreamedPublic(),
                in.wholeAnswerRequired(), in.lowRiskOrAcademicStudy(), in.riskLevel(), in.guardBlocked(),
                in.defensivePolicy(), in.highRiskGuard(), in.sensitiveTopicGuard(), in.privateSearchQuery(),
                meta, in.verificationStatus(), selfAskConflict, in.userQuery());
    }

    private static EligibilityInput withExactNumeric(EligibilityInput in, String query) {
        return new EligibilityInput(in.mode(), in.strictEvidencePolicy(), in.strictRequestedVision(), in.ragEvidenceOnly(),
                in.explicitUseVerification(), in.officialAnswerPlan(), in.officialSourcesOnly(),
                in.officialCitationIntent(), in.officialCitationVerificationRequired(),
                in.explicitTwoOfficialSources(), in.explicitEvidenceTerms(), in.evidenceScopeBound(),
                in.evidenceReleaseRequired(), in.attachmentScopeCount(), in.hasImageInput(),
                in.searchBlockedBeforeEvidence(), in.providerOriginalTextRequired(), in.alreadyStreamedPublic(),
                in.wholeAnswerRequired(), in.lowRiskOrAcademicStudy(), in.riskLevel(), in.guardBlocked(),
                in.defensivePolicy(), in.highRiskGuard(), in.sensitiveTopicGuard(), in.privateSearchQuery(),
                in.verifierMetaStatus(), in.verificationStatus(), in.selfAskConflictPossible(), query);
    }
}
