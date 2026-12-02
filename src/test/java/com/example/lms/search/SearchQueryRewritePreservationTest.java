package com.example.lms.search;

import org.junit.jupiter.api.Test;

import java.lang.reflect.InvocationTargetException;
import java.lang.reflect.Method;
import java.util.List;

import static org.junit.jupiter.api.Assertions.assertAll;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

class SearchQueryRewritePreservationTest {

    @Test
    void constraintsPreserveEntityVersionsDatesAndSearchOperators() {
        String original = "Spring Boot 3.2 site:docs.spring.io after:2024-01-01 "
                + "before:2024-12-31 -deprecated \"reference documentation\"";
        String retained = original + " upgrade notes";

        assertTrue(SearchQueryConstraints.hasConstraints(original));
        assertTrue(SearchQueryConstraints.preserves(original, retained));
        assertAll(
                () -> assertFalse(SearchQueryConstraints.preserves(original,
                        retained.replace("Boot 3.2", "Boot"))),
                () -> assertFalse(SearchQueryConstraints.preserves(original,
                        retained.replace("site:docs.spring.io ", ""))),
                () -> assertFalse(SearchQueryConstraints.preserves(original,
                        retained.replace("after:2024-01-01 ", ""))),
                () -> assertFalse(SearchQueryConstraints.preserves(original,
                        retained.replace("before:2024-12-31 ", ""))),
                () -> assertFalse(SearchQueryConstraints.preserves(original,
                        retained.replace("2024-01-01", "2023-01-01"))),
                () -> assertFalse(SearchQueryConstraints.preserves(original,
                        retained.replace("-deprecated ", ""))),
                () -> assertFalse(SearchQueryConstraints.preserves(original,
                        retained.replace("\"reference documentation\"", "reference documentation")))
        );
    }

    @Test
    void constraintsKeepCompleteNaturalLanguageNegationClauses() {
        String original = "스프링부트 3.2 인증 제외하고 공식 문서만";

        assertTrue(SearchQueryConstraints.hasConstraints(original));
        assertTrue(SearchQueryConstraints.preserves(original, original + " 최신 문서"));
        assertAll(
                () -> assertFalse(SearchQueryConstraints.preserves(original,
                        original.replace("인증 제외하고 ", ""))),
                () -> assertFalse(SearchQueryConstraints.preserves(original,
                        original.replace("제외하고", "포함"))),
                () -> assertFalse(SearchQueryConstraints.preserves(original,
                        "스프링부트 3.2 공식 문서만"))
        );
    }

    @Test
    void hygieneKeepsKoreanParticlesEntitiesDatesNegationsAndOperators() {
        String particles = "스프링부트에서 3.2.12 변경점은 인증 말고 site:docs 2024-01-01 이후";
        String range = "스프링부트에서 2024년 1월부터 2024년 3월까지 인증 제외 변경점";

        List<String> sanitized = QueryHygieneFilter.sanitize(List.of(particles, range), 4, 0.80d);

        assertEquals(List.of(particles + ".", range + "."), sanitized);
        assertAll(
                () -> assertTrue(sanitized.get(0).contains("스프링부트에서")),
                () -> assertTrue(sanitized.get(0).contains("3.2.12")),
                () -> assertTrue(sanitized.get(0).contains(" 말고 ")),
                () -> assertTrue(sanitized.get(0).contains("site:docs")),
                () -> assertTrue(sanitized.get(0).contains("2024-01-01")),
                () -> assertTrue(sanitized.get(1).contains("2024년 1월부터")),
                () -> assertTrue(sanitized.get(1).contains("2024년 3월까지")),
                () -> assertTrue(sanitized.get(1).contains(" 인증 제외 ")),
                () -> assertFalse(sanitized.get(0).contains("__KQN_PROTECTED_")),
                () -> assertFalse(sanitized.get(1).contains("__KQN_PROTECTED_"))
        );
    }

    @Test
    void codexRewriteAcceptsOnlyCandidatesRetainingEveryConstraint() throws Exception {
        String original = "Spring Boot 3.2 site:docs.spring.io after:2024-01-01";

        assertRewriteAccepted(original, original + " configuration");
        assertAll(
                () -> assertRewriteRejected(original,
                        "Spring Boot 3.2 after:2024-01-01 configuration"),
                () -> assertRewriteRejected(original,
                        "Spring Boot 3.2 site:docs.spring.io configuration"),
                () -> assertRewriteRejected(original,
                        "Spring site:docs.spring.io after:2024-01-01 configuration"),
                () -> assertRewriteRejected(original,
                        "Spring Boot 3.2 site:docs.spring.io after:2023-01-01 configuration")
        );
    }

    @Test
    void codexRewriteRejectsParaphrasesThatCanDropNegationOrLogicalOperators() throws Exception {
        String negated = "Spring Boot 3.2 authentication without deprecated methods";
        assertRewriteAccepted(negated, negated);
        assertAll(
                () -> assertRewriteRejected(negated,
                        "Spring Boot 3.2 authentication methods"),
                () -> assertRewriteRejected(negated,
                        "Spring Boot 3.2 authentication excluding deprecated methods")
        );

        String logical = "Spring Boot 3.2 AND site:docs.spring.io";
        assertRewriteAccepted(logical, logical);
        assertRewriteRejected(logical, "Spring Boot 3.2 site:docs.spring.io");
    }

    @Test
    void codexRewriteKeepsKoreanEntityStemsAndTimeframesAcrossParticles() throws Exception {
        String particle = "스프링부트에서 변경점";
        assertRewriteAccepted(particle, "스프링부트 변경점");
        assertRewriteRejected(particle, "스프링부트");

        String versionedParticle = "스프링부트에서 3.2 변경점";
        assertRewriteAccepted(versionedParticle, versionedParticle);
        assertRewriteRejected(versionedParticle, "스프링부트 3.2 변경점");

        String timeframe = "스프링부트 3.2 2024년 1월 이후 변경점";
        assertRewriteAccepted(timeframe, timeframe + " 세부");
        assertAll(
                () -> assertRewriteRejected(timeframe,
                        "스프링부트 3.2 2024년 1월 변경점 세부"),
                () -> assertRewriteRejected(timeframe,
                        "스프링부트 3.2 변경점 세부")
        );
    }

    private static void assertRewriteAccepted(String original, String candidate) throws Exception {
        Object task = parseRewrite(original, candidate);
        assertNotNull(task);
        assertEquals(candidate, rewrittenQuery(task));
    }

    private static void assertRewriteRejected(String original, String candidate) throws Exception {
        assertNull(parseRewrite(original, candidate));
    }

    private static Object parseRewrite(String original, String candidate) throws Exception {
        Class<?> type = Class.forName("com.example.lms.search.provider.CodexResearchTask");
        Method parse = type.getDeclaredMethod("parse", String.class, String.class);
        parse.setAccessible(true);
        String json = "{\"query\":" + jsonQuote(candidate) + ",\"reason\":\"freshness\"}";
        try {
            return parse.invoke(null, json, original);
        } catch (InvocationTargetException failure) {
            throw new AssertionError("CodexResearchTask.parse threw", failure.getCause());
        }
    }

    private static String rewrittenQuery(Object task) throws Exception {
        Method query = task.getClass().getDeclaredMethod("query");
        query.setAccessible(true);
        return (String) query.invoke(task);
    }

    private static String jsonQuote(String value) {
        return "\"" + value.replace("\\", "\\\\").replace("\"", "\\\"") + "\"";
    }
}
