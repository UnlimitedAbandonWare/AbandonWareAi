package com.example.lms.search.policy;

import org.junit.jupiter.api.Test;

import java.util.List;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

class FreshnessVolatilityPolicyTest {

    @Test
    void stableConceptsAreStableKnowledge() {
        for (String query : List.of(
                "What is object-oriented programming?",
                "Explain how a heat pump works.",
                "인덱스의 작동 원리를 설명해줘",
                "What is dynamic pricing?",
                "What is version control?",
                "What is weather forecasting?",
                "환불 정책이란?")) {
            assertEquals(FreshnessVolatilityPolicy.VolatilityClass.STABLE_KNOWLEDGE,
                    FreshnessVolatilityPolicy.classify(query), query);
        }
    }

    @Test
    void hoursPricingPoliciesAndLiveStatusAreVolatileFacts() {
        for (String query : List.of(
                "스타벅스 강남점 영업시간 알려줘",
                "What are the opening hours for the museum?",
                "OpenAI API pricing today",
                "AWS refund policy",
                "현재 서버 상태는?",
                "Is the service down right now?",
                "latest release version of Java")) {
            assertEquals(FreshnessVolatilityPolicy.VolatilityClass.VOLATILE_FACT,
                    FreshnessVolatilityPolicy.classify(query), query);
        }
    }

    @Test
    void generalEntityAndComparisonQuestionsAreSemiStable() {
        for (String query : List.of(
                "Compare Python and Java for backend development",
                "Who founded Microsoft?",
                "Explain the supply chain dependencies between components.",
                "Best practices for database indexing")) {
            assertEquals(FreshnessVolatilityPolicy.VolatilityClass.SEMI_STABLE,
                    FreshnessVolatilityPolicy.classify(query), query);
        }
    }

    @Test
    void cacheBypassIsRecommendedOnlyForVolatileFacts() {
        assertTrue(FreshnessVolatilityPolicy.VolatilityClass.VOLATILE_FACT.cacheBypassRecommended());
        assertFalse(FreshnessVolatilityPolicy.VolatilityClass.STABLE_KNOWLEDGE.cacheBypassRecommended());
        assertFalse(FreshnessVolatilityPolicy.VolatilityClass.SEMI_STABLE.cacheBypassRecommended());

        assertTrue(FreshnessVolatilityPolicy.cacheBypassRecommended(
                FreshnessVolatilityPolicy.VolatilityClass.VOLATILE_FACT));
        assertTrue(FreshnessVolatilityPolicy.cacheBypassRecommended(
                FreshnessVolatilityPolicy.classify("museum opening hours")));
        assertFalse(FreshnessVolatilityPolicy.cacheBypassRecommended(
                FreshnessVolatilityPolicy.classify("What is object-oriented programming?")));
        assertFalse(FreshnessVolatilityPolicy.cacheBypassRecommended(
                FreshnessVolatilityPolicy.classify("Compare Python and Java")));
        assertFalse(FreshnessVolatilityPolicy.cacheBypassRecommended(null));
    }

    @Test
    void detectsContradictoryLiveStatusSignals() {
        assertTrue(FreshnessVolatilityPolicy.sourceConflictDetected(List.of(
                "The museum is open now.",
                "The museum is closed now.")));
        assertTrue(FreshnessVolatilityPolicy.sourceConflictDetected(List.of(
                "The service is available now.",
                "The service is not available now.")));
        assertTrue(FreshnessVolatilityPolicy.sourceConflictDetected(List.of(
                "서비스는 현재 운영 중입니다.",
                "서비스는 현재 운영 중단 상태입니다.")));
        assertFalse(FreshnessVolatilityPolicy.sourceConflictDetected(List.of(
                "The museum is open now.",
                "The museum is open today.")));
    }

    @Test
    void detectsConflictingPricesHoursVersionsAndPolicyWindows() {
        assertTrue(FreshnessVolatilityPolicy.sourceConflictDetected(List.of(
                "The basic plan price is $10 per month.",
                "The basic plan price is $12 per month.")));
        assertTrue(FreshnessVolatilityPolicy.sourceConflictDetected(List.of(
                "Opening hours: 9 AM to 5 PM",
                "Opening hours: 10 AM to 6 PM")));
        assertTrue(FreshnessVolatilityPolicy.sourceConflictDetected(List.of(
                "영업시간: 9시 30분",
                "영업시간: 9시 45분")));
        assertTrue(FreshnessVolatilityPolicy.sourceConflictDetected(List.of(
                "The basic plan price is $10 per month.",
                "The basic plan price is 12 dollars per month.")));
        assertTrue(FreshnessVolatilityPolicy.sourceConflictDetected(List.of(
                "Latest version is 1.2.3",
                "Latest version is 1.2.4")));
        assertTrue(FreshnessVolatilityPolicy.sourceConflictDetected(List.of(
                "Refund policy: refunds are allowed within 30 days.",
                "Refund policy: refunds are allowed within 14 days.")));
    }

    @Test
    void doesNotReportConflictsForCompatibleOrInsufficientEvidence() {
        assertFalse(FreshnessVolatilityPolicy.sourceConflictDetected(null));
        assertFalse(FreshnessVolatilityPolicy.sourceConflictDetected(List.of()));
        assertFalse(FreshnessVolatilityPolicy.sourceConflictDetected(List.of("only one source")));
        assertFalse(FreshnessVolatilityPolicy.sourceConflictDetected(List.of(
                "The basic plan price is $10 per month.",
                "The basic plan price is $10 per month; the pro plan is $20 per month.")));
        assertFalse(FreshnessVolatilityPolicy.sourceConflictDetected(List.of(
                "Weekday opening hours: 9 AM to 5 PM",
                "Weekend opening hours: 10 AM to 6 PM")));
        assertFalse(FreshnessVolatilityPolicy.sourceConflictDetected(List.of(
                "Python is a programming language.",
                "Java is a programming language.")));
    }

    @Test
    void nullAndBlankQueriesUseTheSafeStableFallback() {
        assertEquals(FreshnessVolatilityPolicy.VolatilityClass.STABLE_KNOWLEDGE,
                FreshnessVolatilityPolicy.classify(null));
        assertEquals(FreshnessVolatilityPolicy.VolatilityClass.STABLE_KNOWLEDGE,
                FreshnessVolatilityPolicy.classify("   "));
    }
}
