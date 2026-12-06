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
    void supplierKeepsUserConstraintsWhenARewriteDropsThemWithoutNamedDomains() {
        String original = "Compare OpenAI and Anthropic web search costs per 1,000 calls from official documentation.";
        String shortened = "Compare OpenAI and Anthropic web search costs from official documentation.";
        assertEquals(original, ChatApiController.effectiveSupplierRequestedQuery(original, shortened, null, original));

        String valid = "Compare OpenAI and Anthropic web search prices per 1,000 calls from official documentation.";
        assertEquals(valid, ChatApiController.effectiveSupplierRequestedQuery(original, valid, null, original));
    }

    @Test
    void officialPriceComparisonSelectsBothPublisherDomainsWithoutReplacingExplicitSiteScope() {
        for (String question : List.of(
                "OpenAI Responses API와 Anthropic Claude API의 웹 검색 공식 가격을 비교해 줘.",
                "Compare OpenAI and Claude API web search fees using their official pricing.")) {
            String prepared = ChatApiController.domainEvidenceSearchQuery(question);
            assertTrue(prepared.contains("site:developers.openai.com"));
            assertTrue(prepared.contains("site:platform.claude.com"));
            assertTrue(prepared.endsWith(question));
        }

        String unscoped = "Compare OpenAI and Claude API web search fees.";
        assertEquals(unscoped, ChatApiController.domainEvidenceSearchQuery(unscoped));
        String selected = "site:example.org Compare OpenAI and Claude API official pricing.";
        assertEquals(selected, ChatApiController.domainEvidenceSearchQuery(selected));
    }

    @Test
    void officialPriceComparisonRecoversOnlyTheMissingOriginalPublisher() {
        String question = "OpenAI Responses API의 현재 Standard 웹 검색과 Anthropic Claude API 웹 검색은 각각 1,000회당 얼마야? 공식 가격을 인용해 줘.";
        String openAi = "OpenAI pricing\nURL: https://developers.openai.com/api/docs/pricing";
        String claude = "Claude pricing\nURL: https://platform.claude.com/docs/web-search";
        String foreign = "References https://platform.claude.com/docs/web-search\nURL: https://example.org/pricing";
        List<String> queries = new java.util.ArrayList<>();

        var merged = ChatApiController.completeNamedOfficialCoverageSnippets(question, List.of(openAi), query -> {
            queries.add(query);
            return List.of(foreign, claude);
        });
        assertEquals(List.of(openAi, claude), merged);
        assertEquals(1, queries.size());
        assertTrue(queries.get(0).startsWith("site:platform.claude.com "));
        assertTrue(queries.get(0).contains("1,000회당"));
        assertEquals(3, ChatApiController.maxWebSearchCallsPerPhase(question));

        for (List<String> completeOrEmpty : List.of(merged, List.<String>of())) {
            assertEquals(completeOrEmpty, ChatApiController.completeNamedOfficialCoverageSnippets(
                    question, completeOrEmpty, ignored -> { throw new AssertionError("unexpected rescue"); }));
        }
        assertEquals(List.of(openAi), ChatApiController.completeNamedOfficialCoverageSnippets(
                "site:example.org " + question, List.of(openAi),
                ignored -> { throw new AssertionError("explicit scope expanded"); }));
    }

    @Test
    void routesMissingPricingPublisherThroughTheSameBoundedPublicSearchAsPrefetch() {
        String question = "OpenAI Responses API와 Anthropic Claude API의 웹 검색 공식 가격을 비교해 줘.";
        String openAi = "OpenAI pricing\nURL: https://developers.openai.com/api/docs/pricing";
        String claude = "Claude pricing\nURL: https://platform.claude.com/docs/web-search";
        doReturn(new com.example.lms.service.NaverSearchService.SearchResult(List.of(claude), null))
                .when(controller).searchPrefetch(startsWith("site:platform.claude.com "), eq(5), eq(true), eq(false));

        assertEquals(List.of(openAi, claude), controller.completeNamedOfficialCoverageSnippets(
                question, List.of(openAi), 5, true, true));
        verify(controller).searchPrefetch(startsWith("site:platform.claude.com "), eq(5), eq(true), eq(false));
        assertEquals(1, TraceStore.get("chat.search.providerQuery.namedOfficialCoverageRescueAttemptCount"));
        assertEquals(1, TraceStore.get("chat.search.providerQuery.namedOfficialCoverageRescueAddedCount"));
    }

    @Test
    void preservesExcludedPublisherAndStopsPricingRescueAfterTerminalProviderResponse() {
        String excluded = "OpenAI Responses API는 비교하지 말고 Anthropic Claude API의 웹 검색 공식 가격만 1,000회당 알려줘.";
        String claude = "Claude pricing\nURL: https://platform.claude.com/docs/web-search";
        assertEquals(excluded, ChatApiController.domainEvidenceSearchQuery(excluded));
        assertEquals(List.of(claude), ChatApiController.completeNamedOfficialCoverageSnippets(
                excluded, List.of(claude), ignored -> { throw new AssertionError("excluded publisher queried"); }));

        String pair = "OpenAI Responses API와 Anthropic Claude API의 웹 검색 공식 가격을 비교해 줘.";
        for (int status : List.of(401, 403, 429)) {
            TraceStore.put("web.brave.attempt.runs", List.of(java.util.Map.of("httpStatus", status)));
            assertEquals(List.of(claude), ChatApiController.completeNamedOfficialCoverageSnippets(
                    pair, List.of(claude), ignored -> { throw new AssertionError("protected provider status replayed"); }));
        }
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
        assertTrue(NoEvidenceChatFallback.permitsDynamicDirectAnswer(withVerificationSettings(empty, enabled, empty)));
        assertFalse(NoEvidenceChatFallback.permitsDynamicDirectAnswer(withVerificationSettings(empty, empty, enabled)));
        var disabled = Map.<String, Object>of("useVerification", false);
        assertTrue(NoEvidenceChatFallback.permitsDynamicDirectAnswer(withVerificationSettings(disabled, enabled, enabled)));
        assertFalse(NoEvidenceChatFallback.permitsDynamicDirectAnswer(withVerificationSettings(enabled, disabled, disabled)));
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
        var greeting = ChatApiController.applyAutomaticSearch(ChatRequestDto.builder().message("안녕하세요").build());
        assertFalse(greeting.isUseWebSearch());
        assertEquals(Boolean.FALSE, greeting.getAlwaysSearchNaverBrave());
        assertFalse(controller.decidePublicWebSearch(greeting, SearchMode.AUTO, true, 5));

        var optOut = ChatApiController.applyAutomaticSearch(ChatRequestDto.builder().message("웹 검색하지 마. 재귀 함수가 뭐야?").build());
        assertFalse(optOut.isUseWebSearch());
        assertEquals(Boolean.FALSE, optOut.getAlwaysSearchNaverBrave());
        assertFalse(controller.decidePublicWebSearch(optOut, SearchMode.AUTO, true, 5));

        var lightConcept = ChatApiController.applyAutomaticSearch(ChatRequestDto.builder().message("재귀 함수가 뭐야?").build());
        assertTrue(lightConcept.isUseWebSearch());
        assertEquals(Boolean.FALSE, lightConcept.getAlwaysSearchNaverBrave());
        assertTrue(controller.decidePublicWebSearch(lightConcept, SearchMode.AUTO, true, 5));
        assertEquals("LITE_RAG", TraceStore.get("rag.dynamic.route"));
        assertEquals("default_public_auto_light_search", TraceStore.get("rag.dynamic.routeReason"));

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
    void publicAutoConceptQueryWithExplicitGeneralOnlyStaysDirectWhileDefaultConceptUsesLightSearch() {
        var explicitOnly = ChatApiController.applyAutomaticSearch(ChatRequestDto.builder()
                .message("다형성의 정의를 일반적인 개념으로 두 문장만 설명해줘. 최신 정보나 외부 검색이 꼭 필요한 주제는 아니야.")
                .searchMode(SearchMode.AUTO)
                .useWebSearch(true)
                .useRag(true)
                .retrievalRequestIntent(new ChatRequestDto.RetrievalRequestIntent(true, true))
                .build());
        assertFalse(explicitOnly.isUseWebSearch());
        assertEquals(Boolean.FALSE, explicitOnly.getAlwaysSearchNaverBrave());

        var lightRouted = ChatApiController.applyAutomaticSearch(ChatRequestDto.builder()
                .message("이진 탐색 트리와 해시 테이블의 시간 복잡도 차이를 간단히 설명해줘")
                .searchMode(SearchMode.AUTO)
                .useWebSearch(true)
                .useRag(true)
                .retrievalRequestIntent(new ChatRequestDto.RetrievalRequestIntent(true, true))
                .build());
        assertTrue(lightRouted.isUseWebSearch());
        assertEquals(Boolean.FALSE, lightRouted.getAlwaysSearchNaverBrave());
    }

    @Test
    void explicitUseVerificationDoesNotForceWebSearchForGreetingsOrArithmeticInAutoMode() {
        for (String prompt : List.of("안녕하세요", "17 * 24는?", "17 곱하기 24는?")) {
            var verifiedDirect = ChatApiController.applyAutomaticSearch(ChatRequestDto.builder()
                    .message(prompt)
                    .searchMode(SearchMode.AUTO)
                    .useVerification(true)
                    .build());
            assertFalse(verifiedDirect.isUseWebSearch(), "Expected direct answer without web prefetch for: " + prompt);
            assertFalse(controller.decidePublicWebSearch(verifiedDirect, SearchMode.AUTO, true, 5),
                    "Expected decidePublicWebSearch=false for: " + prompt);
        }

        var verifiedFactQuestion = ChatApiController.applyAutomaticSearch(ChatRequestDto.builder()
                .message("OpenAI 최신 공식 가격을 확인해 줘")
                .searchMode(SearchMode.AUTO)
                .useVerification(true)
                .build());
        assertTrue(verifiedFactQuestion.isUseWebSearch());
        assertTrue(controller.decidePublicWebSearch(verifiedFactQuestion, SearchMode.AUTO, true, 5));
    }
}
