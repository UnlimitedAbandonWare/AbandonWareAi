package com.example.lms.service.disambiguation;

import com.example.lms.nlp.QueryDomainClassifier;
import com.example.lms.prompt.DisambiguationPromptBuilder;
import com.example.lms.rag.model.QueryDomain;
import com.example.lms.search.NoiseClipper;
import com.example.lms.search.TraceStore;
import com.example.lms.service.correction.DomainTermDictionary;
import com.example.lms.service.llm.LlmClient;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;

import java.util.List;
import java.util.Set;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

class QueryDisambiguationMultilingualTest {

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    private QueryDisambiguationService serviceWithFailingLlm() {
        LlmClient llm = mock(LlmClient.class);
        when(llm.complete(anyString())).thenThrow(new RuntimeException("simulated reactive timeout"));
        DomainTermDictionary dict = mock(DomainTermDictionary.class);
        when(dict.findKnownTerms(anyString())).thenReturn(Set.of());
        return new QueryDisambiguationService(
                llm, new ObjectMapper(), dict, new DisambiguationPromptBuilder(), new NoiseClipper());
    }

    @Test
    void domainClassifierHandlesPunctuationColloquialAndKoenMixedComparisons() {
        QueryDomainClassifier classifier = new QueryDomainClassifier();

        assertEquals(QueryDomain.GAME,
                classifier.classify("원신에서는 스커크가 세냐，\nMavuika가 강하냐"));
        assertEquals(QueryDomain.GAME,
                classifier.classify("Skirk랑 Mavuika 중 누가 더 조음"));
        assertEquals(QueryDomain.GAME,
                classifier.classify("Honkai Star Rail에서 Acheron이랑 Firefly 중 누가 더 쌤?"));
        assertEquals(QueryDomain.GAME,
                classifier.classify("Blue Archive에서 Aris랑 Hina 중 뭐가 더 조음?"));
    }

    @Test
    void domainClassifierDoesNotMatchAsciiGameAbbreviationsInsideOrdinaryWords() {
        QueryDomainClassifier classifier = new QueryDomainClassifier();

        assertEquals(QueryDomain.GENERAL, classifier.classify("lollipop flavor comparison"));
        assertEquals(QueryDomain.GAME, classifier.classify("lol champion comparison"));
    }

    @Test
    void fallbackUsesFirstComparisonOperandAcrossMixedCaseAndColloquialEndings() {
        var svc = serviceWithFailingLlm();

        DisambiguationResult res = svc.clarify("Skirk랑 Mavuika 중 누가 더 쌤?", List.of());

        assertEquals("GAME", res.getDetectedCategory());
        assertEquals("Skirk", res.getTargetObject());
    }

    @Test
    void fallbackUsesFirstComparisonOperandAcrossFullwidthPunctuation() {
        var svc = serviceWithFailingLlm();

        DisambiguationResult res = svc.clarify("Skirk vs Mavuika，누가 더 강하냐？", List.of());

        assertEquals("GAME", res.getDetectedCategory());
        assertEquals("Skirk", res.getTargetObject());
    }

    @Test
    void fallbackPreservesOmittedDomainCarryoverForColloquialFollowUp() {
        var svc = serviceWithFailingLlm();

        DisambiguationResult res = svc.clarify(
                "둘 중 누가 더 조음？",
                List.of("User: 원신에서 Skirk와 Mavuika를 비교해줘", "Assistant: 두 캐릭터를 비교합니다."));

        assertEquals("GAME", res.getDetectedCategory());
        assertTrue(res.getRewrittenQuery().contains("원신"));
        String carriedTopic = res.getAttributes().get("carriedTopic");
        assertTrue(carriedTopic != null && carriedTopic.contains("원신"));
    }
}
