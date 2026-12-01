package com.example.lms.search.provider;

import static org.assertj.core.api.Assertions.assertThat;

import java.lang.reflect.Method;
import java.util.List;
import org.junit.jupiter.api.Test;

class HybridWebSearchPrefetchAndCodexStateTest {

    @Test
    void taskScopedCodexSnippetsAreNotDroppedByOriginalQueryLexicalFilter() throws Exception {
        String snippet = "Title: Hebi profile\nHebi is a virtual artist.\nURL: https://example.org/hebi";
        var result = new CodexWebSearchEvents.Result(List.of(snippet), 1, "ok", "", null, 0, null, null, null);
        var attempt = new CodexWebSearchService.Attempt(CodexWebSearchService.Mode.LIVE, result, 1L,
                System.currentTimeMillis(), "missing_evidence", "hash:0123456789ab");

        Method method = HybridWebSearchProvider.class.getDeclaredMethod("matchingCodexSnippets",
                String.class, com.example.lms.service.guard.GuardContext.class, CodexWebSearchService.Attempt.class);
        method.setAccessible(true);
        @SuppressWarnings("unchecked")
        List<String> matched = (List<String>) method.invoke(null, "스텔라이브 헤비가 누구야?", null, attempt);

        assertThat(matched).containsExactly(snippet);
    }

    @Test
    void workflowPreparedBranchIsAcceptedAsSamePrefetchPlan() throws Exception {
        Method method = com.example.lms.service.rag.WebSearchRetriever.class.getDeclaredMethod(
                "isPreparedWorkflowBranch", java.util.Map.class, String.class);
        method.setAccessible(true);
        String branch = "헤비 소속과 활동 근거";
        String hash = com.example.lms.util.HashUtil.sha256(branch.trim());

        assertThat((boolean) method.invoke(null, java.util.Map.of(
                "web.chatWorkflowPreparedQueryHashes", java.util.List.of(hash)), branch)).isTrue();
        assertThat((boolean) method.invoke(null, java.util.Map.of(
                "web.chatWorkflowPreparedQueryHashes", java.util.List.of("0".repeat(64))), branch)).isFalse();
    }
}
