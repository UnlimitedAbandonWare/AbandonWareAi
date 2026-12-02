package com.example.lms.service.rag;

import com.example.lms.service.guard.EvidenceAwareGuard.EvidenceDoc;
import com.example.lms.service.llm.RerankerSelector;
import com.example.lms.service.rag.rerank.CrossEncoderReranker;
import dev.langchain4j.rag.content.Content;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.test.util.ReflectionTestUtils;

import java.util.List;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;

class RagEvidenceFallbackTest {
    private static final String SHARED_FACT = "The cache retention configuration was updated with a phased migration.";

    @Test
    void duplicateSnippetKeepsPreferredOfficialCitation() {
        var community = new EvidenceDoc("community-source", "Community thread", SHARED_FACT, "https://reddit.com/example");
        var official = new EvidenceDoc("official-source", "GitHub changelog", SHARED_FACT, "https://github.blog/changelog/example");

        String answer = new EvidenceAnswerComposer().compose("GitHub 공식 changelog 변경 확인",
                List.of(community, official), false);

        assertTrue(answer.contains("(출처: official-source)"));
        assertFalse(answer.contains("(출처: community-source)"));
    }

    @Test
    void similarSnippetsWithDistinctFactsKeepBothCitations() {
        var community = new EvidenceDoc("community-source", "Community thread",
                SHARED_FACT + "\nExisting clients can keep their previous config.", "https://reddit.com/example");
        var official = new EvidenceDoc("official-source", "GitHub changelog",
                SHARED_FACT + "\nNew clients use the thirty-day configuration.", "https://github.blog/changelog/example");

        String answer = new EvidenceAnswerComposer().compose("GitHub 공식 changelog 변경 확인",
                List.of(community, official), false);

        assertTrue(answer.contains("(출처: official-source)"));
        assertTrue(answer.contains("(출처: community-source)"));
        assertTrue(answer.contains("thirty-day configuration"));
    }

    @Test
    void hybridFailureUsesStableOrderWithoutSelectingModernBackendAgain() {
        @SuppressWarnings("unchecked")
        ObjectProvider<RerankerSelector> selector = mock(ObjectProvider.class);
        @SuppressWarnings("unchecked")
        ObjectProvider<CrossEncoderReranker> modern = mock(ObjectProvider.class);
        var legacy = new LegacyLexicalReranker();
        ReflectionTestUtils.setField(legacy, "rerankerSelector", selector);
        var backend = mock(CrossEncoderReranker.class);
        var candidates = List.of(mock(Content.class), mock(Content.class));
        when(modern.getIfAvailable()).thenReturn(backend);
        when(backend.rerank("query", candidates, 1)).thenThrow(new IllegalStateException("synthetic failure"));

        assertEquals(candidates.subList(0, 1), new HybridReranker(legacy, null, modern).rerank("query", candidates, 1));

        verify(backend).rerank("query", candidates, 1);
        verifyNoInteractions(selector);
    }
}
