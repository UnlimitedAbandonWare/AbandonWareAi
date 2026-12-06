package com.example.lms.service;

import com.example.lms.service.postprocess.OutputSanitizer;
import com.example.lms.util.QueryTypeHeuristics;
import org.junit.jupiter.api.Test;

import java.util.List;

import static org.junit.jupiter.api.Assertions.*;

class FollowUpTopicCarryoverHelperTest {
    @Test
    void aStandaloneUnderstandingAcknowledgementUsesOnlyTheLocalSocialPath() {
        var request = com.example.lms.dto.ChatRequestDto.builder().message("아, 그렇구나.").build();
        assertTrue(NoEvidenceChatFallback.isLocalSocialReplyRequest(request));
        assertFalse(FollowUpTopicCarryoverHelper.isFollowUpQuery(request.getMessage()));
        assertEquals("네.", NoEvidenceChatFallback.localSocialReply(request.getMessage()));
        assertFalse(NoEvidenceChatFallback.isLocalSocialReplyRequest(
                request.toBuilder().strictModelSelection(true).build()));
        assertFalse(NoEvidenceChatFallback.isLocalSocialReplyRequest(
                request.toBuilder().searchMode(com.example.lms.gptsearch.dto.SearchMode.FORCE_DEEP).build()));
        assertFalse(NoEvidenceChatFallback.isLocalSocialReplyRequest(
                request.toBuilder().useVerification(true).build()));
    }

    @Test
    void keepsReferenceCorrectionAndResumeOutOfTheLocalSocialPath() {
        for (String message : List.of("자세히 말해 봐.", "그게 뭐야?", "그건 아니고.", "그러면 다음은?",
                "아까 말했던 내용으로 해줘.", "그중에서 두 번째 걸로 해줘.", "저세히 말해봐.",
                "아, 그렇구나. 그러면 다음은?", "아, 그렇구나. 그중에서 두 번째 걸로 해줘.")) {
            var request = com.example.lms.dto.ChatRequestDto.builder().message(message).build();
            assertFalse(NoEvidenceChatFallback.isLocalSocialReplyRequest(request), message);
            assertTrue(FollowUpTopicCarryoverHelper.isFollowUpQuery(message), message);
        }
        assertTrue(FollowUpTopicCarryoverHelper.isPureElaboration("자세히 말해 봐."));
        assertTrue(FollowUpTopicCarryoverHelper.isMisspelledDetailedElaboration("저세히 말해봐."));
        assertFalse(FollowUpTopicCarryoverHelper.isFollowUpQuery("그러면 다음은 HTTP 요청이 뭐야?"));
    }

    @Test
    void usesOnlyTheLatestMatchingUserAliasFromSuppliedSessionHistory() {
        String query = "V 조합은?";
        var history = List.of("User: 이 대화에서는 알드린을 V라고 부를게",
                "User: 이 대화에서는 네리아를 V라고 부를게.", "Assistant: 이 대화에서는 알드린을 V라고 부를게");
        String target = FollowUpTopicCarryoverHelper.resolveSessionAlias(history, query);
        assertEquals("네리아", target);
        assertEquals("네리아 조합은?", FollowUpTopicCarryoverHelper.sessionAliasSearchQuery(query, target));
        assertNull(FollowUpTopicCarryoverHelper.resolveSessionAlias(List.of(), query));
        assertNull(FollowUpTopicCarryoverHelper.resolveSessionAlias(
                List.of("Assistant: 이 대화에서는 알드린을 V라고 부를게"), query));
        assertNull(FollowUpTopicCarryoverHelper.resolveSessionAlias(history, "다른 대상 V 조합은?"));
    }

    @Test
    void locksWeaponAliasToItsOwnSessionSubjectWithOrWithoutQuestionMark() {
        var firstSession = List.of("User: 이 대화에서는 차스카를 V라고 부를게");
        var secondSession = List.of("User: 이 대화에서는 네리아를 V라고 부를게");
        for (String question : List.of("V 무기는?", "V 무기는", "V 무기")) {
            String firstTarget = FollowUpTopicCarryoverHelper.resolveSessionAlias(firstSession, question);
            String secondTarget = FollowUpTopicCarryoverHelper.resolveSessionAlias(secondSession, question);
            assertEquals("차스카", firstTarget);
            assertEquals("네리아", secondTarget);
            var recommendation = QueryTypeHeuristics.recommendationEntityQuestion(
                    FollowUpTopicCarryoverHelper.sessionAliasSearchQuery(question, firstTarget));
            assertNotNull(recommendation);
            assertEquals("차스카", recommendation.subject().name());
            assertEquals("차스카 추천 무기", recommendation.searchTerms());
        }
        assertNull(FollowUpTopicCarryoverHelper.resolveSessionAlias(List.of(), "V 무기는?"));
        assertFalse(FollowUpTopicCarryoverHelper.isSessionAliasReference("V 무기를 다른 대상의 무기와 비교해줘"));
    }

    @Test
    void latestUserCorrectionSurvivesEllipticalFollowUpsAndAnOldAnchor() {
        for (String correction : List.of("알드린이 아니라 네리아야", "알드린 말고 네리아",
                "알드린은 아니고 네리아", "알드린을 빼고 네리아로")) {
            var history = List.of("User: 알드린이 누구냐?", "Assistant: 알드린을 소개합니다.",
                    "User: " + correction, "Assistant: 알드린을 기준으로 답합니다.", "User: 자세히");
            assertEquals("네리아", FollowUpTopicCarryoverHelper.extractTopicFromHistory(history, "그럼 조합은?"));
            assertEquals("네리아", FollowUpTopicCarryoverHelper.resolveEffectiveCarrySubject(
                    "걔 무기는?", null, history, "알드린"));
        }
    }

    @Test
    void newerExplicitTargetEndsAnOlderCorrection() {
        var history = List.of("User: 알드린이 아니라 네리아야",
                "User: 그럼 벨도라랑 좋은 조합 알려줘", "Assistant: 안내합니다");
        assertNull(FollowUpTopicCarryoverHelper.recentUserCorrection(history, "자세히"));
        assertEquals("벨도라", FollowUpTopicCarryoverHelper.extractTopicFromHistory(history, "자세히"));
    }

    @Test
    void bareRecommendationFollowUpUsesOnlyTheLatestCompatibleUserSubject() {
        var history = List.of("User: 알드린이 아니라 네리아야",
                "User: 원신에서 벨도라랑 좋은 조합이 뭐냐", "Assistant: 다른대상을 참고하세요.",
                "User: 자세히");
        var carried = FollowUpTopicCarryoverHelper.recentRecommendationSubject(history, "그럼 조합은?");
        assertEquals("원신 벨도라", carried.searchTerms());
        assertEquals(carried, FollowUpTopicCarryoverHelper.recentRecommendationSubject(history, "그럼 조합은"));
        assertNull(FollowUpTopicCarryoverHelper.recentRecommendationSubject(history, "그럼 새이름은?"));
        assertNull(FollowUpTopicCarryoverHelper.recentRecommendationSubject(List.of(
                "Assistant: 원신에서 벨도라랑 좋은 조합이 뭐냐"), "그럼 조합은?"));
        assertNull(FollowUpTopicCarryoverHelper.recentRecommendationSubject(List.of(
                "User: 원신에서 벨도라랑 좋은 조합이 뭐냐", "User: 이번엔 브라우저 설정을 설명해 줘"),
                "그럼 조합은?"));
        assertNull(FollowUpTopicCarryoverHelper.recentRecommendationSubject(List.of(
                "User: 원신에서 벨도라랑 좋은 조합이 뭐냐", "User: 그럼 브라우저 설정을 설명해 줘"),
                "그럼 조합은?"));
    }

    @Test
    void pureElaborationDoesNotBecomeTheNextTurnTopic() {
        for (String detail : List.of("자세히 말해봐.", "구체적으로 알려 봐", "Tell me more.")) {
            assertTrue(FollowUpTopicCarryoverHelper.isFollowUpQuery(detail));
            assertEquals("태양광", FollowUpTopicCarryoverHelper.extractTopicFromHistory(
                    List.of("User: 태양광 발전 원리는?", "User: " + detail), "그건 왜?"));
        }
    }

    @Test
    void fixedVerificationNoticesCannotBecomeFollowUpTopics() {
        var notice = "[검증 미완료 · 확인 범위 안내]\n현재 자료로는 질문의 구체적인 사실이나 관계를 확정할 수 없습니다. "
                + "확인되지 않은 이름이나 수치를 추측하지 않겠습니다.";
        var bindingNotice = "답변의 주장과 출처를 근거 문장까지 연결해 확인하지 못했습니다. "
                + "확인할 항목과 해당 원문 링크를 알려 주시면 그 범위에서 다시 살펴볼 수 있습니다.";
        var namedBindingNotice = "‘로베나’에 대한 추천은 원문 근거로 확인하지 못했어요.";
        assertEquals("Lynora", FollowUpTopicCarryoverHelper.extractTopicFromHistory(List.of(
                "User: Lynora가 뭐냐?", "Assistant: " + notice, "User: 자세히 말해봐.",
                "Assistant: " + bindingNotice, "Assistant: " + namedBindingNotice,
                "User: Tell me more."), "구체적으로 알려 봐"));
        assertNull(FollowUpTopicCarryoverHelper.extractTopicFromHistory(
                List.of("Assistant: " + notice, "Assistant: " + bindingNotice,
                        "Assistant: " + namedBindingNotice), "자세히 말해봐."));
        assertFalse(FollowUpTopicCarryoverHelper.isFailureOrBlankSentinel("검증 미완료라는 말이 무슨 뜻이냐?"));
    }

    @Test
    void detectsFollowUpsAcrossDiverseDomainsAndProtectsTopicShifts() {
        assertTrue(FollowUpTopicCarryoverHelper.isFollowUpQuery("조화가 좋은 캐릭터는 누구냐?"));
        assertTrue(FollowUpTopicCarryoverHelper.isFollowUpQuery("그 캐릭터 무기는 뭐가 좋아?"));
        assertTrue(FollowUpTopicCarryoverHelper.isFollowUpQuery("그럼 전파 속성은 어떻게 돼?"));
        assertTrue(FollowUpTopicCarryoverHelper.isFollowUpQuery("트랜잭션 전파는?"));
        assertTrue(FollowUpTopicCarryoverHelper.isFollowUpQuery("파워 용량은 몇 W 필요해?"));
        assertTrue(FollowUpTopicCarryoverHelper.isFollowUpQuery("What about its power draw?"));

        assertFalse(FollowUpTopicCarryoverHelper.isFollowUpQuery("원신에서 베스나는 누구냐?"));
        assertFalse(FollowUpTopicCarryoverHelper.isFollowUpQuery("RTX 3090 스펙 알려줘"));
        assertFalse(FollowUpTopicCarryoverHelper.isFollowUpQuery("응 고마워"));
        assertFalse(FollowUpTopicCarryoverHelper.isFollowUpQuery(OutputSanitizer.MISSING_BODY_NOTICE));

        assertTrue(FollowUpTopicCarryoverHelper.hasExplicitTopicShift("다른 주제로 파이썬 asyncio 설명해줘", "베스나"));
        assertTrue(FollowUpTopicCarryoverHelper.hasExplicitTopicShift("RTX 4090 성능은?", "RTX 3090"));
        assertFalse(FollowUpTopicCarryoverHelper.hasExplicitTopicShift("조화가 좋은 캐릭터는 누구냐?", "베스나"));
    }

    @Test
    void stripsParticlesAndSkipsFailureSentinelsAcrossFourTopics() {
        assertEquals("원신", FollowUpTopicCarryoverHelper.stripTrailingParticles("원신에서"));
        assertEquals("베스나", FollowUpTopicCarryoverHelper.stripTrailingParticles("베스나는"));
        assertEquals("RTX", FollowUpTopicCarryoverHelper.stripTrailingParticles("RTX를"));
        assertEquals("시계", FollowUpTopicCarryoverHelper.stripTrailingParticles("시계"));

        assertTrue(FollowUpTopicCarryoverHelper.isFailureOrBlankSentinel(OutputSanitizer.MISSING_BODY_NOTICE));
        assertTrue(FollowUpTopicCarryoverHelper.isFailureOrBlankSentinel("The answer body was blank. Please retry."));
        assertTrue(FollowUpTopicCarryoverHelper.isFailureOrBlankSentinel("정보를 찾을 수 없습니다."));
        assertFalse(FollowUpTopicCarryoverHelper.isFailureOrBlankSentinel("베스나는 스네즈나야 겨울군 사령관입니다."));

        List<String> poisonedHistory = List.of(
                "User: 원신에서 베스나는 누구냐?",
                "Assistant: 베스나는 5성 바람 원소 딜러다.",
                "User: 조화가 좋은 캐릭터는 누구냐?",
                "Assistant: " + OutputSanitizer.MISSING_BODY_NOTICE,
                "User: " + OutputSanitizer.MISSING_BODY_NOTICE
        );
        String carried = FollowUpTopicCarryoverHelper.resolveEffectiveCarrySubject(
                "그 캐릭터 무기는?", null, poisonedHistory, null);
        assertEquals("원신", carried);

        assertEquals("Transactional", FollowUpTopicCarryoverHelper.extractTopicFromHistory(
                List.of("User: @Transactional은 어떻게 동작해?", "Assistant: 프록시 기반입니다."),
                "전파 속성은?"));
        assertEquals("RTX 3090", FollowUpTopicCarryoverHelper.extractTopicFromHistory(
                List.of("User: RTX 3090 TDP 알려줘", "Assistant: 약 350W입니다."),
                "파워 용량은?"));
        assertEquals("국민취업지원제도", FollowUpTopicCarryoverHelper.extractTopicFromHistory(
                List.of("User: 국민취업지원제도 신청 자격이 어떻게 돼?"),
                "지원금은 얼마야?"));
    }

    @Test
    void ensureAnchoredPlanRecoversBypassedPlansWithoutForcingTopicShifts() {
        List<String> anchored = FollowUpTopicCarryoverHelper.ensureAnchoredPlan(
                List.of("조화가 좋은 캐릭터는 누구냐?"),
                "조화가 좋은 캐릭터는 누구냐?",
                "베스나",
                1);
        assertEquals(List.of("베스나 조화가 좋은 캐릭터는 누구냐?"), anchored);

        assertEquals("베스나 조화가 좋은 캐릭터는 누구냐?",
                FollowUpTopicCarryoverHelper.anchorFollowUpQuery("베스나 조화가 좋은 캐릭터는 누구냐?", "베스나"));

        assertEquals(List.of("파이썬 asyncio 설명해줘"),
                FollowUpTopicCarryoverHelper.ensureAnchoredPlan(
                        List.of("파이썬 asyncio 설명해줘"),
                        "파이썬 asyncio 설명해줘",
                        null,
                        1));
    }

    @Test
    void preservesMultiWordSubjectsAcrossDomainsAndHandlesImplicitFollowUps() {
        List<String> springHistory = List.of(
                "User: Spring Boot AutoConfiguration은 어떻게 동작해?",
                "Assistant: **Spring Boot AutoConfiguration**은 `@Conditional` 기반으로 동작합니다. [W1][D1]"
        );
        for (String followUp : List.of(
                "자세히 말해봐.", "더 설명해줘", "예시는?", "원리가 뭐야",
                "장단점은?", "어떻게 써?", "Why?", "Tell me more")) {
            assertTrue(FollowUpTopicCarryoverHelper.isFollowUpQuery(followUp), followUp);
            assertFalse(FollowUpTopicCarryoverHelper.hasExplicitTopicShift(
                    followUp, "Spring Boot AutoConfiguration"), followUp);
            assertEquals("Spring Boot AutoConfiguration",
                    FollowUpTopicCarryoverHelper.resolveEffectiveCarrySubject(
                            followUp, null, springHistory, null), followUp);
        }

        List<String> assistantAndMarkdownHistory = List.of(
                "User: 이거 원리가 뭐야?",
                "System: ?MODEL?chatgpt-oauth:gpt-6.2-sol",
                "Assistant: [D1] `ConcurrentHashMap`의 세그먼트/버킷 CAS 동작입니다. [W1]"
        );
        assertEquals("ConcurrentHashMap",
                FollowUpTopicCarryoverHelper.extractTopicFromHistory(
                        assistantAndMarkdownHistory, "장단점은?"));

        assertEquals("슈뢰딩거 방정식", FollowUpTopicCarryoverHelper.extractTopicFromHistory(
                List.of("User: 슈뢰딩거 방정식이 뭐야?"), "예시는?"));
        assertEquals("몬스터 헌터 와일즈", FollowUpTopicCarryoverHelper.extractTopicFromHistory(
                List.of("User: 몬스터 헌터 와일즈 무기는 뭐가 좋아?"), "더 설명해줘"));
        assertEquals("Python GIL", FollowUpTopicCarryoverHelper.extractTopicFromQuery(
                "What's Python's GIL?"));
    }

    @Test
    void bareStoryAttributesUseEarlierUserTopicEvenWhenPriorAnswerWasWithheld() {
        String title = "별빛 기록관";
        List<String> history = List.of("User: " + title + "이 뭐냐?", "Assistant: 정보를 찾을 수 없습니다.",
                "User: 주인공은 누구야?", "Assistant: 정보를 찾을 수 없습니다.");
        for (String query : List.of("주인공은 누구야?", "줄거리는 어떻게 돼?", "처음 방영한 게 언제야?",
                "원작 작가는 누구야?", "그럼 원작 저자는 누구예요?", "줄거리를 좀 더 자세히 알려줘",
                "처음에 언제 방영했어?", "원작은 뭐야?")) {
            assertTrue(FollowUpTopicCarryoverHelper.isFollowUpQuery(query), query);
            assertEquals(title, FollowUpTopicCarryoverHelper.resolveEffectiveCarrySubject(
                    query, null, history, null), query);
            assertNull(FollowUpTopicCarryoverHelper.resolveEffectiveCarrySubject(query, null, List.of(), null), query);
            assertFalse(FollowUpTopicCarryoverHelper.isPriorAttributeFollowUp(query), query);
        }

        for (String query : List.of("라일라는 누구야?", "별의 지도 주인공은 누구야?", "주제 바꿔서 라일라는 누구야?")) {
            assertFalse(FollowUpTopicCarryoverHelper.isFollowUpQuery(query), query);
            assertNull(FollowUpTopicCarryoverHelper.resolveEffectiveCarrySubject(query, null, history, null), query);
        }
    }

    @Test
    void explicitTopicSwitchesDropOldSubjectAcrossAllDomains() {
        List<String> priorHistory = List.of(
                "User: 원신에서 베스나는 누구냐?",
                "Assistant: 베스나는 5성 바람 원소 한손검 딜러입니다. [W1]"
        );

        assertTrue(FollowUpTopicCarryoverHelper.hasExplicitTopicShift("그럼 파이썬 GIL은 뭐야?", "베스나"));
        assertTrue(FollowUpTopicCarryoverHelper.hasExplicitTopicShift("그럼 도커 네트워크는 뭐야?", "Spring Boot AutoConfiguration"));
        assertTrue(FollowUpTopicCarryoverHelper.hasExplicitTopicShift("주제 바꿔서 자바 GC 설명해줘", "베스나"));
        assertTrue(FollowUpTopicCarryoverHelper.hasExplicitTopicShift("주제 바꿔서 설명해줘", null));
        assertTrue(FollowUpTopicCarryoverHelper.hasExplicitTopicShift("다른 질문인데 양자 얽힘은 뭐야?", null));

        assertNull(FollowUpTopicCarryoverHelper.resolveEffectiveCarrySubject(
                "그럼 파이썬 GIL은 뭐야?", null, priorHistory, "베스나"));
        assertNull(FollowUpTopicCarryoverHelper.resolveEffectiveCarrySubject(
                "주제 바꿔서 설명해줘", null, priorHistory, "베스나"));
        assertNull(FollowUpTopicCarryoverHelper.resolveEffectiveCarrySubject(
                "다른 질문인데 리액트 훅 알려줘", null, priorHistory, "베스나"));
    }
}
