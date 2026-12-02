package com.example.lms.service.guard;

import com.example.lms.search.TraceStore;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;

import java.util.List;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

class EvidenceAwareGuardFollowUpTest {

    @AfterEach
    void tearDown() {
        TraceStore.clear();
    }

    private static EvidenceAwareGuard guardWithDegradeEnabled() {
        EvidenceAwareGuard guard = new EvidenceAwareGuard();
        ReflectionTestUtils.setField(guard, "degradeWeakDraftInsteadOfEscalate", true);
        ReflectionTestUtils.setField(guard, "degradeWeakDraftMinEvidenceQuality", 0.75);
        ReflectionTestUtils.setField(guard, "degradeInconsistentTemplateInsteadOfEscalate", true);
        return guard;
    }

    @Test
    void substantiveFollowUpMatchingSnippetAndNormalizedPunctuatedTitleIsPreserved() {
        EvidenceAwareGuard guard = guardWithDegradeEnabled();
        List<EvidenceAwareGuard.EvidenceDoc> docs = List.of(
                new EvidenceAwareGuard.EvidenceDoc(
                        "https://example.org/spring-tx",
                        "[Spring] @Transactional(Propagation) 가이드",
                        "REQUIRED는 기존 트랜잭션에 참여하고, REQUIRES_NEW는 항상 새 트랜잭션을 시작해 독립적으로 커밋 또는 롤백합니다."),
                new EvidenceAwareGuard.EvidenceDoc(
                        "https://example.org/other-tx",
                        "스프링 부트 데이터베이스 연동 기초",
                        "기본 데이터소스 설정 및 커넥션 풀 구성 개요를 다룹니다."));

        String draft = "Spring의 Transactional 전파 옵션 중 REQUIRED는 기존 트랜잭션이 있으면 그대로 참여하고, "
                + "REQUIRES_NEW는 기존 트랜잭션을 잠시 보류한 뒤 새 트랜잭션을 독립적으로 실행하므로 "
                + "내부 작업 실패 여부가 외부 커밋이나 롤백에 미치는 영향을 분리할 때 사용합니다.";

        EvidenceAwareGuard.Result result = guard.ensureCoverage(draft, docs, null, null, 2, false);
        assertEquals(draft, result.answer);
        assertFalse(result.weakDraftDeferred());
        assertFalse(Boolean.TRUE.equals(TraceStore.get("guard.degradedToEvidence")));
    }

    @Test
    void substantivePolicyFollowUpMatchingOneDetailedSnippetSurvivesWithoutDegradation() {
        EvidenceAwareGuard guard = guardWithDegradeEnabled();
        List<EvidenceAwareGuard.EvidenceDoc> docs = List.of(
                new EvidenceAwareGuard.EvidenceDoc(
                        "https://example.org/work24",
                        "고용24 포털 주요 메뉴 안내",
                        "국민취업지원제도 수급자 중 저소득 구직자는 청년월세지원 또는 주거급여와의 중복 수급 기준을 별도로 확인해야 하며 구직촉진수당과 연계 심사가 진행됩니다."),
                new EvidenceAwareGuard.EvidenceDoc(
                        "https://example.org/faq",
                        "전자정부 로그인 도움말",
                        "간편인증 및 공동인증서 로그인 절차를 설명합니다."));

        String draft = "국민취업지원제도 참여 중에도 별도의 청년월세지원이나 주거급여 연계 여부를 신청할 수 있으며, "
                + "특히 저소득 가구 소득·재산 요건과 구직촉진수당 수급 여부에 따라 중복 제한이나 감액 기준이 달라지므로 "
                + "관할 고용센터 및 지자체 주거복지 창구 기준을 함께 확인해야 합니다.";

        EvidenceAwareGuard.Result result = guard.ensureCoverage(draft, docs, null, null, 2, false);
        assertEquals(draft, result.answer);
        assertFalse(result.weakDraftDeferred());
        assertFalse(Boolean.TRUE.equals(TraceStore.get("guard.degradedToEvidence")));
    }

    @Test
    void genuinelyVagueShortDraftWithZeroCoverageStillDegrades() {
        EvidenceAwareGuard guard = guardWithDegradeEnabled();
        List<EvidenceAwareGuard.EvidenceDoc> docs = List.of(
                new EvidenceAwareGuard.EvidenceDoc(
                        "https://example.org/a",
                        "Inventory handbook",
                        "Equipment must pass calibration and thermal endurance verification before field deployment under standard procedures."),
                new EvidenceAwareGuard.EvidenceDoc(
                        "https://example.org/b",
                        "Maintenance handbook",
                        "Broken controls and safety interlocks must be repaired before resuming automated operations in production environments."),
                new EvidenceAwareGuard.EvidenceDoc(
                        "https://example.org/c",
                        "Compliance checklist",
                        "Supervisors review calibration receipts and maintenance signoffs before authorizing release."));

        String vagueDraft = "There are a few important points.";
        EvidenceAwareGuard.Result deferred = guard.ensureCoverage(vagueDraft, docs, null, null, 2, true);
        assertTrue(deferred.weakDraftDeferred());

        EvidenceAwareGuard.Result degraded = guard.ensureCoverage(vagueDraft, docs, null, null, 2, false);
        assertFalse(degraded.weakDraftDeferred());
        assertTrue(Boolean.TRUE.equals(TraceStore.get("guard.degradedToEvidence")));
    }

    @Test
    void shortKoreanCharacterNameLikeBesnaIsPreservedDuringTitleCoverageMatch() {
        EvidenceAwareGuard guard = guardWithDegradeEnabled();
        List<EvidenceAwareGuard.EvidenceDoc> docs = List.of(
                new EvidenceAwareGuard.EvidenceDoc(
                        "local:character:besna",
                        "원신 신규 캐릭터 베스나(Vesna) 장비 정리",
                        "베스나는 번개/바람 시너지와 추천 무기로 나비의 우화 등 원소 마스터리 계통 무기를 우선 검토합니다."),
                new EvidenceAwareGuard.EvidenceDoc(
                        "https://example.org/notice",
                        "패치 노트 일반 안내",
                        "업데이트 점검 일정을 공지합니다."));

        String draft = "베스나는 스킬 구조상 원소 마스터리와 파티 조화 효율이 중요하며, "
                + "추천 무기로는 전용 무기와 원소 반응을 보조하는 무기군을 상황별로 비교해 선택하는 편이 좋습니다.";

        EvidenceAwareGuard.Result result = guard.ensureCoverage(draft, docs, null, null, 2, false);
        assertEquals(draft, result.answer);
        assertFalse(Boolean.TRUE.equals(TraceStore.get("guard.degradedToEvidence")));
    }

    @Test
    void conciseGroundedTechnicalAnswerAndCaveatedSubstantiveDraftArePreserved() {
        EvidenceAwareGuard guard = guardWithDegradeEnabled();
        List<EvidenceAwareGuard.EvidenceDoc> docs = List.of(
                new EvidenceAwareGuard.EvidenceDoc(
                        "https://example.org/rtx3090",
                        "[Spec] RTX 3090 TDP / 전력 가이드",
                        "RTX 3090의 기본 TDP는 350W이며 정격 750W~850W 이상의 파워 서플라이를 권장합니다."),
                new EvidenceAwareGuard.EvidenceDoc(
                        "https://example.org/psu-index",
                        "컴퓨터 부품 가격 비교 목록",
                        "다양한 브랜드별 파워 서플라이 판매 순위를 제공합니다."));

        String conciseDraft = "NVIDIA RTX 3090의 기본 TDP는 350W이며 정격 750W 이상 파워를 권장합니다.";
        EvidenceAwareGuard.Result conciseResult = guard.ensureCoverage(conciseDraft, docs, null, null, 2, false);
        assertEquals(conciseDraft, conciseResult.answer);
        assertFalse(conciseResult.weakDraftDeferred());

        String substantiveWithOpeningCaveat = "2026년 세부 개편 수치는 현재 검색 자료에서 확인되지 않았으나, 국민취업지원제도 I유형 기본 신청 자격은 다음과 같습니다. "
                + "첫째, 가구원 수별 중위소득 60% 이하이면서 재산 합계액 요건을 충족해야 합니다. "
                + "둘째, 15~69세 구직자 중 최근 2년 이내 취업 경험 또는 선발 기준에 해당하면 고용센터나 고용24를 통해 신청할 수 있습니다.";
        assertFalse(InfoFailurePatterns.looksLikeFailure(substantiveWithOpeningCaveat));
        assertTrue(InfoFailurePatterns.looksLikeFailure("죄송합니다. 요청하신 정보를 찾을 수 없습니다."));
    }
}
