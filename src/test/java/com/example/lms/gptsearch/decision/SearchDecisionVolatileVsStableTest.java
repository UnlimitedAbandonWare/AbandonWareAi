package com.example.lms.gptsearch.decision;

import com.example.lms.gptsearch.decision.DynamicRagRoutePolicy.DynamicRagRoute;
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
