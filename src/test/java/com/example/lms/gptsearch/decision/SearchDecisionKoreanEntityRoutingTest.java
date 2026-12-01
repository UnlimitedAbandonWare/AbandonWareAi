package com.example.lms.gptsearch.decision;

import com.example.lms.gptsearch.decision.DynamicRagRoutePolicy.DynamicRagRoute;
import com.example.lms.search.TraceStore;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;
import org.junit.jupiter.params.provider.ValueSource;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

class SearchDecisionKoreanEntityRoutingTest {
    private final SearchDecisionService decisions = new SearchDecisionService();

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @ParameterizedTest
    @CsvSource({
            "헤비가 뭐야?, LITE_RAG",
            "스텔라이브 헤비가 누구야?, WEB_SEARCH_RAG",
            "뉴진스가 뭐야?, LITE_RAG",
            "다박이 뭐야?, LITE_RAG",
            "OpenAI Codex CLI web_search 설정 옵션이 뭐야?, LITE_RAG",
            "MCP가 뭐야?, LITE_RAG",
            "FAISS가 뭐야?, LITE_RAG",
            "Codex가 뭐야?, LITE_RAG",
            "OpenAI Codex가 뭐야?, LITE_RAG",
            "C++가 뭐야?, LITE_RAG",
            "헤비 최신 소식이 뭐야?, WEB_SEARCH_RAG"
    })
    void entityDefinitionsUseBoundedSearch(String query, DynamicRagRoute expectedRoute) {
        var decision = decisions.decideForPublicChat(query, 10);

        assertTrue(decision.shouldSearch(), query);
        assertEquals(expectedRoute, decision.route(), query);
        assertEquals(SearchDecision.Depth.LIGHT, decision.depth(), query);
        if (expectedRoute == DynamicRagRoute.LITE_RAG) {
            assertEquals("bounded_factual_lookup", decision.reason(), query);
            assertEquals(4, decision.topK(), query);
        }
    }

    @ParameterizedTest
    @ValueSource(strings = {
            "재귀 함수가 뭐야?",
            "RAG가 뭐야?",
            "다형성이 뭐야?",
            "125 곱하기 8은?",
            "안녕하세요",
            "다음 문장을 영어로 번역해줘: 오늘 날씨가 좋다",
            "다음 글을 요약해줘: 최신 모델의 출시일은 내일이다.",
            "아까 내가 한 질문이 뭐야?",
            "사과가 뭐야?",
            "Recursion이 뭐야?",
            "이 파일이 뭐야?",
            "그게 뭐야?",
            "다형성의 정의를 일반적인 개념으로 두 문장만 설명해줘. 최신 정보나 외부 검색이 꼭 필요한 주제는 아니야."
    })
    void localAndFoundationalQuestionsAnswerDirectly(String query) {
        var decision = decisions.decideForPublicChat(query, 10);

        assertFalse(decision.shouldSearch(), query);
        assertEquals(DynamicRagRoute.DIRECT_ANSWER, decision.route(), query);
    }
}
