package com.example.lms.gptsearch.decision;

import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

import com.example.lms.gptsearch.dto.SearchMode;
import com.example.lms.search.TraceStore;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;

class RequestedUrlSearchDecisionTest {
    private final SearchDecisionService decisions = new SearchDecisionService();

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @ParameterizedTest
    @ValueSource(strings = {
            "https://github.com/example/project",
            "https://github.com/example/project/blob/main/README.md 분석",
            "https://raw.githubusercontent.com/example/project/main/README.md",
            "https://docs.example.org/reference/items/ 요약해 주세요"
    })
    void urlAnalysisRequestsEvidenceInAuto(String input) {
        assertTrue(SearchDecisionService.hasExplicitEvidenceSearchIntent(input));
        assertTrue(decisions.decide(input, SearchMode.AUTO, null, 5).shouldSearch());
        assertFalse(decisions.decide(input, SearchMode.OFF, null, 5).shouldSearch());
    }

    @ParameterizedTest
    @ValueSource(strings = {"안녕하세요", "32 + 19 = ?", "이 문장을 그대로 써줘: https://example.org/doc"})
    void directTasksDoNotBecomeUrlAnalysis(String input) {
        assertFalse(SearchDecisionService.hasExplicitEvidenceSearchIntent(input));
    }
}
