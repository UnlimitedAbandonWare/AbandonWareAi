package com.example.lms.service.web;

import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

class BraveSearchOfficialPassageTest {

    @Test
    void ranksTheDecisiveThirdExcerptInsideTheDownstreamPromptBudget() {
        String decisive = "A compact constructor validates parameters in its body. It then initializes each component field.";
        var excerpts = new ObjectMapper().createArrayNode()
                .add("Records are a language feature.")
                .add("Records may implement interfaces. ".repeat(8))
                .add(decisive)
                .add("The chapter documents nested classes.")
                .add("The chapter also covers enums.");
        String description = "Language Specification: chapter 8.";
        String picked = BraveSearchService.selectOfficialProviderPassage(
                excerpts, description, "Java record의 컴팩트 생성자 필드 초기화");
        assertEquals(decisive, picked);
        assertTrue(picked.length() <= 325);
        assertEquals(description, BraveSearchService.selectOfficialProviderPassage(excerpts, description, "enum types"));
    }

    @Test
    void ranksQueryRelevantTechnicalExcerptBeyondCompactRecords() {
        String decisive = "Sealed classes restrict which classes may extend them by declaring their permitted subclasses.";
        var excerpts = new ObjectMapper().createArrayNode()
                .add("Sealed classes were added to the Java platform.")
                .add("The chapter describes enum constants.")
                .add(decisive);
        String description = "Java Language Specification: sealed classes.";
        String picked = BraveSearchService.selectOfficialProviderPassage(
                excerpts, description, "How do sealed classes restrict subclasses in Java?");
        assertEquals(decisive, picked);
    }

    @Test
    void keepsDescriptionWhenExtraExcerptsAreNotQueryRelevant() {
        var excerpts = new ObjectMapper().createArrayNode()
                .add("The chapter describes enum constants.")
                .add("Package members are either classes or interfaces.");
        String description = "Java Language Specification: sealed classes.";
        String picked = BraveSearchService.selectOfficialProviderPassage(
                excerpts, description, "How do sealed classes restrict subclasses in Java?");
        assertEquals(description, picked);
    }

    @Test
    void prefersRicherExcerptWhenDescriptionOnlyRepeatsQueryTerms() {
        String decisive = "A sealed class restricts which classes may extend it by declaring permitted subclasses.";
        var excerpts = new ObjectMapper().createArrayNode().add(decisive);
        String picked = BraveSearchService.selectOfficialProviderPassage(
                excerpts, "Sealed classes.", "What is a Java sealed class?");
        assertEquals(decisive, picked);
    }

    @Test
    void retainsPreciseEnumTypePassageWithoutSelectingMereMentions() {
        String decisive = "Enum types declare a fixed set of constants before the class body.";
        var excerpts = new ObjectMapper().createArrayNode()
                .add("The chapter also covers enums.")
                .add(decisive);
        String picked = BraveSearchService.selectOfficialProviderPassage(
                excerpts, "Language Specification: chapter 8.", "Java enum types");
        assertEquals(decisive, picked);
    }

    @Test
    void ignoresDocumentNumberNoiseWhenMatchingTechnicalPassage() {
        String decisive = "JEP 455 allows primitive types in instanceof patterns, widening pattern matching.";
        var excerpts = new ObjectMapper().createArrayNode().add(decisive);
        String picked = BraveSearchService.selectOfficialProviderPassage(
                excerpts, "JEP 455: Primitive Types in Patterns", "What does JEP 455 say about primitive types in instanceof?");
        assertEquals(decisive, picked);
    }

    @Test
    void matchesKoreanTechnicalTermsAgainstEnglishExcerpts() {
        String decisive = "Sealed classes restrict which classes may extend them by declaring permitted subclasses.";
        var excerpts = new ObjectMapper().createArrayNode().add(decisive);
        String picked = BraveSearchService.selectOfficialProviderPassage(
                excerpts, "Sealed classes.", "자바 sealed 클래스 제한 규칙");
        assertEquals(decisive, picked);
    }

    @Test
    void widensExtraSnippetRequestsOnlyForDocumentationOrTechnicalQueries() {
        assertTrue(BraveSearchService.shouldRequestExtraSnippets(
                "How do sealed classes restrict subclasses in Java?", null));
        assertFalse(BraveSearchService.shouldRequestExtraSnippets("best restaurants in Seoul", null));
    }

    @Test
    void usesAlreadyFetchedExtraSnippetsWithoutChangingResultUrl() throws Exception {
        String decisive = "Sealed classes restrict which classes may extend them by declaring their permitted subclasses.";
        String url = "https://docs.oracle.com/javase/specs/jls/se21/html/jls-8.html#jls-8.1";
        String json = """
                {"web":{"results":[{"title":"Sealed Classes","description":"Java Language Specification: sealed classes.","url":"%s","extra_snippets":["The chapter describes enum constants.","%s"]}]}}
                """.formatted(url, decisive);
        var service = new BraveSearchService(new BraveSearchProperties(
                true, "https://example.invalid", "", 1.0, 2000, 500L, 200L, 2000L));
        var method = BraveSearchService.class.getDeclaredMethod("extractSnippetsFromJson", String.class, int.class,
                com.example.lms.util.QueryTypeHeuristics.JavaOfficialSource.class, String.class);
        method.setAccessible(true);
        @SuppressWarnings("unchecked")
        java.util.List<String> snippets = (java.util.List<String>) method.invoke(service, json, 1, null,
                "How do sealed classes restrict subclasses in Java?");
        assertEquals(1, snippets.size());
        assertTrue(snippets.get(0).contains(decisive));
        assertTrue(snippets.get(0).contains("URL: " + url));
    }
}
