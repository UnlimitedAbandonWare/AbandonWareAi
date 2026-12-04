package com.example.lms.search;

import com.example.lms.search.extract.HybridKeywordExtractor;
import com.example.lms.service.knowledge.KnowledgeBaseService;
import com.example.lms.service.subject.SubjectResolver;
import com.example.lms.transform.QueryTransformer;
import dev.langchain4j.data.message.AiMessage;
import dev.langchain4j.model.chat.ChatModel;
import dev.langchain4j.model.chat.response.ChatResponse;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;

import java.util.HashSet;
import java.util.List;
import java.util.Locale;
import java.util.Optional;
import java.util.Set;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyDouble;
import static org.mockito.ArgumentMatchers.anyInt;
import static org.mockito.ArgumentMatchers.anyList;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.nullable;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

class SmartQueryPlannerKoreanRobustnessTest {

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @Test
    void plannerPreservesBothColloquialComparisonEntitiesAndCondition() {
        String prompt = "고부하 상황에서는, 스커크랑 베스나 중 누가 더 쌤?";
        SmartQueryPlanner planner = plannerReturning(List.of(
                "스커크 강함",
                "스커크 강함",
                "베스나",
                "고부하 상황에서는 스커크 베스나 비교"));

        List<String> planned = planner.plan(prompt, null, 4);

        assertFalse(planned.isEmpty());
        assertEveryQueryContains(planned, "고부하 상황에서는", "스커크", "베스나");
        assertNoCanonicalDuplicates(planned);
    }

    @Test
    void plannerPreservesVersionedComparisonEntitiesAndEnglishCondition() {
        String prompt = "Python 3.12 versus Java 21 under high concurrency";
        SmartQueryPlanner planner = plannerReturning(List.of(
                "Python concurrency",
                "Java speed",
                "Python 3.12 Java 21 under high concurrency comparison"));

        List<String> planned = planner.plan(prompt, null, 4);

        assertFalse(planned.isEmpty());
        assertEveryQueryContains(planned, "Python 3.12", "Java 21", "under high concurrency");
        assertNoCanonicalDuplicates(planned);
    }

    @Test
    void cappedComparisonKeepsFocusedVariantsAndUsesSpareCapacityForBroadRecall() {
        String prompt = "A와 B 속도 비용 비교해 줘";
        List<String> variants = List.of("A B 종합 후기", "A B 실측 speed", "A B 연간 cost");

        List<String> capped = SmartQueryPlanner.preserveCriticalQueryTerms(prompt, variants, 3);
        List<String> uncapped = SmartQueryPlanner.preserveCriticalQueryTerms(prompt, variants, 4);

        assertEquals(3, capped.size());
        assertEveryQueryContains(List.of(capped.get(0)), "A", "B", "속도", "비용");
        assertEquals(variants.subList(1, 3), capped.subList(1, 3));
        assertEquals(variants, uncapped.subList(1, 4));
        assertNoCanonicalDuplicates(capped);
    }

    @Test
    void plannerPreservesKoEnAliasesAndProtectedUrlAndFilename() {
        String url = "https://example.com/specs/v1.2.3";
        String file = "config/query-planner.yaml";
        String prompt = "오로라 (Aurora) vs 솔라 (Solara) 비교 " + url + " 파일 " + file + " 기준";
        SmartQueryPlanner planner = plannerReturning(List.of(
                "오로라 비교",
                "Aurora 솔라",
                "오로라 Aurora 솔라 Solara 비교"));

        List<String> planned = planner.plan(prompt, null, 4);

        assertFalse(planned.isEmpty());
        assertEveryQueryContains(planned, "오로라", "Aurora", "솔라", "Solara", url, file);
        assertNoCanonicalDuplicates(planned);
    }

    @Test
    void expanderPreservesSpecialTokensAndCanonicalDeduplicates() {
        String original = "Python 3.12 versus Java 21 under high concurrency";
        KeyTermMiner miner = mock(KeyTermMiner.class);
        ChatModel model = mock(ChatModel.class);
        LlmKeywordSanitizer sanitizer = mock(LlmKeywordSanitizer.class);
        when(miner.topKeyTerms(any(), anyInt())).thenReturn(List.of());
        when(sanitizer.filter(anyString(), any(), anyList()))
                .thenAnswer(invocation -> invocation.getArgument(2));
        when(model.chat(anyList())).thenReturn(ChatResponse.builder()
                .aiMessage(AiMessage.from("python 3.12 versus java 21 under high concurrency\nPython concurrency"))
                .build());
        QueryExpander expander = new QueryExpander(miner, model, sanitizer);

        List<String> expanded = expander.expand(original, List.of());

        assertFalse(expanded.isEmpty());
        assertEveryQueryContains(expanded, "Python 3.12", "Java 21", "under high concurrency");
        assertNoCanonicalDuplicates(expanded);
    }

    private static SmartQueryPlanner plannerReturning(List<String> extractorResults) {
        HybridKeywordExtractor extractor = mock(HybridKeywordExtractor.class);
        QueryTransformer transformer = mock(QueryTransformer.class);
        SubjectResolver subjectResolver = mock(SubjectResolver.class);
        KnowledgeBaseService knowledgeBase = mock(KnowledgeBaseService.class);
        when(knowledgeBase.inferDomain(anyString())).thenReturn("GENERAL");
        when(subjectResolver.resolve(anyString(), anyString())).thenReturn(Optional.empty());
        when(extractor.extract(anyString(), nullable(String.class), nullable(String.class), anyString(), anyInt(), anyDouble()))
                .thenReturn(extractorResults);
        return new SmartQueryPlanner(extractor, transformer, subjectResolver, knowledgeBase, new NoiseClipper());
    }

    private static void assertEveryQueryContains(List<String> queries, String... requiredTerms) {
        for (String query : queries) {
            for (String term : requiredTerms) {
                assertTrue(normalizedContains(query, term),
                        () -> "query <" + query + "> missing <" + term + "> in " + queries);
            }
        }
    }

    private static boolean normalizedContains(String query, String term) {
        return normalizeWhitespaceAndCase(query).contains(normalizeWhitespaceAndCase(term));
    }

    private static String normalizeWhitespaceAndCase(String value) {
        return value == null ? "" : value.toLowerCase(Locale.ROOT).replaceAll("\\s+", " ").trim();
    }

    private static void assertNoCanonicalDuplicates(List<String> queries) {
        Set<String> seen = new HashSet<>();
        for (String query : queries) {
            assertTrue(seen.add(canonical(query)),
                    () -> "duplicate query <" + query + "> in " + queries);
        }
    }

    private static String canonical(String query) {
        return normalizeWhitespaceAndCase(query)
                .replaceAll("[\"'“”‘’`]", "")
                .replaceAll("\\s*([,;:])\\s*", "$1")
                .replaceAll("[.!?]+$", "");
    }
}
