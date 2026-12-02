package com.example.lms.service.correction;

import org.junit.jupiter.api.Test;

import java.io.IOException;
import java.io.InputStreamReader;
import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.Map;
import java.util.Set;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

class DomainTermCorrectionRobustnessTest {

    private static AsrEntityCorrectionService service() throws IOException {
        var loader = DomainTermCorrectionRobustnessTest.class.getClassLoader();
        try (var in = loader.getResourceAsStream("asr/entity-lexicon.tsv")) {
            assertNotNull(in, "asr/entity-lexicon.tsv must be on the test runtime classpath");
            var corrector = AsrEntityCorrector.parse(
                    new InputStreamReader(in, StandardCharsets.UTF_8), Map.of());
            return new AsrEntityCorrectionService("on", corrector, null);
        }
    }

    @Test
    void validRareEntitiesRemainVerbatim() throws Exception {
        var service = service();
        for (String input : List.of(
                "원신에서 스커크 성능 알려줘",
                "원신에서 베스나 성능 알려줘",
                "베스나랑 스커크 중 누가 더 세니?",
                "베스나 조합과 스커크 조합을 비교해줘")) {
            assertEquals(input, service.correctForSearch(input, List.of(), List.of(), "test"), input);
        }
    }

    @Test
    void technicalIdentifiersVersionsAndMixedScriptTermsRemainVerbatim() throws Exception {
        var service = service();
        for (String input : List.of(
                "원신에서 Skirk2 빌드 비교해줘",
                "원신에서 skirk2 빌드 비교해줘",
                "원신에서 스커크2 빌드 비교해줘",
                "원신에서 스커크V2 빌드 비교해줘",
                "원신에서 MavuikaPrime 빌드 비교해줘",
                "원신에서 Skirx 빌드 비교해줘",
                "GPT-6.2 SOL 버전 비교해줘",
                "swe-2-1-max 설정 알려줘",
                "LangChain4j 1.0.1 설정은 Java 17에서 확인")) {
            assertEquals(input, service.correctForSearch(input, List.of(), List.of(), "test"), input);
        }
    }

    @Test
    void nbestConsistentUnknownNameIsNotOverridden() throws Exception {
        var service = service();
        String input = "원신에서 스카크 빌드 알려줘";
        var nbest = List.of(
                new AsrEntityCorrector.Hypothesis(input, 0.91),
                new AsrEntityCorrector.Hypothesis("원신에서 스카크 빌드 알려줘", 0.73));
        assertEquals(input, service.correctForSearch(input, List.of(), nbest, "test"));
        var result = service.evaluate(input, List.of(), nbest);
        assertTrue(result.decisions().stream().noneMatch(d -> "applied".equals(d.verdict())));
    }

    @Test
    void genuineHangulAsrTyposStillCorrect() throws Exception {
        var service = service();
        assertEquals("원신에서 스커크 빌드 알려줘",
                service.correctForSearch("원신에서 스컹크 빌드 알려줘", List.of(), List.of(), "test"));
        assertEquals("원신에서 푸리나 빌드 알려줘",
                service.correctForSearch("원신에서 후리나 빌드 알려줘", List.of(), List.of(), "test"));
        assertEquals("원신에서 마비카 빌드 알려줘",
                service.correctForSearch("원신에서 마키바 빌드 알려줘", List.of(), List.of(), "test"));
    }

    @Test
    void dictionaryProtectsHighIntegrityIdentifiersWithoutDeletingCatalogTerms() {
        var dictionary = new DefaultDomainTermDictionary();
        Set<String> found = dictionary.findKnownTerms(
                "Skirk2 스커크V2 GPT-6.2 SOL swe-2-1-max LangChain4j 1.0.1 600x600 ChatWorkflow.java");
        for (String expected : List.of(
                "Skirk2", "스커크V2", "GPT-6.2", "SOL", "swe-2-1-max",
                "LangChain4j", "1.0.1", "600x600", "ChatWorkflow.java")) {
            assertTrue(found.contains(expected), expected + " missing from " + found);
        }
        assertTrue(dictionary.allTerms().containsAll(Set.of("스커크", "Skirk", "마비카", "Mavuika")));
    }

    @Test
    void dictionaryDoesNotInventCatalogMatchesForUnknownRareEntity() {
        var dictionary = new DefaultDomainTermDictionary();
        Set<String> found = dictionary.findKnownTerms("베스나");
        assertFalse(found.contains("바레사"));
        assertFalse(found.contains("베넷"));
        assertTrue(found.stream().allMatch(term -> "베스나".contains(term)), "unexpected fuzzy term in " + found);
    }
}
