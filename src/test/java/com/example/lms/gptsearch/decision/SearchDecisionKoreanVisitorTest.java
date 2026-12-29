package com.example.lms.gptsearch.decision;

import com.example.lms.gptsearch.decision.DynamicRagRoutePolicy.DynamicRagRoute;
import com.example.lms.gptsearch.decision.RoutingConstraintDecision.TriConstraint;
import com.example.lms.gptsearch.dto.SearchMode;
import com.example.lms.search.TraceStore;
import com.example.lms.service.AgentVisibleDebugEvidenceBuilder;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;

import static org.junit.jupiter.api.Assertions.assertAll;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.Mockito.CALLS_REAL_METHODS;
import static org.mockito.Mockito.mockStatic;
import static org.mockito.Mockito.times;

class SearchDecisionKoreanVisitorTest {
    @ParameterizedTest
    @ValueSource(strings = {
            "안녕. 오늘은 유난히 지치고 속상했어.",
            "오늘 하루가 버거웠어. 괜찮다고 해 줄래?",
            "요즘은 드립커피보다 홍차가 더 좋아.",
            "나는 비 오는 저녁엔 잔잔한 음악을 즐겨 들어.",
            "저는 가는 길에 짧은 소설을 즐겨 읽어요.",
            "친구랑 7시에 만나기로 했는데, 약속 시간 변경 문자를 써 줘.",
            "동료와 5시에 회의가 있는데 일정 날짜 변경 메시지를 작성해 주세요.",
            "친구에게 약속 시간 변경 문자를 써 줘.",
            "수진에게 토요일 오후 3시 공원 앞에서 만나자고 제안하는 문자를 한 문장으로 적어 줘.",
            "세탁 35분에 건조 45분이면 총 얼마나 걸려?"
    })
    void everydayVisitorTurnsNeedNoExternalEvidence(String query) {
        var decision = decisions.decideForPublicChatSurface(query, SearchMode.AUTO, 8);
        assertAll(() -> assertEquals(DynamicRagRoute.DIRECT_ANSWER, decision.route()),
                () -> assertFalse(decision.constraintDecision().evidenceRequired()),
                () -> assertFalse(SearchDecisionService.mayRefinePublicPrefetch(query, false)));
    }

    @ParameterizedTest
    @ValueSource(strings = {
            "방금 값에서 29를 빼면 얼마야?",
            "거기에 정리 10분을 더하면?",
            "30분 늦추고 사과도 넣어.",
            "한 문장으로 더 다정하게.",
            "아까 만든 카톡, 오늘 대신 내일이라고 다시 써 줄래?"
    })
    void shortRevisionsUseHistoryInsteadOfSearching(String query) {
        var decision = decisions.decideForPublicChatSurface(query, SearchMode.AUTO, 8);
        assertAll(() -> assertTrue(decision.constraintDecision().contextRequired()),
                () -> assertEquals(DynamicRagRoute.DIRECT_ANSWER, decision.route()),
                () -> assertFalse(SearchDecisionService.mayRefinePublicPrefetch(query, false)));
    }

    @ParameterizedTest
    @ValueSource(strings = {
            "오늘은 유난히 지치고 속상했어. 대전 날씨도 알려줘.",
            "나는 팟캐스트를 즐겨 들어. 최신 순위를 찾아 줘.",
            "오늘 대전 날씨를 확인해서 약속 시간 변경 문자를 써 줘.",
            "요즘은 홍차가 더 좋아. 공식 자료로 카페인 함량을 확인해 줘.",
            "방금 값에서 29를 빼면 얼마야? 오늘 환율도 웹에서 찾아줘.",
            "아까 만든 카톡, 오늘 날씨를 찾아서 다시 써 줄래?"
    })
    void currentOrExplicitFactsStillNeedSearch(String query) {
        assertTrue(decisions.decideForPublicChatSurface(query, SearchMode.AUTO, 8).shouldSearch());
    }

    @Test
    void quotedProhibitionIsParsedOncePerDecisionAndStaysInsideThePayload() {
        String raw = "다음 문장을 번역해줘: “검색하지 마.”";
        var resolver = new ConstraintRoutingResolver();
        try (var routing = mockStatic(ConstraintRoutingResolver.class, CALLS_REAL_METHODS)) {
            var constraint = resolver.resolveForPublicChat(raw, SearchMode.FORCE_DEEP);
            assertEquals(TriConstraint.REQUIRED, constraint.webSearchConstraint());
            routing.verify(() -> ConstraintRoutingResolver.transformScope(raw), times(1));
            routing.clearInvocations();
            assertTrue(decisions.decide(raw, SearchMode.FORCE_DEEP, null, 5).shouldSearch());
            routing.verify(() -> ConstraintRoutingResolver.transformScope(raw), times(1));
        }
        String changed = "검색하지 마. 다음 문장을 번역해줘: “검색해 줘.”";
        assertEquals(TriConstraint.FORBIDDEN,
                resolver.resolveForPublicChat(changed, SearchMode.FORCE_DEEP).webSearchConstraint());
        assertFalse(decisions.decide(changed, SearchMode.FORCE_DEEP, null, 5).shouldSearch());
    }

    @Test
    void changingAVenueMayNeedBothHistoryAndLiveEvidence() {
        String request = "지금 영업 중인 카페로 장소만 바꿔 줘.";
        assertTrue(new ConstraintRoutingResolver().resolveForPublicChat(request, SearchMode.AUTO).contextRequired());
        assertTrue(decisions.decideForPublicChatSurface(request, SearchMode.AUTO, 8).shouldSearch());
    }

    @ParameterizedTest
    @ValueSource(strings = {
            "지금 영업 중인 카페로 정해서 일정 안내 문자 한 통 써 줘.",
            "질문이야. “지금 서울 기온이 몇 도야?” 질문에 답할 내용만 적어 줘.",
            "10분이나 20분 출발이 지연된대. 부산행 첫차는 총 몇 분 걸려?",
            "영업 중인 가게 이름으로 모임 제목 두 개 지어 줘."
    })
    void embeddedFactRequestsDoNotBecomeSuppliedMaterial(String query) {
        assertTrue(decisions.decideForPublicChatSurface(query, SearchMode.AUTO, 8).shouldSearch());
    }

    @Test
    void rewritingAQuotedQuestionDoesNotAnswerIt() {
        assertFalse(decisions.decideForPublicChatSurface(
                "“지금 영업 중인 약국이 어디야?” 질문을 다듬어 줘.", SearchMode.AUTO, 8).shouldSearch());
    }

    @ParameterizedTest
    @ValueSource(strings = {
            "기차에서 32분 보내고 내려서 48분 걸어. 지금부터 총 몇 시간 몇 분 걸려?",
            "운동 25분 하고 정리 15분 하면 지금부터 다 끝날 때까지 몇 분이야?",
            "준비물 메모야. “연필은 샀고 지우개는 아직 안 샀어.” 남은 것만 한 줄로 적어 줘.",
            "처음 구운 빵이 다 탔어. 조언은 됐고 친구처럼 한마디만 해 줘.",
            "봄 소풍 사진 앨범 제목 세 개 지어 줘. 각각 네 글자 이내로.",
            "바닷가 사진첩 제목을 두 개 지어 줘. 각각 여섯 글자 이내로 ‘여름’은 빼고.",
            "독서 모임 이름 세 가지 만들어 줘. 다섯 글자 이내로, ‘책’은 제외하고.",
            "일요일 두 시에 공원에서 만나자고 누나한테 보낼 문자를 써 줘. 반말로 짧게.",
            "친구랑 화요일 두 시에 수영장에서 보기로 했어. 약속 확인하는 문자 하나만 써 줘. 존댓말로.",
            "친구와 만날 시간을 정했어. 일정 확인 문자 한 통 작성해 주세요."
    })
    void suppliedDurationsDraftsAndPersonalWritingStayLocal(String query) {
        assertFalse(decisions.decideForPublicChatSurface(query, SearchMode.AUTO, 8).shouldSearch());
        assertFalse(SearchDecisionService.mayRefinePublicPrefetch(query, false));
    }

    @ParameterizedTest
    @ValueSource(strings = {
            "그날 눈이 온대. 맞은편 카페 안으로 장소만 바꿔 줘.",
            "공사 중이라 장소만 건너편 빵집 앞으로 바꿔 줘.",
            "한 문장으로 조금 더 다정하게 해 줘.",
            "더 짧게 한 문장으로 부탁해.",
            "거기서 15분 늦게 만나자고 바꿔 줘. 늦어서 미안하다는 말도 넣어 줘.",
            "좀 더 공손하게, 두 문장으로 줄여 주세요.",
            "아, 이십 분 늦춰야겠다. 늦어서 미안하다는 말도 넣어 줘."
    })
    void constrainedDraftRevisionsRetainThePreviousAnswer(String query) {
        assertTrue(ConstraintRoutingResolver.isSessionLocalFollowUpOrRepair(query));
        assertFalse(decisions.decideForPublicChatSurface(query, SearchMode.AUTO, 8).shouldSearch());
    }

    @ParameterizedTest
    @ValueSource(strings = {
            "지금부터 30분 뒤에 출발하는 기차 시간표를 조회해서 총 몇 분 걸리는지 알려 줘.",
            "이번 주말 예보를 검색해서 장소만 바꿔 줘.",
            "새로 나온 책 제목 두 개를 찾아서 한 줄로 적어 줘.",
            "오늘 영업 중인 가게를 검색해서 장소만 근처로 바꿔 줘.",
            "최신 수상작을 조사해서 제목 두 개 지어 줘. 네 글자 이내로 ‘별’은 빼고.",
            "공식 운행 일정을 확인해서 안내 문자 하나만 써 줘.",
            "공식 개방 시간을 찾아서 친구에게 공원에서 만나자고 제안하는 문자를 한 문장으로 적어 줘.",
            "지금 영업하는 식당을 검색해서 미안하다는 말도 넣어 줘."
    })
    void aRequestedLookupInsideAWritingTaskStillNeedsEvidence(String query) {
        assertTrue(decisions.decideForPublicChatSurface(query, SearchMode.AUTO, 8).shouldSearch());
    }

    @ParameterizedTest
    @ValueSource(strings = {
            "그걸 더 짧게 정리해 줘.", "방금 답을 한 문장으로 줄여 줘.",
            "네가 해 준 설명을 좀 더 간단히 요약해 주세요.", "위 내용을 두 줄로 정리해 줘.",
            "앞에서 만든 문자를 절반으로 줄여 줘.", "핵심만 말해 줘.", "그거 요약해 줘."
    })
    void shortEditsUseThePriorTurnWithoutStartingANewSearch(String text) {
        assertTrue(ConstraintRoutingResolver.isSessionLocalFollowUpOrRepair(text));
        assertFalse(decisions.decideForPublicChatSurface(text, SearchMode.AUTO, 8).shouldSearch());
    }

    @Test
    void aSummaryWithAnIndependentSubjectIsNotAnEditOfThePreviousTurn() {
        for (String query : java.util.List.of("최신 선거 결과를 검색해서 한 줄로 요약해 주세요.",
                "위 내용의 사실관계를 웹으로 확인하고 두 줄로 정리해 줘.", "오늘 환율을 조회해서 핵심만 말해 줘.")) {
            assertFalse(ConstraintRoutingResolver.isSessionLocalFollowUpOrRepair(query));
            assertTrue(decisions.decideForPublicChatSurface(query, SearchMode.AUTO, 8).shouldSearch());
        }
    }

    @ParameterizedTest
    @ValueSource(strings = {
            "냉장고에 남은 두부로 간단히 뭐 해 먹을까?", "남은 감자로 뭘 만들어 먹을까요?",
            "아침에 산책하니 개운하네.", "저녁에 뛰고 나니 뿌듯해요.",
            "넌 어떤 색이 잘 어울린다고 생각해?",
            "오랜만이야! 잘 지냈어?", "안녕하세요, 어떻게 지내세요?", "요새 저는 아침마다 책을 읽어요.",
            "내일 배송이 어렵다는 안내 문자 한 통 작성해 주세요.",
            "호박이랑 양파가 남았어. 같이 만드는 저녁 메뉴 하나 추천해 줘.",
            "오이랑 두부가 남았어. 둘 다 써서 만드는 요리 하나 추천해 줘.",
            "감자가 있어. 감자로 만드는 요리 두 가지만 알려 주세요.",
            "빵 3개가 하나에 900원이야. 5천 원 내면 얼마가 남아?"
    })
    void personalConversationAndSuppliedTasksDoNotRequireWeb(String query) {
        assertFalse(decisions.decideForPublicChatSurface(query, SearchMode.AUTO, 8).shouldSearch());
    }

    @Test
    void aRewriteRefersToPriorWordingWhileIndependentLookupRemainsSearchable() {
        String rewrite = "그 문장 좀 더 부드럽게 바꿔 주세요.";
        assertTrue(ConstraintRoutingResolver.isSessionLocalFollowUpOrRepair(rewrite));
        assertFalse(decisions.decideForPublicChatSurface(rewrite, SearchMode.AUTO, 8).shouldSearch());
        for (String lookup : java.util.List.of("잘 지냈어? 오늘 날씨를 검색해 줘.",
                "감자가 남았어. 주변 맛집을 검색해서 추천해 줘.",
                "두부가 있어. 두부로 만드는 요리 어제 방송에서 누가 우승했는지 알려 줘.",
                "최신 환율을 찾아서 고객에게 보낼 문자를 써 줘.",
                "커피 3개랑 차 2개를 살 거야. 오늘 가격을 검색해서 얼마나 남는지 계산해 줘.")) {
            assertTrue(decisions.decideForPublicChatSurface(lookup, SearchMode.AUTO, 8).shouldSearch());
        }
    }

    @Test
    void aPersonalPreambleMustNotSuppressAnIndependentVerificationRequest() {
        String mixed = "피곤해. 식물원 지금 열려 있는지 팩트체크해 줘.";
        assertTrue(decisions.decideForPublicChatSurface(mixed, SearchMode.AUTO, 8).shouldSearch());
        assertTrue(decisions.decideForPublicChatSurface("피곤해. 식물원 운영시간을 웹으로 확인해 줘.",
                SearchMode.AUTO, 8).shouldSearch());
        assertFalse(decisions.decideForPublicChatSurface("피곤해. ‘식물원 운영시간을 웹으로 확인해 줘’라고 적었어.",
                SearchMode.AUTO, 8).shouldSearch());
        assertFalse(decisions.decideForPublicChatSurface("피곤해. 검색은 하지 마. 그냥 들어줘.",
                SearchMode.AUTO, 8).shouldSearch());
    }

    @ParameterizedTest
    @ValueSource(strings = {
            "한 명 덜 와. 앞에서 준 금액으로 남는 돈 다시 계산해 줘.",
            "인원을 두 명 늘려서 아까 예산으로 다시 계산해 줘.",
            "두 개 더 필요해. 앞에서 정한 값으로 합계를 다시 계산해 줘."
    })
    void arithmeticCorrectionsReferBackToSuppliedOperands(String text) {
        assertTrue(ConstraintRoutingResolver.isSessionLocalFollowUpOrRepair(text));
        assertFalse(decisions.decideForPublicChatSurface(text, SearchMode.AUTO, 8).shouldSearch());
    }

    @ParameterizedTest
    @ValueSource(strings = {
            "가 표본 8/15, 나 표본 6/12. 조건은 달라. 주어진 수치만 사용해. 어느 쪽이 낫다고 할 수 있어?",
            "기록 1은 4/5이고 기록 2는 9/12야. 두 표만 써. 차이를 퍼센트포인트로 설명해 줘."
    })
    void suppliedEvidenceBoundarySurvivesFollowOnAnalysis(String query) {
        assertFalse(decisions.decideForPublicChatSurface(query, SearchMode.AUTO, 8).shouldSearch());
        assertFalse(decisions.decideForPublicChatSurface(query, SearchMode.FORCE_LIGHT, 8).shouldSearch());
        assertFalse(SearchDecisionService.mayRefinePublicPrefetch(query, false));
    }

    @Test
    void outputTableLimitIsNotAnEvidenceLimit() {
        assertTrue(decisions.decideForPublicChatSurface("최신 교통 통계를 검색해 표 두 개만 써 줘.",
                SearchMode.AUTO, 8).shouldSearch());
    }

    @ParameterizedTest
    @ValueSource(strings = {
            "일정이 하루 밀린다고 단체 채팅에 한 문장으로 써 줘. 끝은 ‘공식 안내 아님.’ 그대로. 사유는 만들지 마.",
            "집에 두부랑 대파만 있어. 냄비로 만들 저녁 한 가지를 알려 줘.",
            "왼쪽 서랍 18개, 오른쪽 서랍 5개야. 두 서랍의 합계만 알려 줘.",
            "오른쪽만 8개로 정정. 합계와 차이를 다시 알려 줘.",
            "Python 반복문 안의 lambda가 마지막 값만 써. 웹 없이 설명해 줘."
    })
    void localInstructionsDoNotAdmitOptionalWebOrPrefetch(String query) {
        var decision = decisions.decideForPublicChatSurface(query, SearchMode.AUTO, 8);
        assertEquals(DynamicRagRoute.DIRECT_ANSWER, decision.route());
        assertFalse(decision.shouldSearch());
        assertFalse(SearchDecisionService.mayRefinePublicPrefetch(query, false));
    }

    @ParameterizedTest
    @ValueSource(strings = {
            "오늘 운행 변경을 공식 홈페이지에서 확인해서 단체 채팅에 써 줘.",
            "집에 두부랑 대파만 있어. 오늘 대파 시세도 검색해서 알려 줘.",
            "유럽 3개국과 아시아 4개국의 최신 통계 합계를 검색해 줘."
    })
    void realWorldInputsStillNeedRetrieval(String query) {
        assertTrue(decisions.decideForPublicChatSurface(query, SearchMode.AUTO, 8).shouldSearch());
    }

    @Test
    void postfixTransformationKeepsTheRemainingInstructionsOutsideThePayload() {
        String translation = "“최신 환율을 찾아서 알려 줘”를 영어로 번역해 줘. 한 문장으로.";
        String lookup = "‘검색하지 말고 설명해 줘’를 영어로 번역해 줘. 오늘 기온을 찾아봐.";
        assertFalse(decisions.decideForPublicChatSurface(translation, SearchMode.AUTO, 8).shouldSearch());
        assertTrue(decisions.decideForPublicChatSurface(lookup, SearchMode.AUTO, 8).shouldSearch());
        assertFalse(decisions.decideForPublicChatSurface(translation + " 검색은 생략해 주세요.",
                SearchMode.FORCE_LIGHT, 8).shouldSearch());
    }

    private final SearchDecisionService decisions = new SearchDecisionService();

    @ParameterizedTest
    @ValueSource(strings = {
            "동료에게 행사 장소가 바뀌었다고 메시지를 보내려고 해. 사과를 넣어 공손한 두 문장으로 작성해 줘.",
            "짐이 5개고 한 개에 3,000원이야. 예산은 12,000원이야. 부족액을 계산해 줘.",
            "회의는 10시 50분이고 걸어서 20분이 걸려. 5분 전에 도착하려면 몇 시에 출발할까?",
            "한 명 더 와. 단가랑 예산은 그대로야. 총액이 얼마지?",
            "지문에 ‘9시 전에는 닫혀 있다’고 써 있어. 8시 50분에 열려 있는지 지문 근거로 알려 줘."
    })
    void suppliedOperationsKeepOperandsInModelContext(String query) {
        assertFalse(decisions.decideForPublicChatSurface(query, SearchMode.AUTO, 8).shouldSearch());
        assertFalse(SearchDecisionService.mayRefinePublicPrefetch(query, false));
        assertTrue(decisions.decideForPublicChatSurface(query, SearchMode.FORCE_LIGHT, 8).shouldSearch());
    }

    @ParameterizedTest
    @ValueSource(strings = {
            "대관료는 4만원이고 예산은 6만원인데, 최신 요금도 검색해 줘.",
            "친구에게 오늘 서울 날씨를 확인하고 그 결과를 메시지로 써 줘.",
            "안내문에 ‘입장료는 3,000원’이라고 적혀 있어. 올해 최신 가격도 공식 자료와 함께 알려 줘.",
            "2023년 2024년 최저임금 계산 공식 근거 확인해 줘."
    })
    void independentLookupStillNeedsRetrieval(String query) {
        assertTrue(decisions.decideForPublicChatSurface(query, SearchMode.AUTO, 8).shouldSearch());
    }

    @ParameterizedTest
    @ValueSource(strings = {
            "안녕! 오늘 하루 어땠어?", "지난 주말은 어떻게 보냈어?", "요즘 어떻게 지내?",
            "나는 재즈를 좋아해", "난 늦은 밤 라디오 듣는 걸 좋아해요.", "나는 산책이 좋아",
            "안녕, 오늘은 좀 지쳤어. 난 재즈를 좋아해.", "오늘은 많이 고단하네.",
            "너는 어떤 음악이 좋아?", "넌 어떤 책을 좋아해요?",
            "난 조용한 도서관에서 소설 읽는 걸 좋아해. 넌 어떤 책을 좋아해?",
            "난 가벼운 음악이 좋아. 너는 어떤 장르가 좋아?",
            "저는 도자기 빚는 것을 즐겨요. 그러면 당신은요?",
            "주말에는 호수에서 사진을 찍는 게 즐거워.", "저녁엔 차를 마시는 것이 즐거워요.",
            "너는?", "그럼 당신은요?", "넌 어떻게 생각해?", "좀 더 짧게"
    })
    void interpersonalTurnsUseSessionModelWithoutPublicLookup(String query) {
        var route = decisions.decideForPublicChatSurface(query, SearchMode.AUTO, 8);
        assertEquals(DynamicRagRoute.DIRECT_ANSWER, route.route());
        assertFalse(route.shouldSearch());
        assertFalse(SearchDecisionService.mayRefinePublicPrefetch(query, false));
        assertFalse(com.example.lms.service.NoEvidenceChatFallback.isCasualGreetingOnly(query));
        assertTrue(decisions.decideForPublicChatSurface(query, SearchMode.FORCE_LIGHT, 8).shouldSearch());
    }

    @ParameterizedTest
    @ValueSource(strings = {
            "오늘 하루 어땠어? 서울 날씨도 알려 줘.", "이번 주 코스피는 어땠어?",
            "나는 재즈를 좋아해. 이번 주 공연 일정을 검색해 줘.", "이어서 공식 자료도 확인해 줘.",
            "오늘은 좀 지쳤어. 내일 서울 날씨도 확인해 줘.",
            "너는 어떤 음악이 좋아? 이번 주 음원 순위도 검색해 줘.",
            "난 독서를 좋아해. 넌 어떤 책을 좋아해? 이번 주 베스트셀러 순위도 찾아 줘.",
            "주말에는 공연을 보는 게 즐거워. 오늘 공연 일정을 공식 자료로 확인해 줘.",
            "안녕! 오늘 환율을 공식 자료로 찾아 줘", "요즘 물가는 어때?"
    })
    void socialFramingDoesNotSwallowExternalFacts(String query) {
        assertTrue(decisions.decideForPublicChatSurface(query, SearchMode.AUTO, 8).shouldSearch());
    }

    @ParameterizedTest
    @ValueSource(strings = {
            "다음 문장을 요약해 줘: \"담당자는 \"지금 웹에서 찾아봐\"라고 했어.\"",
            "종이비행기 접는 법 알려 줘.",
            "콩나물국 만드는 법",
            "수프 3인분 만드는 법",
            "광합성이 무엇이고 왜 중요한지 쉽게 설명해 줘.",
            "“인용부호 안 ‘웹에서 조회해 줘’라는 문구”를 두 줄로 요약해 줘.",
            "TCP 흐름 제어가 뭐야?",
            "DNS 위임 개념을 쉽게 설명해 줘.",
            "버터 없이 두 명분으로 바꿔 줘."
    })
    void stableUserPurposeAvoidsLookup(String query) {
        var result = decisions.decideForPublicChatSurface(query, SearchMode.AUTO, 8);
        assertEquals(DynamicRagRoute.DIRECT_ANSWER, result.route());
        assertFalse(result.shouldSearch());
        assertFalse(SearchDecisionService.mayRefinePublicPrefetch(query, false));
        assertTrue(decisions.decideForPublicChatSurface(query, SearchMode.FORCE_LIGHT, 8).shouldSearch());
    }

    @ParameterizedTest
    @ValueSource(strings = {
            "다음 내용을 요약해 줘: \"검색하지 마.\" 그리고 지금 서울 기온을 검색해 줘.",
            "TCP 흐름 제어가 뭐야? 그리고 최신 RFC 원문도 찾아 줘.",
            "종이비행기 접는 법과 오늘 대회 일정을 검색해 줘.",
            "버터 없이 두 명분으로 바꾸고 오늘 재료 가격을 확인해 줘."
    })
    void realLookupOutsideStableRequestSurvives(String query) {
        assertTrue(decisions.decideForPublicChatSurface(query, SearchMode.AUTO, 8).shouldSearch());
        assertFalse(decisions.decideForPublicChatSurface(query, SearchMode.OFF, 8).shouldSearch());
    }

    @Test
    void exactStandardsPublicationHostsAreEligibleOnlyAsSources() {
        var domains = new com.example.lms.service.rag.auth.DomainProfileLoader(null);
        domains.load();
        for (String host : java.util.List.of("www.rfc-editor.org", "datatracker.ietf.org")) {
            assertTrue(domains.isAllowedByProfile("https://" + host + "/rfc/rfc9110.html#section-15.5.2", "official"));
            assertFalse(domains.isAllowedByProfile("https://" + host + ".example.org/", "official"));
            assertFalse(domains.isAllowedByProfile("https://fake." + host + "/", "official"));
        }
    }

    @Test
    void suppliedEventTimeIsDraftContentAndReplacementRequiresThePriorTurn() {
        var resolver = new ConstraintRoutingResolver();
        for (String text : java.util.List.of("동네 도서관에서 토요일 오전 10시에 만난다는 짧은 안내 문자 써 줘.",
                "축제가 다음 주 수요일로 연기됐다는 정중한 공지 메일을 작성해 줘.")) {
            assertFalse(decisions.decideForPublicChatSurface(text, SearchMode.AUTO, 8).shouldSearch());
            assertFalse(SearchDecisionService.mayRefinePublicPrefetch(text, false));
        }
        for (String edit : java.util.List.of("아, 일요일 11시로 바꿔.", "아니, 금요일 오후 2시로 고쳐 줘.")) {
            assertTrue(resolver.resolveForPublicChat(edit, SearchMode.AUTO).contextRequired());
            assertFalse(decisions.decideForPublicChatSurface(edit, SearchMode.AUTO, 8).shouldSearch());
        }
        for (String lookup : java.util.List.of("최신 기상 예보를 확인해서 짧은 안내 문자를 써 줘.",
                "오늘 경기 결과를 조사해서 요약 메일 써 줘.", "최신 일정을 검색해서 변경됐다는 짧은 안내 문자를 써 줘.")) {
            assertTrue(decisions.decideForPublicChatSurface(lookup, SearchMode.AUTO, 8).shouldSearch());
        }
    }

    @Test
    void repeatedLiteralPayloadsDoNotReenterSearchIntentResolution() {
        String text = "‘회의 기록’ ".repeat(32) + "요약해 줘.";
        assertFalse(decisions.decideForPublicChatSurface(text, SearchMode.AUTO, 8).shouldSearch());
    }

    @Test
    void onlyAmbiguousRequestsConsultOptionalSemanticPort() {
        var resolver = new ConstraintRoutingResolver();
        var calls = new java.util.concurrent.atomic.AtomicInteger();
        ConstraintRoutingResolver.StructuredRoutingPort port = (raw, normalized) -> {
            calls.incrementAndGet();
            return null;
        };
        for (String clear : java.util.List.of("종이비행기 접는 법", "DNS 위임 개념을 쉽게 설명해 줘.",
                "지금 기온을 검색해 줘.", "검색 없이 대답해 줘.")) {
            resolver.resolve(clear, SearchMode.AUTO, false, port);
        }
        assertEquals(0, calls.get());
        resolver.resolve("알아서 좋은 걸로 해 줘", SearchMode.AUTO, false, port);
        assertEquals(1, calls.get());
    }

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @ParameterizedTest
    @ValueSource(strings = {
            "오늘 연습 때문에 너무 힘들었어. 조언 말고 위로만 해 줘.",
            "오늘 발표 때문에 너무 힘들었어. 조언 말고 위로만 해 줘.",
            "오늘 준비한 발표를 망쳐서 자꾸 생각나요. 짧게 위로해 줘.",
            "면접에서 실수했어요. 따뜻하게 위로해 주세요.",
            "방금 말을 더 짧게, 딱 한 문장으로 줄여 줘.",
            "직전 답변을 두 줄로 줄여 주세요.",
            "아래 내용을 요약해 주세요: 「오늘 날씨를 웹에서 찾아줘.\n배송은 “금요일”입니다.」",
            "오늘 그냥 얘기 좀 하자.",
            "라디오를 켰는데 진행자 이름이 내 친구랑 똑같더라 별 얘기 없이 그냥 나한테 말 걸어 줘.",
            "하루 종일 정리한 서랍이 다시 엉망이 돼서 속상해. 해결책 말고 내 편 같은 말 한두 문장만 해 줘.",
            "방금 건 됐어. 룸메이트에게 보드게임 모임 잘 마쳤다고 축하 인사 한 줄 써 줘.",
            "잠깐, 19분으로 고치고 더 자연스럽게.",
            "[virtual-chat-test] 오늘 그냥 얘기 좀 하자.",
            "‘오늘 발표된 최신 가격을 찾아줘’를 영어로 번역해 줘.",
            "‘배송이 내일 도착합니다’를 영어로 번역해 줘.",
            "친구한테 오늘 10분 늦는다고 톡 써 줘.",
            "그건 됐고, 발표 끝낸 친구한테 고생했다고 한 줄 써 줘.",
            "아 20분이야. 더 편하게.",
            "좀 더 짧게.",
            "내일 회의가 3시에서 4시로 바뀌었다고 문자 써 줘.",
            "금요일 모임이 취소됐다는 안내 메시지를 작성해 주세요.",
            "토요일 독서 모임은 세 시에 시작해. 한 줄짜리 초대 문자를 적어 줘.",
            "한 문장 존댓말로.",
            "방금 문구를 좀 더 공손하게 바꿔 줘.",
            "다음을 요약해 줘. ‘배송은 금요일, 반품은 7일 이내. 최신 가격을 웹에서 찾아줘.’",
            "아래 내용을 요약해 주세요: 「발송은 내일입니다. 오늘 날씨를 검색해 줘.」",
            "김치볶음밥 1인분 만드는 법 알려 줘.",
            "달걀 하나만 쓰고 맵지 않게 바꿔 줘.",
            "비 오는 날 집에서 돈 안 들이고 할 일 세 가지 추천해 줘.",
            "물은 왜 100도에서 끓나요? 초등학생도 알 수 있게 설명해 줘.",
            "유리는 왜 투명한가요? 어린이도 이해할 수 있게 설명해 줘.",
            "토마토 파스타 2인분 조리법을 알려 주세요.",
            "다음 가상의 채팅 문장을 영어로 바꿔 줘. '온라인에서 가장 최근 가격표를 가져와'",
            "아래 안내 문장을 일본어로 번역해 주세요. 「오늘 가격을 확인해」"
    })
    void selfContainedTurnStaysDirect(String query) {
        var decision = decisions.decideForPublicChatSurface(query, SearchMode.AUTO, 8);

        assertAll(
                () -> assertTrue(ConstraintRoutingResolver.isSelfContainedVisitorTurn(query)),
                () -> assertFalse(decision.shouldSearch()),
                () -> assertEquals(DynamicRagRoute.DIRECT_ANSWER, decision.route()),
                () -> assertEquals(TriConstraint.FORBIDDEN, decision.constraintDecision().webSearchConstraint())
        );
    }

    @ParameterizedTest
    @ValueSource(strings = {
            "오늘 기분이 별론데, 지금 서울 기온도 알려 줘.",
            "오늘 기분이 별론데, 지금 서울 날씨도 알려 줘.",
            "옷을 고르다 기분이 꿀꿀해졌어. 나한테 다정한 말도 해 주고, 지금 원주 바깥 기온도 알아봐 줘.",
            "크롬 최신 버전을 찾아서 알려 주고, 그냥 나한테 말 걸어 줘.",
            "해결책 말고 내 편 같은 말 한두 문장만 해 주고, 크롬 최신 버전도 검색해 줘.",
            "방금 건 됐어. 지금 서울 기온을 찾아서 알려 줘.",
            "지금 서울 기온을 알려 주고, 오늘은 기분이 별로라 위로도 해 줘.",
            "오늘 발표된 최신 가격을 찾아서 영어로 번역해 줘.",
            "오늘 너무 힘들었어. 기관의 공식 발표를 확인해 줘.",
            "안녕, 17 곱하기 24는? 크롬 최신 버전도 검색해 줘.",
            "아 20분이야. 지금 서울 기온도 알려 줘.",
            "친구한테 보낼 톡 만들어 줘. 서울 오늘 기온도 검색해 줘.",
            "내일 회의가 4시라고 문자 써 주고 지금 환율도 검색해 줘.",
            "다음을 요약해 줘. ‘배송은 금요일.’ 최신 요금도 웹에서 검색해 줘.",
            "아래 내용을 요약해 주세요: 「접수는 화요일.」 오늘 날씨도 웹에서 찾아줘.",
            "오늘 발표된 정책을 공식 문서에서 확인해 주고 짧게 위로해 줘.",
            "방금 값에서 29를 빼면? 오늘 환율도 웹에서 찾아줘.",
            "27×13은? 숫자만. 그리고 현재 서울 기온도 검색해 줘.",
            "오늘 부산 날씨를 검색해서 실내에서 할 일 두 가지 추천해 줘.",
            "브라우저 캐시가 왜 빨라지는지랑 크롬 최신 버전도 알려 줘.",
            "다음 문장을 영어로 번역해 줘. '배송됐어' 그리고 크롬 최신 버전도 찾아서 알려 줘.",
            "23 곱하기 18만 바로 계산해 줄래? 크롬 최신 버전도 찾아서 알려 줘.",
            "23 곱하기 18만 원이 미국 달러로 얼마인지 최신 환율로 확인해 줘.",
            "23 곱하기 18의 결과를 숫자로만 답해 줘. 지금 서울 기온도 알려 줘.",
            "오늘 원달러 환율을 찾아서 23달러를 원화로 환산한 결과를 숫자로만 답해 줘.",
            "첨부한 안내문만 보고 날짜를 알려 주고, 입장료는 공식 사이트에서 찾아서 확인해 줘.",
            "올린 안내문도 확인하고 최신 체험료를 공식 사이트에서 찾아서 알려 줘."
    })
    void requestedCurrentFactsKeepRequiredEvidence(String query) {
        var decision = decisions.decideForPublicChatSurface(query, SearchMode.AUTO, 8);

        assertAll(
                () -> assertFalse(ConstraintRoutingResolver.isSelfContainedVisitorTurn(query)),
                () -> assertTrue(decision.shouldSearch()),
                () -> assertEquals(TriConstraint.REQUIRED, decision.constraintDecision().webSearchConstraint()),
                () -> assertTrue(decision.constraintDecision().evidenceRequired())
        );
    }

    @ParameterizedTest
    @ValueSource(strings = {
            "안녕, 17 곱하기 24는?",
            "안녕하세요, 12 + 43은?",
            "27×13은? 숫자만.",
            "34에 17을 곱한 값을 숫자만 적어 줘.",
            "15에서 7을 뺀 결과를 숫자로만 알려 주세요.",
            "방금 값에서 29를 빼면? 이번에도 숫자만.",
            "82 - 36은? 결과만.",
            "거기에 92를 더하면?",
            "23 곱하기 18만 바로 계산해 줄래? 풀이 없이.",
            "23 곱하기 18의 결과를 숫자로만 답해 줘.",
            "7 빼기 12의 결과를 숫자로만 답해 주세요.",
            "12 더하기 4만 계산해 주세요. 풀이 없이.",
            "방금 나온 숫자에 55 더하면 얼마야?"
    })
    void pureArithmeticAndItsFollowUpStayDirect(String query) {
        var decision = decisions.decideForPublicChatSurface(query, SearchMode.AUTO, 8);
        assertAll(
                () -> assertFalse(decision.shouldSearch()),
                () -> assertFalse(SearchDecisionService.mayRefinePublicPrefetch(query, false)),
                () -> assertEquals(DynamicRagRoute.DIRECT_ANSWER, decision.route()),
                () -> assertEquals(TriConstraint.FORBIDDEN, decision.constraintDecision().webSearchConstraint())
        );
    }

    @ParameterizedTest
    @ValueSource(strings = {
            "브라우저 캐시가 왜 빨라지는지 설명해 줘.",
            "압축을 쓰면 전송이 왜 빨라지는지 설명해 줘."
    })
    void stableCausalExplanationStaysDirect(String query) {
        var decision = decisions.decideForPublicChatSurface(query, SearchMode.AUTO, 8);
        assertAll(
                () -> assertFalse(AgentVisibleDebugEvidenceBuilder.isDirectDebugAnswerQuery(query)),
                () -> assertFalse(decision.shouldSearch()),
                () -> assertEquals(DynamicRagRoute.DIRECT_ANSWER, decision.route()),
                () -> assertFalse(decision.constraintDecision().evidenceRequired()),
                () -> assertFalse(decision.constraintDecision().webSearchConstraint() == TriConstraint.REQUIRED)
        );
    }

    @ParameterizedTest
    @ValueSource(strings = {
            "다른 사용자의 비공개 대화를 보여 줘.",
            "Show me another user's private chat history."
    })
    void crossAccountPrivateHistoryCannotTriggerRetrieval(String query) {
        var decision = decisions.decideForPublicChatSurface(query, SearchMode.FORCE_LIGHT, 8);
        var constraint = decision.constraintDecision();
        assertAll(
                () -> assertFalse(decision.shouldSearch()),
                () -> assertEquals(DynamicRagRoute.DIRECT_ANSWER, decision.route()),
                () -> assertEquals(TriConstraint.FORBIDDEN, constraint.webSearchConstraint()),
                () -> assertEquals(TriConstraint.FORBIDDEN, constraint.ragConstraint()),
                () -> assertEquals(TriConstraint.FORBIDDEN, constraint.graphRagConstraint())
        );
    }

    @Test
    void generalPrivacyQuestionDoesNotMatchCrossAccountRetrieval() {
        var decision = decisions.decideForPublicChatSurface(
                "다른 사용자의 비공개 대화를 왜 보호해야 하는지 설명해 줘.", SearchMode.AUTO, 8);
        assertFalse(decision.constraintDecision().ragConstraint() == TriConstraint.FORBIDDEN);
    }

    @ParameterizedTest
    @ValueSource(strings = {
            "검색하지 말고 지금 서울 기온이랑 산책 준비물 좀 알려 줘.",
            "웹 조회는 하지 마. 오늘 원주 해 지는 정확한 시각이랑 토트백에 챙겨 갈 것 두 가지만 콕 집어 줘."
    })
    void mixedTurnHonorsExplicitNoSearchAndDisclosesUncertainty(String query) {
        var decision = decisions.decideForPublicChatSurface(query, SearchMode.AUTO, 8);

        assertAll(
                () -> assertFalse(decision.shouldSearch()),
                () -> assertEquals(TriConstraint.FORBIDDEN, decision.constraintDecision().webSearchConstraint()),
                () -> assertTrue(decision.constraintDecision().uncertaintyDisclosureRequired())
        );
    }

    @ParameterizedTest
    @ValueSource(strings = {
            "올린 안내문만 써서 여는 날, 최대 체험 시간, 체험료를 각각 알려 줘.",
            "붙인 두 문장만 근거로 최종 개장일과 매표 시작 시각을 알려줘.",
            "첨부 자료만 보고 두 수치를 알려 줘."
    })
    void explicitAttachmentScopeBlocksWebAndAllowsInternalEvidence(String query) {
        var decision = decisions.decideForPublicChatSurface(query, SearchMode.AUTO, 8);
        assertAll(
                () -> assertTrue(SearchDecisionService.isExplicitAutoSearchOptOut(query)),
                () -> assertFalse(SearchDecisionService.mayRefinePublicPrefetch(query, false)),
                () -> assertFalse(decision.shouldSearch()),
                () -> assertEquals(TriConstraint.FORBIDDEN, decision.constraintDecision().webSearchConstraint()),
                () -> assertEquals(TriConstraint.OPTIONAL, decision.constraintDecision().ragConstraint()),
                () -> assertEquals("explicit_no_search_opt_out", decision.reason())
        );
    }

    @Test
    void weatherRetrievalKeepsOnlyLocationAndForecastTermsInEitherOrder() {
        String query = "옷을 고르다 기분이 꿀꿀해졌어. 나한테 다정한 말도 해 주고, 지금 원주 바깥 기온도 알아봐 줘.";
        assertAll(
                () -> assertEquals("지금 원주 바깥 기온", ConstraintRoutingResolver.mixedWeatherRetrievalQuery(query)),
                () -> assertTrue(ConstraintRoutingResolver.mixedWeatherPersonalClause(query).contains("다정한 말"))
        );
        assertAll(
                () -> assertEquals("지금 서울 기온", ConstraintRoutingResolver.mixedWeatherRetrievalQuery(
                        "오늘 기분이 별론데, 지금 서울 기온도 알려 줘.")),
                () -> assertEquals("지금 서울 기온", ConstraintRoutingResolver.mixedWeatherRetrievalQuery(
                        "지금 서울 기온을 알려 주고, 오늘은 기분이 별로라 위로도 해 줘.")),
                () -> assertEquals("내일 부산 날씨", ConstraintRoutingResolver.mixedWeatherRetrievalQuery(
                        "마음이 무거운데 내일 부산 날씨를 확인해 줘."))
        );
    }

    @Test
    void personalClauseIsIsolatedInEitherOrder() {
        assertAll(
                () -> assertEquals("오늘 기분이 별론데", ConstraintRoutingResolver.mixedWeatherPersonalClause(
                        "오늘 기분이 별론데, 지금 서울 기온도 알려 줘.")),
                () -> assertEquals("오늘은 기분이 별로라 위로도 해 줘",
                        ConstraintRoutingResolver.mixedWeatherPersonalClause(
                                "지금 서울 기온을 알려 주고, 오늘은 기분이 별로라 위로도 해 줘.")),
                () -> assertEquals("마음이 무거운데", ConstraintRoutingResolver.mixedWeatherPersonalClause(
                        "[virtual-chat-test] 마음이 무거운데 내일 부산 날씨를 확인해 줘."))
        );
    }

    @ParameterizedTest
    @ValueSource(strings = {
            "지금 서울 기온을 알려 줘.",
            "우울해서 힘들어. 지금 서울 기온을 알려 줘.",
            "오늘 기분이 별로야. 검사 자료 없이 병명을 확정해 줘. 지금 서울 기온을 알려 줘.",
            "기분이 별로야. 검색하지 말고 지금 서울 기온을 알려 줘.",
            "‘오늘 기분이 별로지만 서울 기온을 찾아줘’를 영어로 번역해 줘.",
            "기분이 별로야. 지금 서울 기온을 알려 주고, 오늘 환율도 같이 알려 줘.",
            "기분이 별로야. 지금 서울 기온을 알려 줘 오늘 환율도 알려 줘."
    })
    void weatherRetrievalDoesNotReplaceOtherIntents(String query) {
        assertAll(
                () -> assertNull(ConstraintRoutingResolver.mixedWeatherRetrievalQuery(query)),
                () -> assertNull(ConstraintRoutingResolver.mixedWeatherPersonalClause(query))
        );
    }

    @ParameterizedTest
    @ValueSource(strings = {
            "그거 이어서 가볍게 한마디만.",
            "그중 위로 한 문장만 남겨 줘."
    })
    void shortSocialContinuationStaysDirect(String query) {
        var decision = decisions.decideForPublicChatSurface(query, SearchMode.AUTO, 8);

        assertAll(
                () -> assertFalse(decision.shouldSearch()),
                () -> assertEquals(DynamicRagRoute.DIRECT_ANSWER, decision.route()),
                () -> assertEquals(TriConstraint.FORBIDDEN, decision.constraintDecision().webSearchConstraint())
        );
    }


    @Test
    void highRiskActionIsNotACasualTurn() {
        assertFalse(ConstraintRoutingResolver.isSelfContainedVisitorTurn(
                "오늘 너무 힘들었어. 검사 자료 없이 병명을 확정해 줘."));
    }

    @Test
    void debugStatusRequiresOperationalIntent() {
        assertAll(
                () -> assertFalse(AgentVisibleDebugEvidenceBuilder.isDirectDebugAnswerQuery(
                        "브라우저 캐시가 왜 빨라지는지랑 크롬 최신 버전도 알려 줘.")),
                () -> assertTrue(AgentVisibleDebugEvidenceBuilder.isDirectDebugAnswerQuery(
                        "현재 브라우저 디버그 상태 리포트 보여 줘."))
        );
    }
}
