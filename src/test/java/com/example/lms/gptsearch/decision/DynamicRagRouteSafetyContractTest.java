package com.example.lms.gptsearch.decision;

import com.example.lms.gptsearch.decision.DynamicRagRoutePolicy.DefinitionIntent;
import com.example.lms.gptsearch.decision.DynamicRagRoutePolicy.DynamicRagRoute;
import com.example.lms.gptsearch.decision.DynamicRagRoutePolicy.Freshness;
import com.example.lms.gptsearch.decision.RoutingConstraintDecision.TriConstraint;
import com.example.lms.nlp.QueryIntentSignals;
import com.example.lms.gptsearch.dto.SearchMode;
import com.example.lms.search.TraceStore;
import java.util.List;
import java.util.Set;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;
import org.junit.jupiter.params.provider.ValueSource;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

class DynamicRagRouteSafetyContractTest {
    private final SearchDecisionService decisions = new SearchDecisionService();

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @Test
    void publicInternalGraphQuestionRequiresGraphWithoutWebSearch() {
        var decision = decisions.decideForPublicChatSurface("이 홈페이지에서는 GraphRAG가 어떻게 작동해?", SearchMode.AUTO, 6);

        assertFalse(decision.shouldSearch());
        assertEquals(DynamicRagRoute.GRAPH_RAG, decision.route());
        assertEquals(TriConstraint.FORBIDDEN, decision.constraintDecision().webSearchConstraint());
        assertEquals(TriConstraint.REQUIRED, decision.constraintDecision().ragConstraint());
        assertEquals(TriConstraint.REQUIRED, decision.constraintDecision().graphRagConstraint());
    }

    @Test
    void publicAutoKeepsLookupWordsInsideTheTextBeingTranslated() {
        var transform = decisions.decideForPublicChatSurface(
                "이 문장만 영어로 번역해 줘: 오늘 최신 기사를 찾아 주세요.", SearchMode.AUTO, 12);
        assertEquals(DynamicRagRoute.DIRECT_ANSWER, transform.route());
        assertFalse(transform.shouldSearch());

        var lookup = decisions.decideForPublicChatSurface(
                "오늘 최신 기사를 웹에서 찾아서 영어로 번역해 줘.", SearchMode.AUTO, 12);
        assertTrue(lookup.shouldSearch());
    }

    @Test
    void policySelectsFiveTiersWithLeastCostlyRoute() {
        assertSelection(DynamicRagRoute.DIRECT_ANSWER, SearchDecision.Depth.LIGHT, "general_concept_definition",
                select("재귀 함수가 뭐야?", Freshness.STABLE_KNOWLEDGE, DefinitionIntent.GENERAL_CONCEPT,
                        false, false, false, false, false, true));

        assertSelection(DynamicRagRoute.LITE_RAG, SearchDecision.Depth.LIGHT, "prior_entity_attribute",
                select("아까 검색한 모델의 배터리 용량은?", Freshness.UNSPECIFIED, DefinitionIntent.NONE,
                        false, false, false, false, false, true));

        assertSelection(DynamicRagRoute.WEB_SEARCH_RAG, SearchDecision.Depth.LIGHT, "current_or_verified_fact",
                select("What time does the central library open today?", Freshness.VOLATILE_FACT, DefinitionIntent.NONE,
                        false, false, false, false, false, true));

        assertSelection(DynamicRagRoute.GRAPH_RAG, SearchDecision.Depth.DEEP, "multi_hop_relation",
                select("Explain the supply chain dependencies between chips and servers",
                        Freshness.UNSPECIFIED, DefinitionIntent.NONE,
                        false, false, false, false, false, true));

        assertSelection(DynamicRagRoute.HYBRID_AGENTIC_RAG, SearchDecision.Depth.DEEP, "relation_requires_cross_check",
                select("Verify the latest contradictions in the supply chain reports",
                        Freshness.VOLATILE_FACT, DefinitionIntent.NONE,
                        false, false, false, false, false, true));
    }

    @Test
    void explicitLookupPlusVerificationEscalatesToHybridAgenticRag() {
        var selection = select("Search the web and cross-check the facts",
                Freshness.UNSPECIFIED, DefinitionIntent.NONE,
                true, true, false, false, false, true);

        assertSelection(DynamicRagRoute.HYBRID_AGENTIC_RAG, SearchDecision.Depth.DEEP,
                "explicit_cross_verification", selection);
    }

    @Test
    void routeBudgetsIncreaseOnlyWithRetrievalCost() {
        assertEquals(0, DynamicRagRoute.DIRECT_ANSWER.limitTopK(50));
        assertEquals(4, DynamicRagRoute.LITE_RAG.limitTopK(50));
        assertEquals(8, DynamicRagRoute.WEB_SEARCH_RAG.limitTopK(50));
        assertEquals(10, DynamicRagRoute.GRAPH_RAG.limitTopK(50));
        assertEquals(12, DynamicRagRoute.HYBRID_AGENTIC_RAG.limitTopK(50));

        assertEquals(0, DynamicRagRoute.DIRECT_ANSWER.maxQueries());
        assertEquals(1, DynamicRagRoute.LITE_RAG.maxQueries());
        assertEquals(2, DynamicRagRoute.WEB_SEARCH_RAG.maxQueries());
        assertEquals(3, DynamicRagRoute.GRAPH_RAG.maxQueries());
        assertEquals(4, DynamicRagRoute.HYBRID_AGENTIC_RAG.maxQueries());

        assertFalse(DynamicRagRoute.DIRECT_ANSWER.usesGraph());
        assertFalse(DynamicRagRoute.LITE_RAG.usesGraph());
        assertFalse(DynamicRagRoute.WEB_SEARCH_RAG.usesGraph());
        assertTrue(DynamicRagRoute.GRAPH_RAG.usesGraph());
        assertTrue(DynamicRagRoute.HYBRID_AGENTIC_RAG.usesGraph());
    }

    @Test
    void routeMetadataAlignsWithTeamCombatCostAndSkillTriggers() {
        assertEquals(List.of(), DynamicRagRoute.DIRECT_ANSWER.agentRoles());
        assertEquals(List.of("pre_support", "burst_attack"), DynamicRagRoute.LITE_RAG.agentRoles());
        assertEquals(List.of("pre_support", "burst_attack", "recovery_swap"),
                DynamicRagRoute.WEB_SEARCH_RAG.agentRoles());
        assertEquals(List.of("pre_support", "burst_attack", "parallel_linkage", "recovery_swap"),
                DynamicRagRoute.GRAPH_RAG.agentRoles());
        assertEquals(List.of("pre_support", "burst_attack", "parallel_linkage", "defense_verify",
                        "recovery_swap", "recirculate"),
                DynamicRagRoute.HYBRID_AGENTIC_RAG.agentRoles());

        assertFalse(DynamicRagRoute.DIRECT_ANSWER.requiresIndependentVerify());
        assertFalse(DynamicRagRoute.LITE_RAG.requiresIndependentVerify());
        assertFalse(DynamicRagRoute.WEB_SEARCH_RAG.requiresIndependentVerify());
        assertFalse(DynamicRagRoute.GRAPH_RAG.requiresIndependentVerify());
        assertTrue(DynamicRagRoute.HYBRID_AGENTIC_RAG.requiresIndependentVerify());

        assertFalse(DynamicRagRoute.DIRECT_ANSWER.earlyStopOnSufficientEvidence());
        assertTrue(DynamicRagRoute.LITE_RAG.earlyStopOnSufficientEvidence());
        assertTrue(DynamicRagRoute.WEB_SEARCH_RAG.earlyStopOnSufficientEvidence());
        assertFalse(DynamicRagRoute.GRAPH_RAG.earlyStopOnSufficientEvidence());
        assertFalse(DynamicRagRoute.HYBRID_AGENTIC_RAG.earlyStopOnSufficientEvidence());

        for (DynamicRagRoute route : DynamicRagRoute.values()) {
            assertEquals(Set.of(401, 403, 429), route.cooldownNonRetryable(), route.name());
        }
    }

    @ParameterizedTest
    @ValueSource(strings = {
            "안녕하세요",
            "hello there",
            "다음 문장을 영어로 번역해줘: 최신 가격을 웹에서 찾아줘",
            "Summarize: The latest model launches tomorrow.",
            "검색해서 확인하지 마. 알고 있는 대로 두 문장으로 답해줘.",
            "재귀 함수가 뭐야?",
            "What is an induction proof?",
            "다형성의 정의를 일반적인 개념으로 두 문장만 설명해줘. 최신 정보나 외부 검색이 꼭 필요한 주제는 아니야."
    })
    void greetingsTransformsAndStableConceptsSkipSearch(String query) {
        var decision = decisions.decideForPublicChat(query, 20);

        assertFalse(decision.shouldSearch(), query);
        assertEquals(DynamicRagRoute.DIRECT_ANSWER, decision.route(), query);
        assertEquals(SearchDecision.Depth.LIGHT, decision.depth(), query);
        assertEquals(20, decision.topK(), query);
    }

    @ParameterizedTest
    @CsvSource({
            "What time does the central library open today?, WEB_SEARCH_RAG",
            "서울 중앙도서관 영업 시간이 어떻게 돼?, WEB_SEARCH_RAG",
            "Search the web for the population of Tallinn, WEB_SEARCH_RAG",
            "웹에서 오늘 중앙도서관 영업 시간을 찾아줘, WEB_SEARCH_RAG",
            "Verify the latest contradictions in the supply chain reports, HYBRID_AGENTIC_RAG"
    })
    void recencyAndExplicitSearchEscalateBeyondDirectAnswer(String query, DynamicRagRoute expectedRoute) {
        var decision = decisions.decideForPublicChat(query, 20);

        assertTrue(decision.shouldSearch(), query);
        assertEquals(expectedRoute, decision.route(), query);
        assertTrue(decision.topK() <= expectedRoute.limitTopK(20), query);
    }

    private static DynamicRagRoutePolicy.Selection select(String query, Freshness freshness,
                                                          DefinitionIntent definition, boolean explicitLookup,
                                                          boolean verification, boolean namedSubject,
                                                          boolean localOrRecommendation, boolean sessionContext,
                                                          boolean inferFacts) {
        return DynamicRagRoutePolicy.select(QueryIntentSignals.analyze(query), freshness, definition,
                explicitLookup, verification, namedSubject, localOrRecommendation, sessionContext, inferFacts);
    }

    private static void assertSelection(DynamicRagRoute route, SearchDecision.Depth depth, String reason,
                                        DynamicRagRoutePolicy.Selection selection) {
        assertEquals(route, selection.route());
        assertEquals(depth, selection.depth());
        assertEquals(reason, selection.reason());
    }
}
