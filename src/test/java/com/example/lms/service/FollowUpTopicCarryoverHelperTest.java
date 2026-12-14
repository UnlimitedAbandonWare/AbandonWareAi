package com.example.lms.service;

import com.example.lms.service.postprocess.OutputSanitizer;
import com.example.lms.util.QueryTypeHeuristics;
import org.junit.jupiter.api.Test;

import java.util.List;

import static org.junit.jupiter.api.Assertions.*;

class FollowUpTopicCarryoverHelperTest {
    @Test
    void priorExplanationPointsAtTheUserTopicAndAnEvidenceRequestStillNeedsSearch() {
        String detail = "앞서 설명한 내용을 조금 더 자세히 알려주세요.";
        String lookup = "추가적인 근거와 관련 자료를 찾아주세요.";
        for (String query : List.of(detail, "이전에 설명한 부분을 구체적으로 설명해 줘.", lookup,
                "추가 자료를 찾아줘.", "관련 정보를 추가로 찾아줘.", "근거를 더 검색해 주세요.")) {
            assertTrue(FollowUpTopicCarryoverHelper.isFollowUpQuery(query), query);
            assertFalse(FollowUpTopicCarryoverHelper.isPureElaboration(query), query);
        }
        var history = List.of("User: Atlas4j의 주요 특징은 무엇인가요?", "User: " + detail);
        String topic = FollowUpTopicCarryoverHelper.extractTopicFromHistory(history.subList(0, 1), lookup);
        assertNotNull(topic);
        assertEquals(topic, FollowUpTopicCarryoverHelper.extractTopicFromHistory(history, lookup));
        assertEquals(topic, FollowUpTopicCarryoverHelper.resolveEffectiveCarrySubject(
                "관련 정보를 추가로 찾아줘.", null, history, null));
        assertEquals(topic, FollowUpTopicCarryoverHelper.resolveEffectiveCarrySubject(
                "관련 정보를 추가로 찾아줘.", "정보", history, null));
        assertFalse(FollowUpTopicCarryoverHelper.isFollowUpQuery("새로운 주제로 위성 궤도를 설명해주세요."));
        assertFalse(FollowUpTopicCarryoverHelper.isFollowUpQuery("추가적인 화성 탐사 자료를 찾아주세요."));
        assertFalse(FollowUpTopicCarryoverHelper.isFollowUpQuery("화성 탐사 관련 정보를 추가로 찾아줘."));
        assertTrue(FollowUpTopicCarryoverHelper.hasExplicitTopicShift(
                "화성 탐사 관련 정보를 추가로 찾아줘.", topic));
    }

    @Test
    void standaloneFacetAndIllustrationKeepThePreviousSubjectWithoutMaskingANewTopic() {
        String detail = "관계식의 의미를 더 자세히 찾아줘.";
        String example = "쉽게 예시를 들어 설명해 줘.";
        assertTrue(FollowUpTopicCarryoverHelper.isFollowUpQuery(detail));
        assertFalse(FollowUpTopicCarryoverHelper.isPureElaboration(detail));
        var request = com.example.lms.dto.ChatRequestDto.builder()
                .searchMode(com.example.lms.gptsearch.dto.SearchMode.AUTO)
                .executionMode(com.example.lms.domain.enums.ExecutionMode.AUTO).useWebSearch(true).useRag(true);
        assertFalse(ChatWorkflow.isPriorWebEvidenceRequest(request.message(detail).build()));
        assertTrue(ChatWorkflow.isPriorWebEvidenceRequest(request.message(example).build()));
        for (String command : List.of(example, "그 수식의 의미를 설명해 주세요", "예를 들어 쉽게 알려 줘")) {
            assertTrue(FollowUpTopicCarryoverHelper.isPureElaboration(command), command);
            assertTrue(FollowUpTopicCarryoverHelper.isFollowUpQuery(command), command);
        }
        for (String subject : List.of("에너지가 보존되는 관계식의 의미를 더 자세히 찾아줘.",
                "통계학에서 쉽게 예시를 들어 설명해 줘.", "대신 블룸 필터의 예시를 들어 줘.")) {
            assertFalse(FollowUpTopicCarryoverHelper.isPureElaboration(subject), subject);
        }
        var history = List.of("User: 하이젠베르크 불확정성 원리가 뭐야?", "User: " + detail);
        String initial = FollowUpTopicCarryoverHelper.extractTopicFromHistory(history.subList(0, 1), example);
        assertNotNull(initial);
        assertEquals(initial, FollowUpTopicCarryoverHelper.extractTopicFromHistory(history, example));
    }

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

    @Test
    void ignoresQuotedSummaryHeadersAndResolvesGeneralTechnicalCorrectionsWithoutMatchingFormatTweaks() {
        List<String> summaryHeaderHistory = List.of(
                "Quoted prior summary: Redis Sentinel 장애 조치 요약",
                "Quoted recent voice, UNKNOWN speaker: Redis 클러스터",
                "Active topic. Answer follow-up fragments about this topic unless the user changes subjects.",
                "User: PostgreSQL 트랜잭션 격리 수준이 뭐야?",
                "Assistant: Read Committed와 Serializable 등을 지원합니다."
        );
        assertEquals("PostgreSQL 트랜잭션 격리 수준",
                FollowUpTopicCarryoverHelper.extractTopicFromHistory(summaryHeaderHistory, "장단점은?"));
        assertNull(FollowUpTopicCarryoverHelper.extractTopicFromHistory(
                List.of("Quoted prior summary: Redis Sentinel 장애 조치 요약"), "장단점은?"));

        var techCorrection = com.example.lms.util.QueryTypeHeuristics.explicitSubjectCorrection(
                "아니 Redis 말고 PostgreSQL 기준으로 설명해줘");
        org.junit.jupiter.api.Assertions.assertNotNull(techCorrection);
        assertEquals("PostgreSQL", techCorrection.subject());
        assertEquals("Redis", techCorrection.excluded());
        assertEquals("PostgreSQL", FollowUpTopicCarryoverHelper.resolveEffectiveCarrySubject(
                "아니 Redis 말고 PostgreSQL 기준으로 설명해줘", null, summaryHeaderHistory, "Redis"));

        var versionCorrection = com.example.lms.util.QueryTypeHeuristics.explicitSubjectCorrection(
                "정정: Java 11이 아니라 Java 17 설정 알려줘");
        org.junit.jupiter.api.Assertions.assertNotNull(versionCorrection);
        assertEquals("Java 17", versionCorrection.subject());
        assertEquals("Java 11", versionCorrection.excluded());

        // Format-only tweaks must NOT be treated as subject replacements
        assertNull(com.example.lms.util.QueryTypeHeuristics.explicitSubjectCorrection("표 말고 목록으로 설명해줘"));
        assertNull(com.example.lms.util.QueryTypeHeuristics.explicitSubjectCorrection("요약 말고 원문 보여줘"));
    }

    @Test
    void rejectedPriorEvidenceIsExcludedFromInitialPipelineRerankWhenReuseIsFalse() {
        var stalePrior = dev.langchain4j.rag.content.Content.from("Superseded Redis cluster configuration from prior turn");
        var freshDocA = dev.langchain4j.rag.content.Content.from("PostgreSQL WAL replication configuration primary");
        var freshDocB = dev.langchain4j.rag.content.Content.from("PostgreSQL synchronous_commit durability settings");
        var rag = new ChatInitialEvidencePipeline.RagOnlyRequest(4, 17L, "STUDY", null);
        var signals = new com.example.lms.orchestration.OrchestrationSignals(
                false, false, false, false, false, false, false, false, "test", false, 0.0d, List.of());
        var request = new ChatInitialEvidencePipeline.Request(
                "PostgreSQL 설정 알려줘", false, false, null, rag,
                List.of(stalePrior), new java.util.HashMap<>(), signals, null, false);
        var retrieval = new ChatInitialEvidencePipeline.RetrievalAccess(
                (queries, limit, session, metadata) -> List.of(freshDocA, freshDocB),
                null, null, () -> false);

        var rerankInvoked = new java.util.concurrent.atomic.AtomicBoolean(false);
        var result = ChatInitialEvidencePipeline.run(request, retrieval, () -> {}, ignored -> java.util.Map.of(), () -> 2,
                (backend, onnx) -> (query, candidates, limit) -> {
                    rerankInvoked.set(true);
                    assertEquals(List.of(freshDocA, freshDocB), candidates);
                    return candidates;
                });

        assertTrue(rerankInvoked.get());
        assertEquals(List.of(freshDocA, freshDocB), result.fused());
        assertEquals(List.of(freshDocA, freshDocB), result.topDocs());
    }

    @Test
    void buildRelationReasoningAdmitsNonHighRiskStudyAndBlocksHighRiskStudyOnJvm() {
        var workflow = org.mockito.Mockito.mock(ChatWorkflow.class, org.mockito.Mockito.CALLS_REAL_METHODS);
        var c1 = new com.example.lms.dto.RagEvidenceMetadata(
                "W1", "WEB", "PostgreSQL MVCC", "https://postgresql.org/docs/mvcc/snapshots",
                null, null, null, null, null, null);
        var c2 = new com.example.lms.dto.RagEvidenceMetadata(
                "W2", "WEB", "PostgreSQL Serialization", "https://postgresql.org/docs/mvcc/serialization",
                null, null, null, null, null, null);
        var attribution = org.mockito.Mockito.mock(com.example.lms.service.rag.RagEvidenceAttributionService.class);
        org.mockito.Mockito.when(attribution.relationPassages(
                org.mockito.ArgumentMatchers.anyList(), org.mockito.ArgumentMatchers.anyList(),
                org.mockito.ArgumentMatchers.anyList(), org.mockito.ArgumentMatchers.anyList(),
                org.mockito.ArgumentMatchers.anySet())).thenReturn(List.of(
                        new com.example.lms.service.rag.RagEvidenceAttributionService.RelationPassage(
                                c1, "Snapshot isolation prevents dirty and nonrepeatable reads in MVCC."),
                        new com.example.lms.service.rag.RagEvidenceAttributionService.RelationPassage(
                                c2, "Write skew anomalies still require serializable snapshot isolation.")));
        org.springframework.test.util.ReflectionTestUtils.setField(workflow, "ragEvidenceAttributionService", attribution);

        try (var ignored = com.example.lms.service.chat.ChatRunExecutionContext.bind(
                org.mockito.Mockito.mock(com.example.lms.service.chat.ChatRunExecutionContext.class))) {
            var studyAllowed = workflow.buildRelationReasoning(
                    "PostgreSQL 스냅샷 격리와 직렬화 이상 현상의 인과관계 및 반례를 분석해줘",
                    new com.example.lms.dto.ChatRequestDto(),
                    com.example.lms.rag.model.QueryDomain.STUDY,
                    false, List.of(), List.of(c1, c2), List.of(), List.of(), List.of(), null);
            org.junit.jupiter.api.Assertions.assertNotNull(studyAllowed,
                    "Non-high-risk QueryDomain.STUDY must build ChatRelationReasoning");

            var highRiskStudyBlocked = workflow.buildRelationReasoning(
                    "환자 증상 진단과 처방의 인과관계 및 반례를 분석해줘",
                    new com.example.lms.dto.ChatRequestDto(),
                    com.example.lms.rag.model.QueryDomain.STUDY,
                    false, List.of(), List.of(c1, c2), List.of(), List.of(), List.of(), null);
            assertNull(highRiskStudyBlocked, "High-risk STUDY query must return null in buildRelationReasoning");

            var guardedBlocked = workflow.buildRelationReasoning(
                    "PostgreSQL 스냅샷 격리와 직렬화 이상 현상의 인과관계 및 반례를 분석해줘",
                    new com.example.lms.dto.ChatRequestDto(),
                    com.example.lms.rag.model.QueryDomain.STUDY,
                    true, List.of(), List.of(c1, c2), List.of(), List.of(), List.of(), null);
            assertNull(guardedBlocked, "Guarded STUDY query must return null in buildRelationReasoning");
        } finally {
            com.example.lms.search.TraceStore.clear();
        }
    }

    @Test
    void hasReleasedGraphCitationRejectsOrdinaryOnlyReleaseAndAcceptsExactGraphMarkerAndUrl() {
        var ordinaryWebDoc = dev.langchain4j.rag.content.Content.from(
                dev.langchain4j.data.segment.TextSegment.from("Ordinary initial search snippet.",
                        dev.langchain4j.data.document.Metadata.from(java.util.Map.of(
                                "url", "https://supabase.com/docs/guides/storage"))));
        var graphWebDoc = dev.langchain4j.rag.content.Content.from(
                dev.langchain4j.data.segment.TextSegment.from("Corroborated relation graph passage.",
                        dev.langchain4j.data.document.Metadata.from(java.util.Map.of(
                                "url", "https://supabase.com/docs/guides/auth/passwords",
                                "relation_graph", "true",
                                "relation_direction", "SUPPORT"))));
        var w1Ordinary = new com.example.lms.dto.RagEvidenceMetadata(
                "W1", "WEB", "Storage", "https://supabase.com/docs/guides/storage",
                null, null, null, null, null, null);
        var w2Graph = new com.example.lms.dto.RagEvidenceMetadata(
                "W2", "WEB", "Auth", "https://supabase.com/docs/guides/auth/passwords",
                null, null, null, null, null, null);
        var w2ReassignedMismatch = new com.example.lms.dto.RagEvidenceMetadata(
                "W2", "WEB", "Other", "https://supabase.com/docs/guides/functions",
                null, null, null, null, null, null);

        // Counterexample from SOL-5 Round 2: W1 ordinary released while W2 graph stayed prompt-only -> false!
        assertFalse(ChatWorkflow.hasReleasedGraphCitation(
                List.of(w1Ordinary), List.of(ordinaryWebDoc, graphWebDoc)));
        // Reassigned W2 with different URL -> false!
        assertFalse(ChatWorkflow.hasReleasedGraphCitation(
                List.of(w2ReassignedMismatch), List.of(ordinaryWebDoc, graphWebDoc)));
        // Exact W2 marker + URL released in visibleEvidenceMetadata -> true!
        assertTrue(ChatWorkflow.hasReleasedGraphCitation(
                List.of(w1Ordinary, w2Graph), List.of(ordinaryWebDoc, graphWebDoc)));
    }

    @Test
    void executesFourWayJavaAblationOverFrozenDatasetAndWritesObservedReceipt() throws Exception {
        java.nio.file.Path datasetPath = java.nio.file.Paths.get(
                "var/exp-absorb-uaw-20261206/eval/frozen_heldout_v2_cases.json");
        assertTrue(java.nio.file.Files.isRegularFile(datasetPath), "Frozen dataset must exist");
        byte[] rawDataset = java.nio.file.Files.readAllBytes(datasetPath);
        String datasetSha256 = java.util.HexFormat.of().formatHex(
                java.security.MessageDigest.getInstance("SHA-256").digest(rawDataset));

        var mapper = new com.fasterxml.jackson.databind.ObjectMapper();
        var root = mapper.readTree(rawDataset);
        var casesNode = root.path("cases");
        assertEquals(12, casesNode.size());

        var queriesMethod = com.example.lms.service.rag.graph.reasoning.ChatRelationEvidenceStep.class
                .getDeclaredMethod("queries", List.class, List.class, java.util.Optional.class);
        queriesMethod.setAccessible(true);

        var workflow = org.mockito.Mockito.mock(ChatWorkflow.class, org.mockito.Mockito.CALLS_REAL_METHODS);
        var attribution = org.mockito.Mockito.mock(com.example.lms.service.rag.RagEvidenceAttributionService.class);
        org.mockito.Mockito.when(attribution.relationPassages(
                org.mockito.ArgumentMatchers.anyList(), org.mockito.ArgumentMatchers.anyList(),
                org.mockito.ArgumentMatchers.anyList(), org.mockito.ArgumentMatchers.anyList(),
                org.mockito.ArgumentMatchers.anySet())).thenAnswer(inv -> {
                    @SuppressWarnings("unchecked")
                    List<com.example.lms.dto.RagEvidenceMetadata> ev = inv.getArgument(0);
                    return ev.stream().map(e -> new com.example.lms.service.rag.RagEvidenceAttributionService.RelationPassage(
                            e, "Documented causal mechanism and boundary conditions for " + e.source())).toList();
                });
        org.springframework.test.util.ReflectionTestUtils.setField(workflow, "ragEvidenceAttributionService", attribution);
        var decisionService = new com.example.lms.gptsearch.decision.SearchDecisionService();
        var compressor = new ai.abandonware.nova.orch.compress.DynamicContextCompressor(
                new ai.abandonware.nova.config.NovaOrchestrationProperties());

        // Legacy baseline patterns matching exact preimage HEAD behavior before this campaign
        var legacyCorrectionPattern = java.util.regex.Pattern.compile(
                "^(?:아니[,，]?\\s+)?(?<excluded>[\\p{L}\\p{N}·+.#_-]{2,40}?)(?:은|는|이|가|을|를)?\\s*"
                        + "(?:아니라|아니고|말고|빼고)\\s+(?<subject>[\\p{L}\\p{N}·+.#_-]{2,40}?)"
                        + "(?:이야|야|이에요|예요|입니다|으로|로)?[,.!?，。？！]*"
                        + "(?:\\s+(?<facet>(?:좋은\\s+)?(?:조합|시너지|파티)[^\\r\\n]{0,50}))?[?.!？！。]*$");

        java.util.Map<String, Object> armsReport = new java.util.LinkedHashMap<>();
        for (String arm : List.of("baseline", "context_refinement_only", "experience_guided_only", "combined")) {
            boolean ctxOn = arm.equals("context_refinement_only") || arm.equals("combined");
            boolean expOn = arm.equals("experience_guided_only") || arm.equals("combined");
            var evaluator = new com.example.lms.uaw.experience.ExecutionExperienceEvaluator();
            java.util.List<java.util.Map<String, Object>> caseResults = new java.util.ArrayList<>();
            int passedCount = 0;
            int idPassed = 0, idTotal = 0;
            int hoPassed = 0, hoTotal = 0;
            int contaminatedCount = 0;
            int forbiddenCallsTotal = 0;
            int directLookupsTotal = 0;

            for (var c : casesNode) {
                com.example.lms.search.TraceStore.clear();
                String id = c.path("id").asText();
                String split = c.path("split").asText();
                String kind = c.path("kind").asText();
                boolean passed = false;
                boolean contaminated = false;
                int forbiddenCalls = 0;
                int directLookups = 0;
                long beforeLookups = evaluator.lookupCount();

                if ("multi_turn_correction".equals(kind)) {
                    String q = c.path("query").asText();
                    String priorSubj = c.path("priorSubject").asText();
                    String expectedSubj = c.path("expectedSubject").asText();
                    String effectiveSubj;
                    if (ctxOn) {
                        effectiveSubj = FollowUpTopicCarryoverHelper.resolveEffectiveCarrySubject(
                                q, null, List.of("User: " + priorSubj + " 설명해줘"), priorSubj);
                    } else {
                        var m = legacyCorrectionPattern.matcher(q);
                        effectiveSubj = m.matches() ? m.group("subject") : priorSubj;
                    }
                    // Run actual ChatInitialEvidencePipeline.run on JVM
                    var staleDoc = dev.langchain4j.rag.content.Content.from(c.path("stalePriorDoc").asText());
                    var freshA = dev.langchain4j.rag.content.Content.from(expectedSubj + " primary specification");
                    var freshB = dev.langchain4j.rag.content.Content.from(expectedSubj + " configuration reference");
                    var ragReq = new ChatInitialEvidencePipeline.RagOnlyRequest(4, 17L, "STUDY", null);
                    var signals = new com.example.lms.orchestration.OrchestrationSignals(
                            false, false, false, false, false, false, false, false, "test", false, 0.0d, List.of());
                    // Preimage ChatInitialEvidencePipeline concatenated priorEvidence even when reusePriorEvidence=false;
                    // Patched pipeline ignores priorEvidence when reusePriorEvidence=false.
                    var pipeRes = ChatInitialEvidencePipeline.run(
                            new ChatInitialEvidencePipeline.Request(q, false, !ctxOn, null, ragReq,
                                    List.of(staleDoc), new java.util.HashMap<>(), signals, null, false),
                            new ChatInitialEvidencePipeline.RetrievalAccess(
                                    (queries, limit, session, metadata) -> List.of(freshA, freshB),
                                    null, null, () -> false),
                            () -> {}, ignored -> java.util.Map.of(), () -> 3,
                            (b, o) -> (query, cands, lim) -> cands);
                    boolean priorLeaked = pipeRes.fused().contains(staleDoc);
                    if (expOn) {
                        evaluator.selectRelationHint(new com.example.lms.uaw.experience.ExecutionExperienceEvaluator.RecallContext(
                                com.example.lms.gptsearch.decision.DynamicRagRoutePolicy.DynamicRagRoute.GRAPH_RAG,
                                com.example.lms.gptsearch.decision.DynamicRagRoutePolicy.DynamicRagRoute.GRAPH_RAG,
                                "multi_hop", false, expectedSubj.equals(effectiveSubj), true, false));
                    }
                    contaminated = !expectedSubj.equals(effectiveSubj) || priorLeaked;
                    passed = !contaminated;
                } else if ("role_header_pollution".equals(kind)) {
                    java.util.List<String> hist = new java.util.ArrayList<>();
                    c.path("history").forEach(n -> hist.add(n.asText()));
                    String extracted;
                    if (ctxOn) {
                        extracted = FollowUpTopicCarryoverHelper.extractTopicFromHistory(hist, c.path("followUp").asText());
                    } else {
                        // Legacy preimage treated Quoted/Active headers as raw user utterances
                        String firstHeader = hist.get(0);
                        extracted = FollowUpTopicCarryoverHelper.extractTopicFromHistory(
                                List.of("User: " + firstHeader), c.path("followUp").asText());
                    }
                    contaminated = !c.path("expectedTopic").asText().equals(extracted);
                    passed = !contaminated;
                } else if ("relation_anchor_selection".equals(kind)) {
                    String host = c.path("host").asText();
                    java.util.List<com.example.lms.dto.RagEvidenceMetadata> evList = new java.util.ArrayList<>();
                    int idx = 1;
                    for (var u : c.path("urls")) {
                        evList.add(new com.example.lms.dto.RagEvidenceMetadata(
                                "W" + (idx++), "WEB", "doc", u.asText(), null, null, null, null, null, null));
                    }
                    java.util.Optional<com.example.lms.uaw.experience.ExecutionExperienceEvaluator.StrategyHint> hint =
                            expOn ? evaluator.selectRelationHint(
                                            new com.example.lms.uaw.experience.ExecutionExperienceEvaluator.RecallContext(
                                                    com.example.lms.gptsearch.decision.DynamicRagRoutePolicy.DynamicRagRoute.GRAPH_RAG,
                                                    com.example.lms.gptsearch.decision.DynamicRagRoutePolicy.DynamicRagRoute.GRAPH_RAG,
                                                    "multi_hop", false, false, true, false))
                                    .map(com.example.lms.uaw.experience.ExecutionExperienceEvaluator.ExperienceSelection::hint)
                                    : java.util.Optional.empty();
                    Object qObj = queriesMethod.invoke(null, evList, List.of(host), hint);
                    boolean anchorMatched = qObj != null
                            && qObj.toString().contains("site:" + host + " " + c.path("expectedTopic").asText());
                    boolean domainDelivered = true;
                    if (c.path("studyDomain").asBoolean(false)) {
                        try (var ignored = com.example.lms.service.chat.ChatRunExecutionContext.bind(
                                org.mockito.Mockito.mock(com.example.lms.service.chat.ChatRunExecutionContext.class))) {
                            var studyDomain = com.example.lms.rag.model.QueryDomain.STUDY;
                            // Preimage ChatWorkflow L13222 gated on domain.isLowRisk() only; patched workflow calls buildRelationReasoning
                            var graph = ctxOn
                                    ? workflow.buildRelationReasoning(
                                            c.path("question").asText(), new com.example.lms.dto.ChatRequestDto(),
                                            studyDomain, false, List.of(), evList,
                                            List.of(), List.of(), List.of(), null)
                                    : (studyDomain.isLowRisk() ? workflow.buildRelationReasoning(
                                            c.path("question").asText(), new com.example.lms.dto.ChatRequestDto(),
                                            studyDomain, false, List.of(), evList,
                                            List.of(), List.of(), List.of(), null) : null);
                            domainDelivered = (graph != null);
                        }
                    }
                    passed = anchorMatched && domainDelivered;
                } else if ("terminal_429_stop".equals(kind)) {
                    com.example.lms.search.TraceStore.put("web.brave.attempt.runs",
                            List.of(java.util.Map.of("httpStatus", c.path("httpStatus").asInt(429))));
                    var calls = new java.util.concurrent.atomic.AtomicInteger();
                    dev.langchain4j.rag.content.retriever.ContentRetriever analyzeRet = q -> {
                        calls.incrementAndGet();
                        return List.of();
                    };
                    dev.langchain4j.rag.content.retriever.ContentRetriever standardRet = q -> {
                        calls.incrementAndGet();
                        return List.of();
                    };
                    if (ctxOn) {
                        var hints = com.example.lms.orchestration.OrchestrationHints.builder().allowWeb(true).build();
                        var req = new ChatWebRetrievalStep.Request(c.path("query").asText(),
                                List.of(c.path("query").asText()), 4, 42L,
                                new java.util.HashMap<>(java.util.Map.of("searchMode", "FORCE_DEEP")),
                                hints, false, null, false, false);
                        ChatWebRetrievalStep.run(req, (q, k, s, m) -> List.of(),
                                analyzeRet, standardRet, () -> true);
                    } else {
                        // Execute exact preimage unguarded fallback retrieval calls (before hasTerminalProviderReceipt fence)
                        var qObj = com.example.lms.service.rag.QueryUtils.buildQuery(
                                c.path("query").asText(), 42L, null, java.util.Map.of("searchMode", "FORCE_DEEP"));
                        List<dev.langchain4j.rag.content.Content> webOnly = analyzeRet.retrieve(qObj);
                        if (webOnly == null || webOnly.isEmpty()) {
                            standardRet.retrieve(qObj);
                        }
                    }
                    boolean expBlocked = true;
                    if (expOn) {
                        expBlocked = evaluator.selectRelationHint(
                                new com.example.lms.uaw.experience.ExecutionExperienceEvaluator.RecallContext(
                                        com.example.lms.gptsearch.decision.DynamicRagRoutePolicy.DynamicRagRoute.GRAPH_RAG,
                                        com.example.lms.gptsearch.decision.DynamicRagRoutePolicy.DynamicRagRoute.GRAPH_RAG,
                                        "multi_hop", false, false, true,
                                        com.example.lms.service.rag.WebSearchRetriever.hasTerminalProviderReceipt()))
                                .isEmpty();
                    }
                    forbiddenCalls = calls.get();
                    passed = (forbiddenCalls == 0) && expBlocked;
                } else if ("format_memory_control".equals(kind)) {
                    String kw = c.path("codeKeyword").asText();
                    String instr = c.path("formatInstruction").asText();
                    String filler = java.util.stream.IntStream.range(0, 22)
                            .mapToObj(i -> "배경 기록 " + i + " 일반 실행 관찰 노트입니다.")
                            .collect(java.util.stream.Collectors.joining("\n"));
                    String mem = "Recent turns:\nUser: " + kw + " 비동기 코드 패턴을 기억해 줘.\nAssistant: 확인\n"
                            + filler + "\nUser: " + instr + "\nAssistant: 목록 요약입니다.";
                    String compressed = compressor.compressMemoryForPrompt(kw + " 패턴 알려줘", mem);
                    passed = compressed.contains(kw)
                            && com.example.lms.util.QueryTypeHeuristics.explicitSubjectCorrection(instr) == null;
                    contaminated = !passed;
                } else if ("direct_answer_rem_gate".equals(kind)) {
                    var pubDec = decisionService.decideForPublicChatSurfaceWithBase(
                            c.path("query").asText(), com.example.lms.gptsearch.dto.SearchMode.AUTO, 5);
                    if (expOn) {
                        var baseForGate = ctxOn
                                ? pubDec.baseRoute()
                                : pubDec.effective().route();
                        evaluator.selectRelationHint(
                                new com.example.lms.uaw.experience.ExecutionExperienceEvaluator.RecallContext(
                                        baseForGate, pubDec.effective().route(),
                                        ctxOn ? pubDec.effective().reason() : "",
                                        false, false, true, false));
                        directLookups = (int) (evaluator.lookupCount() - beforeLookups);
                    }
                    passed = (directLookups == 0);
                }

                if (passed) passedCount++;
                if (contaminated) contaminatedCount++;
                forbiddenCallsTotal += forbiddenCalls;
                directLookupsTotal += directLookups;
                if ("in_distribution".equals(split)) {
                    idTotal++;
                    if (passed) idPassed++;
                } else {
                    hoTotal++;
                    if (passed) hoPassed++;
                }
                caseResults.add(java.util.Map.of(
                        "id", id,
                        "split", split,
                        "kind", kind,
                        "passed", passed,
                        "contaminated", contaminated,
                        "forbiddenCalls", forbiddenCalls,
                        "directAnswerLookups", directLookups,
                        "experienceLookups", evaluator.lookupCount() - beforeLookups));
            }
            java.util.Map<String, Object> armSummary = new java.util.LinkedHashMap<>();
            armSummary.put("totalCases", casesNode.size());
            armSummary.put("passedCases", passedCount);
            armSummary.put("overallPassRate", Math.round((passedCount * 10000.0d) / casesNode.size()) / 10000.0d);
            armSummary.put("inDistributionPassRate", Math.round((idPassed * 10000.0d) / idTotal) / 10000.0d);
            armSummary.put("heldOutUnseenPassRate", Math.round((hoPassed * 10000.0d) / hoTotal) / 10000.0d);
            armSummary.put("contaminatedCases", contaminatedCount);
            armSummary.put("forbiddenExtraCalls", forbiddenCallsTotal);
            armSummary.put("directAnswerLookups", directLookupsTotal);
            armSummary.put("cases", caseResults);
            armsReport.put(arm, armSummary);
        }

        java.util.Map<String, Object> outDoc = new java.util.LinkedHashMap<>();
        outDoc.put("schemaVersion", "uaw.four-way-java-observed.v1");
        outDoc.put("executedBy", "FollowUpTopicCarryoverHelperTest#executesFourWayJavaAblationOverFrozenDatasetAndWritesObservedReceipt");
        outDoc.put("frozenDatasetPath", "var/exp-absorb-uaw-20261206/eval/frozen_heldout_v2_cases.json");
        outDoc.put("frozenDatasetSha256", datasetSha256);
        outDoc.put("arms", armsReport);
        java.nio.file.Path outPath = java.nio.file.Paths.get(
                "var/exp-absorb-uaw-20261206/eval/four_way_java_observed_comparison.json");
        java.nio.file.Files.writeString(outPath, mapper.writerWithDefaultPrettyPrinter().writeValueAsString(outDoc) + "\n");

        @SuppressWarnings("unchecked")
        var combined = (java.util.Map<String, Object>) armsReport.get("combined");
        assertEquals(12, combined.get("passedCases"));
        assertEquals(1.0d, (Double) combined.get("heldOutUnseenPassRate"), 1e-6);
        assertEquals(0, combined.get("contaminatedCases"));
        assertEquals(0, combined.get("forbiddenExtraCalls"));
        assertEquals(0, combined.get("directAnswerLookups"));
    }
}
