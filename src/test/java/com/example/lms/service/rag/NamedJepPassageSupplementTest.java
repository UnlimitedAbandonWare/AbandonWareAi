package com.example.lms.service.rag;

import com.example.lms.domain.enums.ExecutionMode;
import com.example.lms.guard.GuardProfile;
import com.example.lms.guard.GuardProfileProps;
import com.example.lms.search.TraceStore;
import com.example.lms.search.provider.WebSearchProvider;
import com.example.lms.service.rag.guard.EvidenceGate;
import dev.langchain4j.data.document.Metadata;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.rag.content.Content;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;

import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.anyInt;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;

class NamedJepPassageSupplementTest {
    private static final String URL = "https://openjdk.org/jeps/395";
    private static final String QUESTION = "Java record compact constructor validation and field initialization, OpenJDK JEP 395";
    private static final String VALIDATION =
            "The compact form helps developers focus on validating and normalizing parameters.";
    private static final String ASSIGNMENT =
            "In such a compact canonical constructor the fields are automatically assigned at the end of the constructor.";

    private final WebSearchProvider provider = mock(WebSearchProvider.class);
    private final WebSearchRetriever retriever = new WebSearchRetriever(provider, null, null, null, null, null, null);

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @Test
    void joinsUnbrokenClausesFromTheSameDocumentBeforePromptAssembly() {
        when(provider.search(anyString(), anyInt())).thenReturn(List.of(
                "Title: JEP 395\n" + ASSIGNMENT + "\nURL: " + URL));
        Content result = retriever.supplementNamedJepPassage(QUESTION,
                List.of(document("In such a compact canonical constructor ... (this.x = x;) at the end of the constructor."
                        + "\n" + VALIDATION)), 1_500);

        assertNotNull(result);
        assertEquals("Title: JEP 395\n" + VALIDATION + "\n" + ASSIGNMENT + "\n\n[출처] " + URL,
                result.textSegment().text());
        assertEquals(URL, result.textSegment().metadata().getString("url"));
        assertEquals("JEP 395", result.textSegment().metadata().getString("title"));
        assertEquals("bound", TraceStore.get("webSearch.namedOfficialPassageSupplement"));
    }

    @Test
    void rejectsComplementaryTextFromADifferentLocator() {
        when(provider.search(anyString(), anyInt())).thenReturn(List.of(
                ASSIGNMENT + "\nURL: https://openjdk.org/jeps/359",
                ASSIGNMENT + "\nURL: https://example.org/jeps/395"));
        assertNull(retriever.supplementNamedJepPassage(QUESTION, List.of(document(VALIDATION)), 1_500));
        assertEquals("passage_missing", TraceStore.get("webSearch.namedOfficialPassageSupplement"));
    }

    @Test
    void rejectsGappedTextAndAnExactUrlMentionWithoutADeclaredSource() {
        when(provider.search(anyString(), anyInt())).thenReturn(List.of(
                ASSIGNMENT + " Document mentioned in the body " + URL,
                "- <a href=\"" + URL + " " + ASSIGNMENT,
                "In such a compact canonical constructor ... the fields are automatically assigned …"
                        + " at the end of the constructor.\nURL: " + URL));
        assertNull(retriever.supplementNamedJepPassage(QUESTION, List.of(document(VALIDATION)), 1_500));
        assertEquals("passage_missing", TraceStore.get("webSearch.namedOfficialPassageSupplement"));
    }

    @Test
    void supplementedPassageKeepsTheNamedDocumentEligibleForKoreanQuestions() {
        String question = "Java record의 컴팩트 생성자에서 검증과 필드 초기화가 어떤 순서로 진행돼?"
                + " OpenJDK JEP 395 공식 문서를 검색해서 근거 문장에 인용해줘.";
        var profile = new GuardProfileProps();
        profile.setProfile(GuardProfile.PROFILE_MEMORY.name());
        var gate = new EvidenceGate(0.05, 0.02, 0.6, 0.8, false);
        ReflectionTestUtils.setField(gate, "guardProfileProps", profile);
        when(provider.search(anyString(), anyInt())).thenReturn(List.of(
                "Title: JEP 395\n" + ASSIGNMENT + "\nURL: " + URL));

        Content result = retriever.supplementNamedJepPassage(question, List.of(document(VALIDATION)), 1_500);

        assertNotNull(result);
        assertTrue(gate.hasSufficientCoverage(question, List.of(), List.of(),
                List.of(result.textSegment().text()), true));
    }

    @Test
    void leavesSufficientEvidenceAndStrikeModeWithoutAnotherSearch() {
        assertNull(retriever.supplementNamedJepPassage(QUESTION,
                List.of(document(VALIDATION + "\n" + ASSIGNMENT)), 1_500));
        var budget = SelfAskSearchBudget.beginRequest(ExecutionMode.STRIKE);
        assertTrue(budget.tryQuery(QUESTION));
        assertNull(retriever.supplementNamedJepPassage(QUESTION, List.of(document(VALIDATION)), 1_500));
        verifyNoInteractions(provider);
    }

    private static Content document(String text) {
        return Content.from(TextSegment.from("Title: JEP 395\n" + text + "\nURL: " + URL, Metadata.from(Map.of(
                "url", URL, "source", URL, "provider", "brave", "title", "JEP 395"))));
    }
}
