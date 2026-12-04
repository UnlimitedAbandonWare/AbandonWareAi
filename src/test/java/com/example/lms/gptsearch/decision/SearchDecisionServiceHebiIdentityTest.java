package com.example.lms.gptsearch.decision;

import com.example.lms.gptsearch.decision.DynamicRagRoutePolicy.DynamicRagRoute;
import com.example.lms.search.TraceStore;
import com.example.lms.util.QueryTypeHeuristics;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;

import java.util.List;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

class SearchDecisionServiceHebiIdentityTest {

    private final SearchDecisionService decisions = new SearchDecisionService();

    @Test
    void keepsExplicitScopeWhenHangulLocativeTouchesLatinName() {
        for (String query : List.of("나루토에서Hebi가 뭐야?", "나루토에서의Hebi가 뭐야?")) {
            var scoped = QueryTypeHeuristics.scopedEntityQuestion(query);
            assertNotNull(scoped, query);
            assertEquals("나루토 Hebi", scoped.searchTerms());
            assertFalse(QueryTypeHeuristics.isAmbiguousOrNamedEntityDefinition(query), query);
            assertTrue(decisions.decideForPublicChat(query, 5).shouldSearch(), query);
        }
        assertTrue(QueryTypeHeuristics.isAmbiguousOrNamedEntityDefinition("Hebi가 뭐야?"));
    }

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @Test
    void routesAmbiguousHangulAcronymAndShortLatinEntityQuestionsToLiteRag() {
        for (String query : List.of(
                "Hebi가 뭐냐?",
                "Hebi가 뭐야?",
                "헤비가 뭐야?",
                "헤비가 뭐냐?",
                "HEBI가 뭐냐?",
                "BTS가 뭐야?",
                "Ado가 뭐냐?",
                "3M이 뭐냐?")) {
            assertTrue(QueryTypeHeuristics.isAmbiguousOrNamedEntityDefinition(query), query);
            var decision = decisions.decideForPublicChat(query, 5);
            assertTrue(decision.shouldSearch(), query);
            assertEquals(DynamicRagRoute.LITE_RAG, decision.route(), query);
        }
        assertTrue(QueryTypeHeuristics.isAmbiguousOrNamedEntityDefinition("BoA가 누구냐?"));
        var personDecision = decisions.decideForPublicChat("BoA가 누구냐?", 5);
        assertTrue(personDecision.shouldSearch());
        assertEquals(DynamicRagRoute.WEB_SEARCH_RAG, personDecision.route());
    }

    @Test
    void keepsTimelessConceptQuestionsOnDirectAnswerCaseInsensitively() {
        for (String query : List.of(
                "Heap이 뭐야?",
                "heap이 뭐야?",
                "재귀 함수가 뭐야?",
                "재귀함수가 뭐야?",
                "TCP가 뭐냐?",
                "정렬이 뭐냐?",
                "RAG가 뭐야?")) {
            assertFalse(QueryTypeHeuristics.isAmbiguousOrNamedEntityDefinition(query), query);
            var decision = decisions.decideForPublicChat(query, 5);
            assertFalse(decision.shouldSearch(), query);
            assertEquals(DynamicRagRoute.DIRECT_ANSWER, decision.route(), query);
        }
    }

    @Test
    void preservesExplicitContextRoutesWithoutOverridingToGenericEntity() {
        var jpScoped = QueryTypeHeuristics.scopedEntityQuestion("일본어에서 hebi가 뭐야?");
        assertNotNull(jpScoped);
        assertEquals("일본어 hebi", jpScoped.searchTerms());
        assertFalse(QueryTypeHeuristics.isAmbiguousOrNamedEntityDefinition("일본어 hebi 뜻이 뭐야?"));

        var narutoScoped = QueryTypeHeuristics.scopedEntityQuestion("나루토에서 Hebi가 뭐야?");
        assertNotNull(narutoScoped);
        assertEquals("나루토 Hebi", narutoScoped.searchTerms());
        assertTrue(decisions.decideForPublicChat("나루토에서 Hebi가 뭐야?", 5).shouldSearch());
        assertTrue(decisions.decideForPublicChat("버추얼 아티스트 Hebi가 누구냐?", 5).shouldSearch());
    }
}
