package com.example.lms.util;

import com.example.lms.gptsearch.decision.SearchDecisionService;
import org.junit.jupiter.api.Test;

import java.util.List;

import static org.junit.jupiter.api.Assertions.*;

class ConversationalRecommendationTest {
    @Test
    void scopedAndUnscopedRecommendationsHaveTheSameSubjectAcrossColloquialForms() {
        for (String query : List.of("가상 게임에서 네리아랑 좋은 조합이 뭐냐",
                "가상 게임에서 네리아랑 좋은 조합이 뭐냐?", "가상 게임에서 네리아와 좋은 조합은?",
                "가상 게임에서 네리아 하고 좋은 조합은?", "가상 게임에서 네리아를 넣어서 좋은 조합은?",
                "네리아 조합 추천", "네리아와 잘 맞는 캐릭터", "네리아랑 같이 쓸 만한 애는?")) {
            var recommendation = QueryTypeHeuristics.recommendationEntityQuestion(query);
            assertNotNull(recommendation, query);
            assertEquals("네리아", recommendation.subject().name(), query);
            assertTrue(new SearchDecisionService().decideForPublicChat(query, null).shouldSearch(), query);
        }
    }

    @Test
    void similarWordsAndMultiSubjectInstructionsDoNotBecomeASingleRecommendationAnchor() {
        var target = new QueryTypeHeuristics.ScopedEntity("", "네리아");
        assertTrue(target.isMentionedIn("네리아랑 좋은 조합"));
        assertFalse(target.isMentionedIn("새네리아랑 https://example.org/네리아 네리아아카이브"));
        assertNull(QueryTypeHeuristics.recommendationEntityQuestion("네리아와 알드린을 비교해"));
        assertNull(QueryTypeHeuristics.recommendationEntityQuestion("알드린 말고 네리아를 넣어서 좋은 조합은?"));
        assertNull(QueryTypeHeuristics.recommendationEntityQuestion("네리아와 알드린 조합 비교해줘"));
        assertNull(QueryTypeHeuristics.recommendationEntityQuestion("네리아와 알드린이 잘 맞는 파티는?"));
    }

    @Test
    void negativeSearchPermissionAndInstructionCorrectionsStaySeparateFromNamedSubjects() {
        for (String suffix : List.of(". 웹 검색은 하지 마", ", 추가 검색하지 말고 지금 대화만으로 답해줘")) {
            var recommendation = QueryTypeHeuristics.recommendationEntityQuestion("네리아랑 좋은 조합은?" + suffix);
            assertNotNull(recommendation);
            assertEquals("네리아", recommendation.subject().name());
        }
        assertNull(QueryTypeHeuristics.explicitSubjectCorrection("원문 말고 요약"));
        assertEquals("네리아 조합 알려줘",
                QueryTypeHeuristics.explicitSubjectCorrection("알드린 말고 네리아 조합 알려줘").searchTerms());
        assertEquals("네리아 조합 알려줘",
                QueryTypeHeuristics.explicitSubjectCorrection("아니, 알드린이 아니라 네리아야. 조합 알려줘").searchTerms());
        assertEquals("네리아 조합 알려줘",
                QueryTypeHeuristics.explicitSubjectCorrection("아니, 알드린이 아니라 네리아야, 조합 알려줘").searchTerms());
        assertFalse(QueryTypeHeuristics.isExplicitCreativeRequest("상상해서 답하지 말고 근거를 알려줘"));
        assertTrue(QueryTypeHeuristics.isExplicitCreativeRequest("네리아의 가상 대사를 써줘"));
    }
}
