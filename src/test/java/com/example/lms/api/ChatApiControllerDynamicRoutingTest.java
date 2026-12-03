package com.example.lms.api;

import com.example.lms.dto.ChatRequestDto;
import com.example.lms.gptsearch.dto.SearchMode;
import com.example.lms.llm.ChatGptOAuthRegistration;
import com.example.lms.search.TraceStore;
import com.example.lms.service.NoEvidenceChatFallback;
import java.time.Clock;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.mock.web.MockHttpServletRequest;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

class ChatApiControllerDynamicRoutingTest {
    private final ChatApiController controller = mock(ChatApiController.class, CALLS_REAL_METHODS);

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @Test
    void normalizesCodexWebSearchHeader() {
        var request = new MockHttpServletRequest();
        assertEquals("auto", ChatApiController.resolveCodexWebSearchControl(request));
        Map.of("auto", "auto", "live", "live", "off", "off", "only", "only",
                "unknown", "auto", " ", "auto", "1", "live", " TRUE ", "live",
                "0", "off", "false", "off").forEach((header, expected) -> {
                    request.removeHeader("X-Awx-Codex-Web-Search");
                    request.addHeader("X-Awx-Codex-Web-Search", header);
                    assertEquals(expected, ChatApiController.resolveCodexWebSearchControl(request));
                });
    }

    @Test
    void admitsOneDistinctCurrentResearchQueryWhenPrefetchHasNoLocator() {
        var budget = com.example.lms.service.rag.SelfAskSearchBudget.beginRequest(
                com.example.lms.domain.enums.ExecutionMode.AUTO);
        String question = "What are the latest workspace features?";
        String retry = "workspace features official release notes";
        assertTrue(budget.tryQuery(question));
        assertFalse(budget.tryQuery(retry));
        assertTrue(ChatApiController.admitPublicPrefetchResearch(question, question, retry));
        assertTrue(com.example.lms.service.rag.SelfAskSearchBudget.tryReserveHttp(TraceStore.context(), retry));
        assertEquals(2, TraceStore.get("executionMode.queryCount"));
        assertFalse(ChatApiController.admitPublicPrefetchResearch(question, question, retry));
    }

    @Test
    void admitsThePreparedPublicQueryWhenLocatedPrefetchBelongsToTheUnrefinedQuery() {
        var budget = com.example.lms.service.rag.SelfAskSearchBudget.beginRequest(
                com.example.lms.domain.enums.ExecutionMode.AUTO);
        String question = "What are the latest features in the Orion editor?";
        String prepared = "Orion editor recent production features and official release notes";
        assertTrue(budget.tryQuery(question));
        assertFalse(ChatApiController.prefetchQueryIdentityMatches(question, prepared));
        assertFalse(com.example.lms.service.rag.SelfAskSearchBudget.tryQueryAlias(prepared, prepared));
        assertTrue(ChatApiController.admitPublicPrefetchResearch(question, question, prepared));
        assertTrue(com.example.lms.service.rag.SelfAskSearchBudget.tryQueryAlias(prepared, prepared));
        assertEquals(2, TraceStore.get("executionMode.queryCount"));
    }

    @Test
    void preservesRestrictedOrMatchingResearch() {
        String question = "What are the latest workspace features?";
        String retry = "workspace features official release notes";
        var budget = com.example.lms.service.rag.SelfAskSearchBudget.beginRequest(
                com.example.lms.domain.enums.ExecutionMode.AUTO);
        assertTrue(budget.tryQuery(question));
        assertFalse(ChatApiController.admitPublicPrefetchResearch(question, question, question));
        assertFalse(ChatApiController.admitPublicPrefetchResearch(question + " site:example.org", question, retry));
        assertEquals(1, TraceStore.get("executionMode.queryCount"));
        com.example.lms.service.rag.SelfAskSearchBudget.beginRequest(com.example.lms.domain.enums.ExecutionMode.STRIKE);
        assertFalse(ChatApiController.admitPublicPrefetchResearch(question, question, retry));
    }

    @Test
    void capsMaterialResearchFromTheOriginalStreamClock() {
        assertEquals(120_000L, ChatApiController.publicResearchBudgetMillis(94_999L, false));
        assertEquals(0L, ChatApiController.publicResearchBudgetMillis(95_000L, false));
        assertEquals(180_000L, ChatApiController.publicResearchBudgetMillis(95_000L, true));
        assertEquals(0L, ChatApiController.publicResearchBudgetMillis(155_000L, true));
    }

    @Test
    void oauthSearchAdmissionAllowsAnActorWithoutExplicitOwnerRegistration() {
        String ownerHash = "a".repeat(64);
        var registration = spy(new ChatGptOAuthRegistration(true, null, null, 0, Clock.systemUTC(), timeout -> false));
        doReturn(List.of("fixture-model")).when(registration).models(ownerHash);

        assertFalse(registration.isRegisteredOwner(ownerHash));
        assertTrue(registration.isChatOAuthSearchAdmitted(ownerHash));
    }

    @Test
    void factoryVerificationAllowsDirectAnswerButExplicitVerificationRequiresEvidence() {
        Map<String, Object> empty = Map.of();
        Map<String, Object> enabled = Map.of("useVerification", true);
        var factoryOnly = withVerificationSettings(empty, empty, empty);
        assertEquals(Boolean.TRUE, factoryOnly.getChatSettingsSnapshot().factory().get("useVerification"));
        assertTrue(NoEvidenceChatFallback.permitsDynamicDirectAnswer(factoryOnly));

        assertFalse(NoEvidenceChatFallback.permitsDynamicDirectAnswer(withVerificationSettings(enabled, empty, empty)));
        assertFalse(NoEvidenceChatFallback.permitsDynamicDirectAnswer(withVerificationSettings(empty, enabled, empty)));
        assertFalse(NoEvidenceChatFallback.permitsDynamicDirectAnswer(withVerificationSettings(empty, empty, enabled)));
        assertFalse(NoEvidenceChatFallback.permitsDynamicDirectAnswer(ChatRequestDto.builder()
                .message("Explain recursion in programming.").useVerification(true).build()));
    }

    private static ChatRequestDto withVerificationSettings(Map<String, Object> request,
            Map<String, Object> user, Map<String, Object> admin) {
        var dto = ChatRequestDto.builder().message("Explain recursion in programming.").useVerification(true).build();
        dto.bindChatSettingsSnapshot(new ChatRequestDto.ChatSettingsSnapshot(user, admin, request,
                Map.of("useVerification", true)));
        return dto;
    }

    @Test
    void directAndLiteSearchSettingsReachThePublicPrefetchDecision() {
        var direct = ChatApiController.applyAutomaticSearch(ChatRequestDto.builder().message("재귀 함수가 뭐야?").build());
        assertFalse(direct.isUseWebSearch());
        assertEquals(Boolean.FALSE, direct.getAlwaysSearchNaverBrave());
        assertFalse(controller.decidePublicWebSearch(direct, SearchMode.AUTO, true, 5));
        assertEquals("DIRECT_ANSWER", TraceStore.get("rag.dynamic.route"));
        assertNotNull(TraceStore.get("rag.dynamic.routeReason"));

        var lite = ChatApiController.applyAutomaticSearch(ChatRequestDto.builder()
                .message("What is the population of Tallinn?").build());
        assertTrue(lite.isUseWebSearch());
        assertEquals(Boolean.FALSE, lite.getAlwaysSearchNaverBrave());
        assertTrue(controller.decidePublicWebSearch(lite, SearchMode.AUTO, true, 5));
        assertEquals("LIGHT", TraceStore.get("chat.search.autoDecision.depth"));
    }

    @Test
    void forcedSearchCannotBypassExplicitWebBlock() {
        var request = ChatRequestDto.builder().message("재귀 함수가 뭐야?").searchMode(SearchMode.FORCE_DEEP).build();
        assertEquals(SearchMode.FORCE_DEEP, ChatApiController.applyAutomaticSearch(request).getSearchMode());
        assertTrue(controller.decidePublicWebSearch(request, SearchMode.FORCE_DEEP, true, 5));
        assertFalse(controller.decidePublicWebSearch(request, SearchMode.FORCE_DEEP, false, 5));
        assertFalse(controller.decidePublicWebSearch(request, SearchMode.OFF, true, 5));
    }

    @Test
    void publicAutoConceptQueryWithUiUseWebSearchTrueStillRoutesToDirectAnswer() {
        var routed = ChatApiController.applyAutomaticSearch(ChatRequestDto.builder()
                .message("이진 탐색 트리와 해시 테이블의 시간 복잡도 차이를 간단히 설명해줘")
                .searchMode(SearchMode.AUTO)
                .useWebSearch(true)
                .useRag(true)
                .retrievalRequestIntent(new ChatRequestDto.RetrievalRequestIntent(true, true))
                .build());
        assertFalse(routed.isUseWebSearch());
        assertEquals(Boolean.FALSE, routed.getAlwaysSearchNaverBrave());
    }
}
