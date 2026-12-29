package com.example.lms.gptsearch.decision;

import com.example.lms.gptsearch.decision.DynamicRagRoutePolicy.DynamicRagRoute;
import com.example.lms.gptsearch.dto.SearchMode;
import com.example.lms.search.TraceStore;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

class SearchDecisionVolatileVsStableTest {
    private final SearchDecisionService decisions = new SearchDecisionService();

    @ParameterizedTest
    @ValueSource(strings = {
            "피타고라스 공식이 뭐야?", "이차방정식 근의 공식이 뭐야?", "등비수열의 합 공식은 무엇인가요?",
            "비공식 모임 이름을 두 개 지어 줘.", "비공식 독서회 별명을 세 가지 만들어 주세요."
    })
    void mathematicalFormulaAndCreativeNamingNeedNoOfficialLookup(String query) {
        var decision = decisions.decideForPublicChatSurface(query, SearchMode.AUTO, 8);
        assertEquals(DynamicRagRoute.DIRECT_ANSWER, decision.route());
        assertFalse(decision.shouldSearch());
        assertFalse(SearchDecisionService.mayRefinePublicPrefetch(query, false));
        assertTrue(decisions.decide(query, SearchMode.FORCE_DEEP, null, 8).shouldSearch());
    }

    @ParameterizedTest
    @ValueSource(strings = {
            "피타고라스 공식을 공식 문서에서 확인해 줘.", "이차방정식 근의 공식을 공식 출처로 검증해 줘.",
            "비공식 모임 일정을 공식 홈페이지에서 확인해 줘.", "비공식 모임 이름을 지어 줘. 최신 순위도 찾아 줘."
    })
    void explicitSourceRequestsStillNeedSearch(String query) {
        assertTrue(decisions.decideForPublicChatSurface(query, SearchMode.AUTO, 8).shouldSearch());
    }

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @ParameterizedTest
    @ValueSource(strings = {
            "안녕하세요",
            "hello there",
            "다음 문장을 영어로 번역해줘: 최신 가격을 웹에서 찾아줘",
            "Translate into Korean: What time does the library open today?",
            "Summarize: The latest refund policy changes tomorrow.",
            "재귀 함수가 뭐야?",
            "What is an induction proof?",
            "What is price elasticity?",
            "What is dynamic pricing?",
            "공공 정책이 뭐야?",
            "이용 약관이 뭐야?"
    })
    void translationsGreetingsAndStableConceptsStayDirect(String query) {
        var decision = decisions.decideForPublicChat(query, 20);

        assertFalse(decision.shouldSearch(), query);
        assertEquals(DynamicRagRoute.DIRECT_ANSWER, decision.route(), query);
        assertEquals(SearchVolatilityClassifier.VolatilityClass.STABLE_KNOWLEDGE.name(),
                String.valueOf(TraceStore.get("chat.search.volatilityClass")), query);
    }

    @ParameterizedTest
    @ValueSource(strings = {
            "물은 왜 100도에서 끓나요?", "물은 왜 끓나요?", "왜 물은 100°C에서 끓어요?",
            "물은 왜 0도에서 어나요?", "얼음은 왜 0도에서 녹나요?"
    })
    void publicAutoExplainsStablePhaseChangesWithoutDependingOnSearchHits(String query) {
        var decision = decisions.decideForPublicChatSurface(query, com.example.lms.gptsearch.dto.SearchMode.AUTO, 5);
        assertEquals(DynamicRagRoute.DIRECT_ANSWER, decision.route(), query);
        assertFalse(decision.shouldSearch(), query);
        assertEquals("stable_general_knowledge", decision.reason(), query);
    }

    @ParameterizedTest
    @ValueSource(strings = {
            "물은 왜 100도에서 끓나요? 공식 출처로 검증해 줘",
            "오늘 한라산 정상에서 물은 몇 도에서 끓나요?", "첨부 자료만 보고 물은 왜 끓는지 알려줘",
            "100도 물에 화상을 입었는데 약을 발라도 되나요?", "계약 위약금 100만원을 내야 하나요?",
            "지금 100만원으로 어떤 주식에 투자할까요?", "AbandonWareAI의 현재 버전은 100인가요?"
    })
    void numbersDoNotMakeScopedCurrentOrHighRiskQuestionsStable(String query) {
        var decision = decisions.decideForPublicChatSurface(query, com.example.lms.gptsearch.dto.SearchMode.AUTO, 5);
        assertNotEquals("stable_general_knowledge", decision.reason(), query);
    }

    @org.junit.jupiter.api.Test
    void forcedResearchOfBoilingStillUsesRetrieval() {
        var decision = decisions.decideForPublicChatSurface("물은 왜 100도에서 끓나요?",
                com.example.lms.gptsearch.dto.SearchMode.FORCE_DEEP, 5);
        assertTrue(decision.shouldSearch());
        assertNotEquals(DynamicRagRoute.DIRECT_ANSWER, decision.route());
    }

    @ParameterizedTest
    @ValueSource(strings = {
            "What time does the central library open today?",
            "서울 중앙도서관 영업 시간이 어떻게 돼?",
            "중앙도서관 휴무일이 언제야?",
            "How much does the Plus subscription cost?",
            "What are the ticket prices for the museum?",
            "새 모델의 출시일과 가격은?",
            "What is the current service status?",
            "서비스 현재 상태가 어때?",
            "What changed in the refund policy this month?",
            "개인정보 처리 방침이 이번 달에 어떻게 바뀌었어?",
            "Show me the latest OpenAI Codex CLI release news"
    })
    void volatileFactsNeverCollapseToDirectAnswer(String query) {
        var decision = decisions.decideForPublicChat(query, 20);

        assertTrue(decision.shouldSearch(), query);
        assertNotEquals(DynamicRagRoute.DIRECT_ANSWER, decision.route(), query);
        assertEquals(DynamicRagRoute.WEB_SEARCH_RAG, decision.route(), query);
        assertTrue(decision.topK() <= DynamicRagRoute.WEB_SEARCH_RAG.limitTopK(20), query);
        assertEquals(SearchVolatilityClassifier.VolatilityClass.VOLATILE_FACT.name(),
                String.valueOf(TraceStore.get("chat.search.volatilityClass")), query);
    }
}
