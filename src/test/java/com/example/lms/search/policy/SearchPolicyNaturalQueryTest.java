package com.example.lms.search.policy;

import com.example.lms.nlp.QueryIntentSignals;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;

import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

class SearchPolicyNaturalQueryTest {

    private final SearchPolicyEngine engine = new SearchPolicyEngine();

    @Test
    void comparativeColloquialQueriesUseDisambiguateRegardlessOfPunctuation() {
        for (String query : List.of(
                "스커크 베스나 누가 더 쌤",
                "스커크랑 베스나 중 누가 더 강해?",
                "Python or Java, which is better?")) {
            var signals = QueryIntentSignals.analyze(query);
            assertTrue(signals.comparisonDetected(), query);
            SearchPolicyDecision decision = engine.decide(query, Map.of());
            assertEquals(SearchPolicyMode.DISAMBIGUATE, decision.mode(), query);
            assertTrue(decision.reason().startsWith("intent-comparative"), decision.reason());
        }
    }

    @Test
    void recencyAndExactVersionInputsUseDifferentAllocation() {
        SearchPolicyDecision recency = engine.decide("오늘 최신 버전 변경사항 알려줘", Map.of());
        assertEquals(SearchPolicyMode.RECALL, recency.mode());
        assertEquals("intent-recency", recency.reason());

        SearchPolicyDecision exactVersion = engine.decide("v1.0.1", Map.of());
        assertEquals(SearchPolicyMode.PRECISION, exactVersion.mode());
        assertEquals("intent-special-input", exactVersion.reason());
        assertTrue(exactVersion.maxFinalQueries() <= 6);
        assertEquals(0, exactVersion.maxExpansions());
    }

    @Test
    void conditionalComparisonsProduceEntityAndConditionPreservingVariants() {
        String query = "고부하 상황에서는 루멘과 베스나 중 누가 더 유리해?";
        var signals = QueryIntentSignals.analyze(query);
        assertTrue(signals.comparisonDetected());
        assertFalse(signals.conditionQualifier().isBlank());

        SearchPolicyDecision decision = engine.decide(query, Map.of());
        assertEquals(SearchPolicyMode.DISAMBIGUATE, decision.mode());

        AdaptiveSearchQueryVariants.Plan plan = AdaptiveSearchQueryVariants.plan(
                query, List.of(), options(4, false, false, false, 4_000L, 400L));
        assertTrue(plan.enabled());
        assertEquals(query, plan.queries().get(0));
        assertTrue(plan.queries().size() >= 2, plan.queries().toString());
        assertTrue(plan.queries().size() <= 4, plan.queries().toString());
        List<String> entityPreserving = plan.variants().stream()
                .filter(variant -> variant.contains("루멘") && variant.contains("베스나"))
                .toList();
        assertFalse(entityPreserving.isEmpty(), plan.queries().toString());
        assertTrue(entityPreserving.stream().anyMatch(variant -> variant.contains("고부하")),
                plan.queries().toString());
        assertTrue(plan.variantLaneDiagnostics().stream()
                        .anyMatch(lane -> "verification:comparison_entities".equals(lane.laneLabel())),
                plan.variantLaneDiagnostics().toString());
        assertTrue(plan.perCallMs() >= 400L);
    }

    @Test
    void versionedComparisonVariantsPreserveVersionedEntities() {
        String query = "Python 3.12 versus Java 21 성능 비교";
        var signals = QueryIntentSignals.analyze(query);
        assertTrue(signals.comparisonDetected());
        assertEquals(List.of("Python 3.12", "Java 21"), signals.comparisonOperands());

        AdaptiveSearchQueryVariants.Plan plan = AdaptiveSearchQueryVariants.plan(
                query, List.of(), options(3, false, false, false, 4_000L, 400L));
        assertTrue(plan.variants().stream()
                        .anyMatch(variant -> variant.contains("Python 3.12") && variant.contains("Java 21")),
                plan.queries().toString());
        assertTrue(plan.queries().stream().noneMatch(variant -> variant.contains("__KQN_PROTECTED")),
                plan.queries().toString());
    }

    @Test
    void pureConditionalQueryUsesBalancedPolicyAndConditionedVariant() {
        String query = "고부하 상황에서는 캐시 사용량을 알려줘";
        var signals = QueryIntentSignals.analyze(query);
        assertFalse(signals.comparisonDetected());
        assertFalse(signals.conditionQualifier().isBlank());

        SearchPolicyDecision decision = engine.decide(query, Map.of());
        assertEquals(SearchPolicyMode.BALANCED, decision.mode());
        assertEquals("intent-conditional", decision.reason());

        AdaptiveSearchQueryVariants.Plan plan = AdaptiveSearchQueryVariants.plan(
                query, List.of(), options(3, false, false, false, 4_000L, 400L));
        assertEquals(2, plan.queries().size(), plan.queries().toString());
        assertTrue(plan.variants().stream().allMatch(variant -> variant.contains("고부하 상황에서는")),
                plan.queries().toString());
    }

    @Test
    void cancelledComparisonDoesNotBecomeComparativePolicyOrFanout() {
        String query = "루멘 vs 베스나 비교하지 말고 루멘만 설명해 줘";
        var signals = QueryIntentSignals.analyze(query);
        assertTrue(signals.hasNegationOrException());
        assertFalse(signals.comparisonDetected());

        SearchPolicyDecision decision = engine.decide(query, Map.of());
        assertNotEquals(SearchPolicyMode.DISAMBIGUATE, decision.mode());
        assertFalse(decision.reason().startsWith("intent-comparative"), decision.reason());

        AdaptiveSearchQueryVariants.Plan plan = AdaptiveSearchQueryVariants.plan(
                query, List.of(), options(4, false, false, false, 4_000L, 400L));
        assertEquals(1, plan.queries().size(), plan.queries().toString());
        assertEquals(query, plan.queries().get(0));
        assertEquals("negated-comparison", plan.triggerReason());
    }

    @Test
    void specialInputsArePreservedWithoutEagerExtraCalls() {
        for (String input : List.of(
                "https://example.com/v1.0.1",
                "v1.0.1",
                "`compare(A, B)`")) {
            var signals = QueryIntentSignals.analyze(input);
            assertTrue(signals.hasSpecialInput(), input);
            assertFalse(signals.comparisonDetected(), input);

            SearchPolicyDecision decision = engine.decide(input, Map.of());
            assertEquals(SearchPolicyMode.PRECISION, decision.mode(), input);

            AdaptiveSearchQueryVariants.Plan plan = AdaptiveSearchQueryVariants.plan(
                    input, List.of(), options(4, false, false, false, 4_000L, 400L));
            assertEquals(List.of(input), plan.queries(), input);
            assertEquals("special-input", plan.triggerReason(), input);
        }
    }

    @Test
    void specialInputsCanExpandAfterProviderEmptyWhilePreservingLiteral() {
        String query = "v1.0.1";
        AdaptiveSearchQueryVariants.Plan recovery = AdaptiveSearchQueryVariants.plan(
                query, List.of(), options(3, true, false, false, 4_000L, 400L));
        assertEquals(query, recovery.queries().get(0));
        assertTrue(recovery.queries().size() > 1, recovery.queries().toString());
        assertTrue(recovery.queries().size() <= 3, recovery.queries().toString());
        assertTrue(recovery.queries().stream().allMatch(candidate -> candidate.contains("v1.0.1")),
                recovery.queries().toString());
    }

    @Test
    void searchOffAndBudgetFencesAreNotBypassedByIntentSignals() {
        String query = "오늘 스커크랑 베스나 중 누가 더 강해?";
        for (Map<String, Object> meta : List.of(
                Map.<String, Object>of("searchPolicyMode", "OFF"),
                Map.<String, Object>of("searchMode", "OFF"))) {
            SearchPolicyDecision decision = engine.decide(query, meta);
            assertEquals(SearchPolicyMode.OFF, decision.mode());
            assertEquals(5, engine.tunePlannerMaxQueries(5, decision));
            assertEquals(List.of("base"), engine.apply(List.of("base"), query, decision));
        }

        AdaptiveSearchQueryVariants.Plan disabled = AdaptiveSearchQueryVariants.plan(
                query, List.of(), new AdaptiveSearchQueryVariants.Options(
                        AdaptiveSearchQueryVariants.Provider.NAVER,
                        false, 4, 4_000L, 4_000L, 400L, false, false, false));
        assertFalse(disabled.enabled());
        assertEquals(List.of(query), disabled.queries());

        AdaptiveSearchQueryVariants.Plan lowBudget = AdaptiveSearchQueryVariants.plan(
                query, List.of(), options(4, false, false, false, 700L, 400L));
        assertEquals(1, lowBudget.queries().size(), lowBudget.queries().toString());
        assertEquals("budget", lowBudget.triggerReason());

        AdaptiveSearchQueryVariants.Plan maxOne = AdaptiveSearchQueryVariants.plan(
                query, List.of(), options(1, false, false, false, 4_000L, 400L));
        assertEquals(1, maxOne.queries().size(), maxOne.queries().toString());
    }

    @ParameterizedTest
    @ValueSource(longs = {800L, 1_000L})
    void recencyVariantsFitTheAffordableQueryLimit(long budgetMs) {
        String query = "오늘 최신 버전 변경사항 알려줘";
        long floorMs = 400L;
        var budget = options(4, false, false, false, budgetMs, floorMs);

        var plan = AdaptiveSearchQueryVariants.plan(query, List.of(), budget);
        assertEquals("recency-query", plan.triggerReason());
        assertTrue(plan.queries().size() <= 2);
        assertTrue(plan.queries().size() * floorMs <= budgetMs);
        assertTrue(plan.queries().size() * plan.perCallMs() <= budgetMs);

        var withBaseCandidates = AdaptiveSearchQueryVariants.plan(
                query, List.of("first candidate", "second candidate", "third candidate"), budget);
        assertEquals(List.of(query, "first candidate"), withBaseCandidates.queries());
        assertEquals(0, withBaseCandidates.sliceCount());
        assertEquals(0, withBaseCandidates.expansionCount());
    }

    @Test
    void singleCallUsesAvailableTimeWhenBudgetIsBelowTheFloor() {
        var plan = AdaptiveSearchQueryVariants.plan(
                "release notes", List.of(), options(4, false, false, false, 300L, 400L));
        assertEquals(List.of("release notes"), plan.queries());
        assertEquals(300L, plan.perCallMs());
    }

    @Test
    void fencedCodeKeepsItsWhitespaceInQueryPlans() {
        String fencedCode = "```python\nif ready:\n    print(r\"$output\\cache\")\n```";
        String query = "  explain\t this\n" + fencedCode + "\n  snippet  ";
        var plan = AdaptiveSearchQueryVariants.plan(
                query, List.of(), options(4, false, false, false, 4_000L, 400L));
        assertEquals("special-input", plan.triggerReason());
        assertEquals(List.of("explain this " + fencedCode + " snippet"), plan.queries());

        String openFence = "~~~python\r\n\tprint(1)  ";
        var openPlan = AdaptiveSearchQueryVariants.plan(
                openFence, List.of(), options(4, false, false, false, 4_000L, 400L));
        assertEquals(List.of(openFence), openPlan.queries());
    }

    private static AdaptiveSearchQueryVariants.Options options(
            int maxQueries,
            boolean providerEmpty,
            boolean afterFilterStarved,
            boolean recallMode,
            long budgetMs,
            long floorMs) {
        return new AdaptiveSearchQueryVariants.Options(
                AdaptiveSearchQueryVariants.Provider.NAVER,
                true,
                maxQueries,
                budgetMs,
                budgetMs,
                floorMs,
                recallMode,
                providerEmpty,
                afterFilterStarved);
    }
}
