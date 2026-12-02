package com.example.lms.transform;

import org.junit.jupiter.api.Test;

import java.util.Arrays;
import java.util.List;
import java.util.Set;

import static org.junit.jupiter.api.Assertions.assertEquals;

class QueryTransformerVariantSupportTest {
    @Test
    void keepsFirstSpellingAndDistinguishesVariantsBelowTheSimilarityThreshold() {
        String first = "한글 R2 · alpha beta gamma delta epsilon theta";
        String duplicate = "R2 한글 ALPHA beta gamma delta epsilon";
        String distinct = "R2 한글 alpha beta gamma delta epsilon sigma";

        assertEquals(List.of(first, distinct),
                QueryTransformerVariantSupport.deduplicateBySimilarity(List.of(first, duplicate, distinct)));
    }

    @Test
    void keepsSingleCharacterDistinctionsDuringDedupButIgnoresThemDuringSubjectMatching() {
        List<String> variants = List.of("R2 D2 X", "R2 D2 Y", "r2 d2 x");

        assertEquals(variants.subList(0, 2), QueryTransformerVariantSupport.deduplicateBySimilarity(variants));
        assertEquals(Set.of("r2", "d2"), QueryTransformerVariantSupport.tokens("R2 D2 X"));
    }

    @Test
    void preservesTheFirstTokenlessVariantAndKeepsNonemptyQueries() {
        assertEquals(Arrays.asList(null, "AI"),
                QueryTransformerVariantSupport.deduplicateBySimilarity(Arrays.asList(null, "", "...", "AI")));
    }
}
