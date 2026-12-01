package com.example.lms.service.subject;

import com.example.lms.prompt.DisambiguationPromptBuilder;
import com.example.lms.search.NoiseClipper;
import com.example.lms.search.TraceStore;
import com.example.lms.service.correction.DomainTermDictionary;
import com.example.lms.service.disambiguation.DisambiguationResult;
import com.example.lms.service.disambiguation.QueryDisambiguationService;
import com.example.lms.service.knowledge.KnowledgeBaseService;
import com.example.lms.service.llm.LlmClient;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;

import java.util.List;
import java.util.Set;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;

class SubjectResolverFocusKeywordHygieneTest {

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @Test
    void definitionalShortSkipRecordsReasonAndExcludesBooleanFlagsFromFocusKeywords() {
        LlmClient llm = mock(LlmClient.class);
        DomainTermDictionary dict = mock(DomainTermDictionary.class);
        when(dict.findKnownTerms(anyString())).thenReturn(Set.of());
        var disambig = new QueryDisambiguationService(
                llm, new ObjectMapper(), dict, new DisambiguationPromptBuilder(), new NoiseClipper());

        DisambiguationResult dr = disambig.clarify("Hebi가 뭐냐?", List.of());
        verifyNoInteractions(llm);
        assertEquals("Hebi", dr.getTargetObject());
        assertEquals("low", dr.getConfidence());
        assertEquals("definitional_short", dr.getAttributes().get("skipReason"));
        assertEquals("true", dr.getAttributes().get("unresolvedIdentity"));

        SubjectResolver resolver = new SubjectResolver(mock(KnowledgeBaseService.class));
        SubjectAnalysis analysis = resolver.analyze("Hebi가 뭐냐?", List.of(), dr);
        assertEquals("Hebi", analysis.getTargetObject());
        assertEquals(List.of("Hebi"), analysis.getFocusKeywords());
        assertFalse(analysis.getFocusKeywords().contains("true"));
        assertFalse(analysis.getFocusKeywords().contains("definitional_short"));
    }
}
