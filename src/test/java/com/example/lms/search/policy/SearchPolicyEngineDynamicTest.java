package com.example.lms.search.policy;

import com.example.lms.gptsearch.decision.DynamicRagRoutePolicy.DynamicRagRoute;
import com.example.lms.nlp.QueryIntentSignals;
import com.example.lms.service.FollowUpTopicCarryoverHelper;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.*;

class SearchPolicyEngineDynamicTest {
    private final SearchPolicyEngine engine = new SearchPolicyEngine();

    @Test
    void boundsDecompositionByRouteAndPreservesPrimaryIdentity() {
        var planned = List.of("original primary phrase", "second clause", "third clause", "fourth clause", "extra");
        var decision = engine.decide("recent supply chain dependencies", Map.of());
        assertEquals(1, engine.tunePlannerMaxQueries(8, decision, DynamicRagRoute.WEB_SEARCH_RAG, false));
        assertEquals(3, engine.tunePlannerMaxQueries(8, decision, DynamicRagRoute.GRAPH_RAG, true));
        assertEquals(planned.subList(0, 1), engine.apply(planned, "raw", decision, DynamicRagRoute.LITE_RAG, true));
        assertEquals(planned.subList(0, 3), engine.apply(planned, "raw", decision, DynamicRagRoute.GRAPH_RAG, true));
        assertTrue(engine.tuneTopK(24, decision, DynamicRagRoute.LITE_RAG) <= 4);
        assertTrue(engine.tuneVecTopK(24, decision, DynamicRagRoute.LITE_RAG) <= 4);
    }

    @Test
    void recognizesGenericTemporalRelationStalenessAndTimelessDefinitionCues() {
        var release = QueryIntentSignals.analyze("When is the launch availability for the reference device?");
        assertTrue(release.hasReleaseAvailabilityCue());
        assertTrue(release.hasTimeSensitiveFactCue());

        var relation = QueryIntentSignals.analyze("Explain how the components interact in the supply-chain architecture.");
        assertTrue(relation.hasMultiHopRelationCue());

        var stale = QueryIntentSignals.analyze("Was the specification updated since last month?");
        assertTrue(stale.hasStalenessRecheckCue());

        var definition = QueryIntentSignals.analyze("Explain how a heat pump works.");
        assertTrue(definition.hasTimelessDefinitionCue());
        assertFalse(QueryIntentSignals.analyze("What is the latest release date?").hasTimelessDefinitionCue());
        assertTrue(QueryIntentSignals.analyze("아까 검색한 장치의 가격은?").hasPriorEntityAttributeCue());

        var quoted = QueryIntentSignals.analyze("인용 \"still true supply chain\" 확인");
        assertFalse(quoted.hasStalenessRecheckCue());
        assertFalse(quoted.hasMultiHopRelationCue());
    }

    @Test
    void distinguishesPriorAttributeReuseFromStalenessFreshLookup() {
        String prior = "아까 검색한 모델의 배터리 용량은?";
        String stale = "아까 검색한 모델의 배터리 용량, 지금도 맞아?";

        assertTrue(FollowUpTopicCarryoverHelper.isPriorAttributeFollowUp(prior));
        assertFalse(FollowUpTopicCarryoverHelper.isPriorAttributeFollowUp(stale));
        assertFalse(FollowUpTopicCarryoverHelper.isStalenessRecheckFollowUp(prior));
        assertTrue(FollowUpTopicCarryoverHelper.isStalenessRecheckFollowUp(stale));
        assertTrue(FollowUpTopicCarryoverHelper.isFollowUpQuery(prior));
        assertTrue(FollowUpTopicCarryoverHelper.isFollowUpQuery(stale));
        assertFalse(FollowUpTopicCarryoverHelper.hasExplicitTopicShift(prior, "reference model"));
        assertFalse(FollowUpTopicCarryoverHelper.hasExplicitTopicShift(stale, "reference model"));

        assertEquals(SearchPolicyMode.PRECISION, engine.decide(prior, Map.of()).mode());
        assertEquals("intent-prior-attribute", engine.decide(prior, Map.of()).reason());
        assertEquals(SearchPolicyMode.PRECISION, engine.decide(stale, Map.of()).mode());
        assertEquals("intent-staleness", engine.decide(stale, Map.of()).reason());
    }

    @Test
    void adaptsRelationDecompositionAndRewriteBudgetsToRoute() {
        String query = "Explain the supply chain dependencies between components.";
        var decision = engine.decide(query, Map.of());
        assertEquals(SearchPolicyMode.RECALL, decision.mode());
        assertEquals(1, engine.tunePlannerMaxQueries(8, decision, DynamicRagRoute.WEB_SEARCH_RAG, false));
        assertEquals(3, engine.tunePlannerMaxQueries(8, decision, DynamicRagRoute.GRAPH_RAG, false));
        assertEquals(4, engine.tunePlannerMaxQueries(8, decision, DynamicRagRoute.HYBRID_AGENTIC_RAG, false));

        var lite = engine.adaptDecisionForRoute(decision, DynamicRagRoute.LITE_RAG);
        assertEquals(1, lite.maxFinalQueries());
        assertFalse(lite.expansionEnabled());
        assertEquals(0.0d, lite.rewriteExplorationRate());
        var hybrid = engine.adaptDecisionForRoute(decision, DynamicRagRoute.HYBRID_AGENTIC_RAG);
        assertEquals(4, hybrid.maxFinalQueries());
        assertEquals(3, hybrid.maxExpansions());
        assertTrue(hybrid.rewriteExplorationRate() > 0.0d);
        assertTrue(hybrid.rewriteExplorationRate() < decision.rewriteExplorationRate());

        var planned = List.of(query, "component dependency chain", "architecture contradiction check", "extra lane");
        assertEquals(planned.subList(0, 1), engine.apply(planned, query, decision, DynamicRagRoute.WEB_SEARCH_RAG, false));
        assertEquals(planned.subList(0, 3), engine.apply(planned, query, decision, DynamicRagRoute.GRAPH_RAG, false));
    }

    @Test
    void stalenessAddsOnlyOneVerificationRewriteInsideTheWebBudget() {
        String query = "그 정보가 지금도 맞아?";
        var decision = engine.decide(query, Map.of());
        assertEquals(SearchPolicyMode.PRECISION, decision.mode());
        assertEquals(2, engine.tunePlannerMaxQueries(8, decision, DynamicRagRoute.WEB_SEARCH_RAG, false));

        var web = engine.apply(List.of(query), query, decision, DynamicRagRoute.WEB_SEARCH_RAG, false);
        assertEquals(2, web.size());
        assertEquals(query, web.get(0));
        assertTrue(web.get(1).contains("최신 공식 확인"));
        assertEquals(List.of(query), engine.apply(List.of(query), query, decision, DynamicRagRoute.LITE_RAG, false));
    }
}
