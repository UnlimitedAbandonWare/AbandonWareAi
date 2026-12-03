package com.example.lms.service.web;

import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

class BraveSearchOfficialPassageTest {

    @Test
    void currentReleaseUsesFreshSearchAndACacheNamespaceDistinctFromLegacyResults() {
        String query = "아스테라에서 요즘 가장 최근에 새로 출시된 캐릭터가 누구야? 복각과 예정된 발표도 구분해 줘.";
        assertEquals("pm", BraveSearchService.freshnessWindow(query));
        assertEquals(query + "-5-freshness-pm", BraveSearchService.searchCacheKey(query, 5));
        assertEquals("pm", BraveSearchService.freshnessWindow("그런데 아스테라에서 최근에 나온 캐릭터가 뭐야?"));
        assertEquals("pm", BraveSearchService.freshnessWindow("아스테라 최근 신규 캐릭터 출시"));
        assertEquals("pm", BraveSearchService.freshnessWindow("Which characters were released recently in Astera?"));

        String history = "아스테라에서 2025년 상반기에 출시된 캐릭터와 현재 복각 목록을 비교해 줘.";
        assertEquals("", BraveSearchService.freshnessWindow(history));
        assertEquals(history + "-5", BraveSearchService.searchCacheKey(history, 5));
        assertEquals("", BraveSearchService.freshnessWindow("최신 Java 문서에서 record 생성자 규칙은?"));
        assertEquals("", BraveSearchService.freshnessWindow("아스테라가 최근 3개월 동안 출시한 제품"));
        assertEquals("", BraveSearchService.freshnessWindow("Astera launches in the past 3 months"));
        assertEquals("", BraveSearchService.freshnessWindow("요즘 녹음에 나온 목소리가 뭐야?"));
    }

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

    @Test
    void carriesOnlyBoundCompleteReleaseExcerptAlongsideTheMainSnippet() throws Exception {
        String description = "Orion Studio improves vegetation authoring.";
        String relevant = "Canopy Designer is now Production-Ready for vegetation authoring in Orion Studio.";
        String unrelated = "Stream Archive is now Production-Ready for exporting finance reports.";
        String clipped = "Vegetation Paint is now Production-Ready with …";
        String url = "https://example.org/news/orion-studio-4-2-is-now-available";
        var payload = new ObjectMapper().createObjectNode();
        var item = payload.putObject("web").putArray("results").addObject();
        item.put("title", "Orion Studio 4.2 is now available");
        item.put("description", description);
        item.put("url", url);
        item.putArray("extra_snippets").add(unrelated).add(clipped).add(relevant);
        var service = new BraveSearchService(new BraveSearchProperties(
                true, "https://example.invalid", "", 1.0, 2000, 500L, 200L, 2000L));
        var parse = BraveSearchService.class.getDeclaredMethod("extractSnippetsFromJson", String.class, int.class,
                com.example.lms.util.QueryTypeHeuristics.JavaOfficialSource.class, String.class);
        parse.setAccessible(true);
        var results = (java.util.List<?>) parse.invoke(service, payload.toString(), 1, null,
                "오리온 스튜디오 최근 추천 기능 공식 릴리스 노트");
        String restored = results.get(0).toString();
        assertTrue(restored.contains(description));
        assertTrue(restored.contains(relevant));
        assertTrue(restored.endsWith("URL: " + url));
        assertFalse(restored.contains(unrelated));
        assertFalse(restored.contains(clipped));
        assertTrue(BraveSearchService.shouldRequestExtraSnippets("latest Orion Studio official release notes", null));
    }
}
