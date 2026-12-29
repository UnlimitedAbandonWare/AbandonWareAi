package com.example.lms.api;

import com.example.lms.service.chat.ChatStreamEmitter;
import com.example.lms.assist.JevDecisionAdvisor;
import com.example.lms.domain.ChatSession;
import com.example.lms.domain.enums.ExecutionMode;
import com.example.lms.dto.ChatRequestDto;
import com.example.lms.dto.ChatResponseDto;
import com.example.lms.gptsearch.decision.SearchDecisionService;
import com.example.lms.gptsearch.dto.SearchMode;
import com.example.lms.llm.ChatGptOAuthRegistration;
import com.example.lms.search.TraceStore;
import com.example.lms.search.provider.WebSearchProvider;
import com.example.lms.service.ChatHistoryService;
import com.example.lms.service.ChatResult;
import com.example.lms.service.ChatService;
import com.example.lms.service.ChatWorkflow;
import com.example.lms.service.NaverSearchService;
import com.example.lms.service.NoEvidenceChatFallback;
import com.example.lms.service.SettingsService;
import com.example.lms.service.chat.ChatRunRegistry;
import com.example.lms.service.disambiguation.QueryDisambiguationService;
import com.example.lms.service.guard.GuardContextHolder;
import com.example.lms.web.ClientOwnerKeyResolver;
import com.fasterxml.jackson.databind.ObjectMapper;
import dev.langchain4j.model.chat.ChatModel;
import java.time.Clock;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.function.Function;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.http.HttpStatus;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.test.util.ReflectionTestUtils;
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
    void explicitSelfAskAdmitsUncoveredDistinctResearchWithinTheSharedBudget() {
        var budget = com.example.lms.service.rag.SelfAskSearchBudget.beginRequest(ExecutionMode.SELF_ASK);
        String question = "what are the latest workspace features?";
        String prepared = "workspace features official release notes";
        assertTrue(budget.tryQuery(question));
        assertFalse(ChatApiController.admitPublicPrefetchResearch(question, question, question));
        TraceStore.put("web.brave.attempt.runs", List.of(Map.of("httpStatus", 429)));
        assertFalse(ChatApiController.admitPublicPrefetchResearch(question, question, prepared));
        TraceStore.put("web.brave.attempt.runs", List.of());

        assertTrue(ChatApiController.admitPublicPrefetchResearch(question, question, prepared));
        assertFalse(ChatApiController.admitPublicPrefetchResearch(question, question, prepared));
        assertEquals(2, TraceStore.get("executionMode.queryCount"));
        assertEquals("AUTO", TraceStore.get("executionMode.effective"));
        assertEquals(0, TraceStore.get("executionMode.httpAttempts"));

        budget.observeNativeLookup(prepared, com.example.lms.trace.SafeRedactor.hashValue(question));
        assertEquals("AUTO", TraceStore.get("executionMode.effective"));
        budget.observeNativeLookup(prepared, com.example.lms.trace.SafeRedactor.hashValue(prepared));
        assertEquals("SELF_ASK", TraceStore.get("executionMode.effective"));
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
    void automaticConceptResearchRequiresAnEvidenceGapAndOneDistinctPreparedQuery() {
        var budget = com.example.lms.service.rag.SelfAskSearchBudget.beginRequest(ExecutionMode.AUTO);
        String question = "하이젠베르크의 불확정성 원리가 뭐야?";
        String alternate = "하이젠베르크 불확정성 원리 위치 운동량";
        assertTrue(budget.tryQuery(question));
        assertFalse(ChatApiController.admitPublicPrefetchResearch(question, question, question));
        assertFalse(ChatApiController.admitPublicPrefetchResearch("안녕!", "안녕!", alternate));
        assertFalse(ChatApiController.admitPublicPrefetchResearch("검색하지 말고 원리를 설명해줘", question, alternate));
        TraceStore.put("web.brave.attempt.runs", List.of(java.util.Map.of("httpStatus", 429)));
        assertFalse(ChatApiController.admitPublicPrefetchResearch(question, question, alternate));
        TraceStore.put("web.brave.attempt.runs", List.of());
        assertTrue(ChatApiController.admitPublicPrefetchResearch(question, question, alternate));
        assertEquals(2, TraceStore.get("executionMode.queryCount"));
        assertFalse(ChatApiController.admitPublicPrefetchResearch(question, question, alternate));
    }

    @Test
    void stableConceptRefinementRequiresTheRegisteredBaseAndHonorsProviderStops() {
        String question = "하이젠베르크의 불확정성 원리가 뭐야?";
        String alternate = "하이젠베르크 불확정성 원리 위치 운동량";
        var budget = com.example.lms.service.rag.SelfAskSearchBudget.beginRequest(ExecutionMode.AUTO);
        assertFalse(ChatApiController.admitPublicPrefetchResearch(question, question, alternate));
        assertTrue(budget.tryQuery(question));
        assertFalse(ChatApiController.admitPublicPrefetchResearch(question, "other", alternate));
        assertFalse(ChatApiController.admitPublicPrefetchResearch(question, question, question));
        assertTrue(ChatApiController.admitPublicPrefetchResearch(question, question, alternate));
        assertFalse(ChatApiController.admitPublicPrefetchResearch(question, question, "또 다른 질의"));
        assertEquals(2, TraceStore.get("executionMode.queryCount"));

        TraceStore.clear();
        budget = com.example.lms.service.rag.SelfAskSearchBudget.beginRequest(ExecutionMode.AUTO);
        assertTrue(budget.tryQuery(question));
        TraceStore.put("web.brave.attempt.runs", List.of(Map.of("httpStatus", 429)));
        assertFalse(ChatApiController.admitPublicPrefetchResearch(question, question, alternate));
        assertEquals(1, TraceStore.get("executionMode.queryCount"));
    }

    @Test
    void recognizesAnExplicitUrlFirstDocumentCheckOnlyForASingleAffirmativeSource() {
        String url = "https://docs.oracle.com/en/java/javase/17/docs/api/java.base/java/util/List.html";
        String request = url + " 이 공식 문서에서 List.of가 null을 허용하는지 확인하고 출처를 붙여 주세요.";
        assertEquals(java.net.URI.create(url),
                com.example.lms.service.rag.extract.RequestedSourceUrl.fromQuery(request));
        for (String other : List.of(request + " " + url, url + " 이 공식 문서에서 확인하지 말고 설명해 줘.",
                url + " 이 공식 문서에서 확인해 주지 마세요. 일반 원리만 설명해 주세요.",
                url + " 이 문서에서 읽어 보지 말고 답해 줘.",
                url + " 이 공식 문서에서 확인해 줘. 아니, 검색하지 말아 줘.",
                url + " 이 공식 문서에서 확인해 줘. 단, 접속하지 마.", url + " 그냥 링크 예시야.")) {
            assertNull(com.example.lms.service.rag.extract.RequestedSourceUrl.fromQuery(other));
        }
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
    void unattemptedExaAuthSkipDoesNotBlockMissingPricingPublisher() {
        String pair = "OpenAI Responses API와 Anthropic Claude API의 웹 검색 공식 가격을 비교해 줘.";
        String openAi = "OpenAI pricing\nURL: https://developers.openai.com/api/docs/pricing";
        String claude = "Claude pricing\nURL: https://platform.claude.com/docs/web-search";
        TraceStore.put("web.exa.runs", List.of(Map.of("provider", "exa", "httpStatus", 0,
                "clientAttemptObserved", false, "providerReceiptObserved", false,
                "outcome", "AUTH_OR_CONFIG", "failureClass", "AUTH_OR_CONFIG")));
        assertEquals(List.of(openAi, claude), ChatApiController.completeNamedOfficialCoverageSnippets(
                pair, List.of(openAi), query -> List.of(claude)));
        assertEquals(1, TraceStore.get("chat.search.providerQuery.namedOfficialCoverageRescueAttemptCount"));
    }

    @Test
    void pricingRescueKeepsTerminalSignalsAndRequiresExplicitExaSkipEvidence() {
        String pair = "OpenAI Responses API와 Anthropic Claude API의 웹 검색 공식 가격을 비교해 줘.";
        String claude = "Claude pricing\nURL: https://platform.claude.com/docs/web-search";
        var skip = Map.<String, Object>of("httpStatus", 0, "clientAttemptObserved", false,
                "providerReceiptObserved", false, "outcome", "AUTH_OR_CONFIG");
        for (var change : List.of(Map.of("httpStatus", 401), Map.of("httpStatus", 403), Map.of("httpStatus", 429),
                Map.of("httpStatus", "0"), Map.of("clientAttemptObserved", true),
                Map.of("providerReceiptObserved", true), Map.of("failureReason", "RATE_LIMIT"))) {
            var row = new java.util.HashMap<>(skip);
            row.putAll(change);
            TraceStore.put("web.exa.runs", List.of(row));
            assertEquals(List.of(claude), ChatApiController.completeNamedOfficialCoverageSnippets(
                    pair, List.of(claude), ignored -> { throw new AssertionError("terminal signal ignored"); }));
        }
        for (int status : List.of(401, 403, 429)) {
            TraceStore.put("web.exa.runs", List.of(Map.of("httpStatus", status,
                    "clientAttemptObserved", true, "providerReceiptObserved", true)));
            assertEquals(List.of(claude), ChatApiController.completeNamedOfficialCoverageSnippets(
                    pair, List.of(claude), ignored -> { throw new AssertionError("provider status replayed"); }));
        }
        TraceStore.put("web.exa.runs", List.of(Map.of("httpStatus", 0, "outcome", "AUTH_OR_CONFIG")));
        assertEquals(List.of(claude), ChatApiController.completeNamedOfficialCoverageSnippets(
                pair, List.of(claude), ignored -> { throw new AssertionError("unknown attempt treated as skip"); }));
        TraceStore.put("web.exa.runs", List.of());
        TraceStore.put("web.brave.attempt.runs", List.of(skip));
        assertEquals(List.of(claude), ChatApiController.completeNamedOfficialCoverageSnippets(
                pair, List.of(claude), ignored -> { throw new AssertionError("other provider ignored"); }));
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

        var directConcept = ChatApiController.applyAutomaticSearch(ChatRequestDto.builder().message("재귀 함수가 뭐야?").build());
        assertFalse(directConcept.isUseWebSearch());
        assertEquals(Boolean.FALSE, directConcept.getAlwaysSearchNaverBrave());
        assertFalse(controller.decidePublicWebSearch(directConcept, SearchMode.AUTO, true, 5));
        assertEquals("DIRECT_ANSWER", TraceStore.get("rag.dynamic.route"));
        assertEquals("stable_general_knowledge", TraceStore.get("rag.dynamic.routeReason"));

        var lite = ChatApiController.applyAutomaticSearch(ChatRequestDto.builder()
                .message("What is the population of Tallinn?").build());
        assertTrue(lite.isUseWebSearch());
        assertEquals(Boolean.FALSE, lite.getAlwaysSearchNaverBrave());
        assertTrue(controller.decidePublicWebSearch(lite, SearchMode.AUTO, true, 5));
        assertEquals("LIGHT", TraceStore.get("chat.search.autoDecision.depth"));
    }

    @Test
    void publicPolygonRoutingPreservesAnExplicitSearchChoiceAndSearchOff() {
        String question = "삼각형의 변은 몇 개인가요? 한 문장으로 답해 주세요.";
        var request = ChatRequestDto.builder().message(question).executionMode(ExecutionMode.AUTO)
                .searchMode(SearchMode.AUTO).build();

        var automatic = ChatApiController.applyAutomaticSearch(request);
        assertFalse(automatic.isUseWebSearch());
        assertFalse(controller.decidePublicWebSearch(automatic, SearchMode.AUTO, true, 5));
        assertEquals("DIRECT_ANSWER", TraceStore.get("rag.dynamic.route"));

        var explicit = ChatApiController.applyAutomaticSearch(request.toBuilder().executionMode(ExecutionMode.SELF_ASK).build());
        assertEquals(ExecutionMode.SELF_ASK, explicit.getExecutionMode());
        assertEquals(SearchMode.AUTO, explicit.getSearchMode());
        assertTrue(explicit.isUseWebSearch());
        assertTrue(controller.decidePublicWebSearch(explicit, SearchMode.AUTO, true, 5));
        assertEquals("LITE_RAG", TraceStore.get("rag.dynamic.route"));

        var off = ChatApiController.applyAutomaticSearch(explicit.toBuilder().searchMode(SearchMode.OFF).build());
        assertFalse(off.isUseWebSearch());
        assertFalse(controller.decidePublicWebSearch(off, SearchMode.OFF, true, 5));
    }


    @Test
    void factModeHonorsInternalOnlyRetrievalOnThePublicSurface() {
        ChatRequestDto dto = ChatApiController.applyAutomaticSearch(ChatRequestDto.builder()
                .message("이 홈페이지에서는 GraphRAG가 어떻게 작동해?").mode("FACT").searchMode(SearchMode.AUTO).build());
        assertTrue(dto.isUseWebSearch());
        assertFalse(controller.decidePublicWebSearch(dto, SearchMode.AUTO, true, 6));
        assertEquals("GRAPH_RAG", TraceStore.get("rag.dynamic.route"));
        assertEquals("internal_only_rag_scope", TraceStore.get("chat.search.light.reason"));

        var searchOffDecision = new com.example.lms.gptsearch.decision.SearchDecisionService()
                .decideForPublicChatSurface(
                        "외부 검색 없이 내부 자료만 참고해서 이 홈페이지에서는 GraphRAG가 어떻게 작동하는지 설명해 줘.",
                        SearchMode.OFF, 6);
        assertFalse(searchOffDecision.shouldSearch());
        assertEquals(com.example.lms.gptsearch.decision.DynamicRagRoutePolicy.DynamicRagRoute.GRAPH_RAG,
                searchOffDecision.route());
        assertEquals("internal_only_rag_scope", searchOffDecision.reason());
    }

    @Test
    void selfContainedTranslationWithOfficialSourceKeywordsSkipsCompatibilityWebSearch() {
        try (var translateFixture = new RoutingFixture();
             var upperUrlFixture = new RoutingFixture();
             var embeddedUrlFixture = new RoutingFixture();
             var lookupFixture = new RoutingFixture()) {
            translateFixture.send("Translate into Korean: official source and official doc", SearchMode.AUTO, false);
            verifyNoInteractions(translateFixture.search);

            upperUrlFixture.send("Translate this official source: HTTPS://example.org/Page", SearchMode.AUTO, false);
            verify(upperUrlFixture.search, atLeastOnce()).searchWithTrace(anyString(), anyInt());

            embeddedUrlFixture.send("Translate this official source: Read <https://example.org/Page>", SearchMode.AUTO, false);
            verify(embeddedUrlFixture.search, atLeastOnce()).searchWithTrace(anyString(), anyInt());

            lookupFixture.send("Cite official source documentation for PostgreSQL 17", SearchMode.AUTO, false);
            verify(lookupFixture.search, atLeastOnce()).searchWithTrace(anyString(), anyInt());
        }
    }

    @Test
    void forcedSearchRespectsExplicitInternalScopeWithoutDroppingGraphRetrieval() {
        String query = "내부 자료만 참고해서 이 홈페이지의 GraphRAG 동작 원리를 설명해 줘.";
        try (var fixture = new RoutingFixture()) {
            fixture.send(query, SearchMode.FORCE_DEEP, true);
            verifyNoInteractions(fixture.search);
        }

        var decision = new com.example.lms.gptsearch.decision.SearchDecisionService()
                .decideForPublicChatSurface(query, SearchMode.FORCE_DEEP, 6);
        assertFalse(decision.shouldSearch());
        assertEquals("GRAPH_RAG", decision.route().name());
        assertEquals("internal_only_rag_scope", decision.reason());
    }

    @ParameterizedTest
    @ValueSource(strings = {
            "내부 자료만 참고하지 말고 외부 웹에서 최신 자료도 검색해 줘.",
            "내부 자료만 참고하지는 말고 외부 웹에서 최신 자료도 검색해 줘.",
            "내부 자료만 참고할 게 아니라 외부 웹에서 최신 자료도 검색해 줘."
    })
    void negatedInternalOnlyScopeAllowsRequestedExternalResearch(String query) {
        for (var mode : List.of(SearchMode.AUTO, SearchMode.FORCE_LIGHT, SearchMode.FORCE_DEEP)) {
            try (var fixture = new RoutingFixture()) {
                fixture.send(query, mode, true);
                verify(fixture.search, atLeastOnce()).searchWithTrace(anyString(), anyInt());
            }
        }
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
    void publicAutoConceptQueriesUseTheDirectAnswerRoute() {
        var explicitOnly = ChatApiController.applyAutomaticSearch(ChatRequestDto.builder()
                .message("다형성의 정의를 일반적인 개념으로 두 문장만 설명해줘. 최신 정보나 외부 검색이 꼭 필요한 주제는 아니야.")
                .searchMode(SearchMode.AUTO)
                .useWebSearch(true)
                .useRag(true)
                .retrievalRequestIntent(new ChatRequestDto.RetrievalRequestIntent(true, true))
                .build());
        assertFalse(explicitOnly.isUseWebSearch());
        assertEquals(Boolean.FALSE, explicitOnly.getAlwaysSearchNaverBrave());

        var comparison = ChatApiController.applyAutomaticSearch(ChatRequestDto.builder()
                .message("이진 탐색 트리와 해시 테이블의 시간 복잡도 차이를 간단히 설명해줘")
                .searchMode(SearchMode.AUTO)
                .useWebSearch(true)
                .useRag(true)
                .retrievalRequestIntent(new ChatRequestDto.RetrievalRequestIntent(true, true))
                .build());
        assertFalse(comparison.isUseWebSearch());
        assertEquals(Boolean.FALSE, comparison.getAlwaysSearchNaverBrave());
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

    @Test
    void ordinaryAutoDirectDoesNotStartPrefetchOrAuxiliaryModel() {
        try (var forced = new RoutingFixture(); var research = new RoutingFixture();
             var greeting = new RoutingFixture(); var direct = new RoutingFixture()) {
            forced.send("What are the Atlas telescope specifications?", SearchMode.FORCE_LIGHT, true);
            verify(forced.search).searchWithTrace(anyString(), anyInt());
            research.send("What are the latest Atlas telescope specifications?", SearchMode.AUTO, true);
            verify(research.search, atLeastOnce()).searchWithTrace(anyString(), anyInt());

            var mainModel = mock(ChatModel.class);
            var disambiguator = mock(QueryDisambiguationService.class);
            var workflow = mock(ChatWorkflow.class, CALLS_REAL_METHODS);
            ReflectionTestUtils.setField(workflow, "chatModel", mainModel);
            ReflectionTestUtils.setField(workflow, "disambiguationService", disambiguator);
            var realChat = new ChatService(workflow);
            when(greeting.chat.continueChat(any(ChatRequestDto.class), any())).thenAnswer(
                    call -> realChat.continueChat(call.getArgument(0), call.getArgument(1)));
            assertEquals("local:social", greeting.send("Hello!", SearchMode.AUTO, true).getModelUsed());
            verifyNoInteractions(greeting.search, greeting.auxiliary, disambiguator, mainModel);

            direct.send("What is 17 * 24?", SearchMode.AUTO, true);
            assertAll(
                    () -> verifyNoInteractions(direct.search),
                    () -> verifyNoInteractions(direct.auxiliary),
                    () -> verify(direct.chat, atMostOnce()).continueChat(any(ChatRequestDto.class), any()));
        }
    }

    @Test
    void equivalentRefinementReusesOneScopedPrefetch() {
        String original = "Atlas telescope specifications site:observatory.example";
        String equivalent = "Atlas telescope specifications? site:observatory.example";
        assertEquals(2, scopedPrefetchCalls("Atlas telescope specifications",
                "Atlas telescope specifications site:manufacturer.example", () -> {}));
        assertEquals(2, scopedPrefetchCalls(original, original,
                () -> GuardContextHolder.getOrDefault().setOfficialOnly(true)));
        assertEquals(2, scopedPrefetchCalls(original, original,
                () -> GuardContextHolder.getOrDefault().setDomainProfile("fixture-domain")));
        assertEquals(1, scopedPrefetchCalls(original, equivalent, () -> {}),
                "Punctuation-only refinement within the same site scope must reuse the located prefetch");
        assertEquals(1, scopedPrefetchCalls(original,
                "Atlas telescope specifications. site:observatory.example", () -> {}));
    }

    @ParameterizedTest
    @CsvSource(delimiter = '|', value = {
            "Rust assert! site:doc.rust-lang.org | Rust assert site:doc.rust-lang.org",
            "Rust result? site:doc.rust-lang.org | Rust result site:doc.rust-lang.org",
            "Rust io result? site:doc.rust-lang.org | Rust io result site:doc.rust-lang.org",
            "C++ memory order site:cppreference.example | C memory order site:cppreference.example",
            "C# span site:learn.example | C span site:learn.example"
    })
    void syntaxBearingRefinementRequiresFreshScopedSearch(String original, String refinement) {
        assertEquals(2, scopedPrefetchCalls(original, refinement, () -> {}, "query_mismatch"));
    }

    @ParameterizedTest
    @ValueSource(strings = {"。", "？", "！", " !", " ?", " ."})
    void sentencePunctuationKeepsPrefetchIdentityBeforeSiteOrEnd(String punctuation) {
        String query = "Atlas telescope specifications";
        String site = " (site:observatory.example)";
        assertTrue(ChatApiController.prefetchQueryIdentityMatches(query + punctuation, query));
        assertTrue(ChatApiController.prefetchQueryIdentityMatches(query + punctuation + site, query + site));
    }

    @ParameterizedTest
    @CsvSource(delimiter = '|', value = {
            "Rust vec! | Rust vec",
            "Rust println! | Rust println",
            "Rust format! | Rust format",
            "release 1.0.1 | release 101",
            "runtime .NET | runtime NET",
            "runtime node.js | runtime nodejs",
            "operator !flag | operator flag",
            "compare != | compare =",
            "publisher in U.S. | publisher in U.S",
            "consult Dr. | consult Dr",
            "specifications? | specifications",
            "Rust result? | Rust result",
            "Rust io result? | Rust io result"
    })
    void syntaxBearingPunctuationRemainsInPrefetchIdentity(String original, String refinement) {
        assertFalse(ChatApiController.prefetchQueryIdentityMatches(original, refinement));
    }

    private static long scopedPrefetchCalls(String original, String refinement, Runnable adjustScope) {
        return scopedPrefetchCalls(original, refinement, adjustScope, null);
    }

    private static long scopedPrefetchCalls(String original, String refinement, Runnable adjustScope,
                                            String expectedMismatchReason) {
        try (var fixture = new RoutingFixture()) {
            when(fixture.chat.continueChat(any(ChatRequestDto.class), any())).thenAnswer(call -> {
                Function<String, List<String>> supplier = call.getArgument(1);
                adjustScope.run();
                var snippets = supplier.apply(refinement);
                if (expectedMismatchReason != null) {
                    assertEquals(expectedMismatchReason, TraceStore.get("chatApi.web.prefetch.mismatchReason"));
                }
                assertEquals(RoutingFixture.snippetsFor(refinement), snippets,
                        () -> "Unexpected evidence after prefetch decision "
                                + TraceStore.get("chatApi.web.prefetch.decision"));
                return ChatResult.of("fixture answer", "fixture-model", false);
            });
            fixture.send(original, SearchMode.FORCE_LIGHT, false);
            verify(fixture.search).searchWithTrace(anyString(), anyInt());
            return mockingDetails(fixture.search).getInvocations().stream()
                    .filter(invocation -> List.of("search", "searchWithTrace").contains(invocation.getMethod().getName()))
                    .count();
        }
    }

    @org.junit.jupiter.params.ParameterizedTest
    @org.junit.jupiter.params.provider.ValueSource(booleans = {false, true})
    void syncDistinguishesSessionCreationFromRecoveryFailure(boolean recovery) {
        try (var fixture = new RoutingFixture()) {
            when(fixture.history.startNewSession(any(), any(), any(), any(), any())).thenReturn(Optional.empty());
            var dto = ChatRequestDto.builder().message("synthetic input")
                    .sessionId(recovery ? 55L : null).useWebSearch(false).useRag(false).build();
            var request = new MockHttpServletRequest("POST", "/api/chat/sync");

            var error = assertThrows(IllegalStateException.class,
                    () -> fixture.controller.chatSync(dto, null, request));

            assertEquals(recovery ? "session recovery failed" : "session creation failed", error.getMessage());
            verify(fixture.history, times(1)).startNewSession(any(), any(), any(), any(), any());
            verifyNoInteractions(fixture.chat, fixture.search);
        }
    }

    @org.junit.jupiter.params.ParameterizedTest
    @org.junit.jupiter.params.provider.ValueSource(booleans = {false, true})
    void streamDebugMilestonesKeepTheirTypesAndOrder(boolean debug) {
        try (var fixture = new RoutingFixture()) {
            var dto = ChatRequestDto.builder().sessionId(42L).message("Find the official atlas telescope specifications")
                    .executionMode(ExecutionMode.AUTO).searchMode(SearchMode.FORCE_LIGHT)
                    .useWebSearch(true).useRag(false).webTopK(3).build();
            var request = new MockHttpServletRequest("POST", "/api/chat/stream");
            var events = fixture.controller.chatStream(dto, false, debug, null, request)
                    .collectList().block(java.time.Duration.ofSeconds(15));
            assertNotNull(events);
            assertTrue(events.stream().anyMatch(event -> "final".equals(event.event())));
            assertTrue(events.stream().noneMatch(event -> "error".equals(event.event())));
            verify(fixture.search, atLeastOnce()).searchWithTrace(anyString(), anyInt());

            var milestones = events.stream().map(event -> event.data())
                    .filter(java.util.Objects::nonNull)
                    .filter(event -> event.data() != null && (event.data().equals("debug stream update")
                            || event.data().equals("웹 검색을 시작합니다")
                            || event.data().equals("답변 요청에 사용할 설정을 정리합니다")
                            || event.data().equals("답변 요청을 준비했습니다")))
                    .map(event -> event.type() + " " + event.data())
                    .toList();
            assertEquals(debug ? List.of("status 웹 검색을 시작합니다",
                    "status 답변 요청에 사용할 설정을 정리합니다", "thought 답변 요청에 사용할 설정을 정리합니다",
                    "status 답변 요청을 준비했습니다", "thought 답변 요청을 준비했습니다") : List.of(), milestones);
        }
    }

    @ParameterizedTest
    @CsvSource({"false,3", "true,3", "false,40", "true,40"})
    void publicAutoPrefetchEvaluatesPolicyOnce(boolean stream, int requestedTopK) {
        try (var fixture = new RoutingFixture()) {
            var policy = spy(new SearchDecisionService());
            ReflectionTestUtils.setField(fixture.controller, "searchDecisionService", policy);
            String query = "What are the latest Atlas telescope specifications?";
            var dto = ChatRequestDto.builder().sessionId(42L).message(query).executionMode(ExecutionMode.AUTO)
                    .searchMode(SearchMode.AUTO).webTopK(requestedTopK).build();
            var request = new MockHttpServletRequest("POST", stream ? "/api/chat/stream" : "/api/chat/sync");
            request.addHeader("X-Awx-Chat-Surface", "chat");
            if (stream) {
                var events = fixture.controller.chatStream(dto, false, false, null, request)
                        .collectList().block(java.time.Duration.ofSeconds(15));
                assertNotNull(events);
                assertEquals(1, events.stream().filter(event -> "final".equals(event.event())).count());
                assertFalse(events.stream().anyMatch(event -> "error".equals(event.event())));
            } else {
                assertEquals(HttpStatus.OK, fixture.controller.chatSync(dto, null, request).getStatusCode());
            }
            var expected = new SearchDecisionService().decideForPublicChatSurface(
                    query, SearchMode.AUTO, requestedTopK, ExecutionMode.AUTO);
            verify(fixture.search).searchWithTrace(eq(query), eq(expected.topK()));
            verify(fixture.chat).continueChat(any(ChatRequestDto.class), any());
            verifyNoInteractions(fixture.auxiliary);
            verify(policy).decideForPublicChatSurface(query, SearchMode.AUTO, requestedTopK, ExecutionMode.AUTO);
            verifyNoMoreInteractions(policy);
        }
    }

    @Test
    void preheaderStopWithoutBoundQuestionDoesNotAppendAnOrphanMarker() {
        try (var fixture = new RoutingFixture()) {
            var run = fixture.registry.beginOrJoin(42L).context();
            var result = fixture.controller.cancel(42L, null, run.clientToken(), null);
            assertEquals(true, result.getBody().get("mainCancelled"));
            assertEquals(ChatRunRegistry.Status.CANCELLED,
                    fixture.registry.describeExact(42L, run.clientToken()).orElseThrow().status());
            verify(fixture.history, never()).appendMessage(eq(42L), eq("assistant"), anyString());
        }
    }

    @Test
    void stopAtSessionFrameOrdersQuestionBeforeMarkerWithoutReadyAck() {
        try (var fixture = new RoutingFixture()) {
            String query = "Write a short greeting";
            var dto = ChatRequestDto.builder().sessionId(42L).message(query).executionMode(ExecutionMode.AUTO)
                    .searchMode(SearchMode.AUTO).build();
            var request = new MockHttpServletRequest("POST", "/api/chat/stream");
            request.addHeader("X-Awx-Chat-Surface", "chat");
            request.addHeader("X-Chat-Run-Ack-Required", "1");
            when(fixture.history.appendMessageReturningId(42L, "user", query)).thenReturn(41L);
            var session = fixture.controller.chatStream(dto, false, false, null, request)
                    .filter(event -> "session".equals(event.event())).next().block(java.time.Duration.ofSeconds(10));
            assertNotNull(session);
            String token = session.data().data();
            var result = fixture.controller.cancel(42L, null, token, null);
            assertEquals(true, result.getBody().get("mainCancelled"));
            assertEquals(ChatRunRegistry.Status.CANCELLED,
                    fixture.registry.describeExact(42L, token).orElseThrow().status());
            var order = inOrder(fixture.history);
            order.verify(fixture.history).appendMessageReturningId(42L, "user", query);
            order.verify(fixture.history).appendMessage(42L, "assistant", "Response stopped");
            verify(fixture.chat, never()).continueChat(any(ChatRequestDto.class), any());
        }
    }

    private static final class RoutingFixture implements AutoCloseable {
        private static final String OWNER = "00000000-0000-0000-0000-000000000004";
        private static List<String> snippetsFor(String query) {
            int scopeStart = query.indexOf("site:");
            String domain = scopeStart < 0 ? "observatory.example"
                    : query.substring(scopeStart + "site:".length()).split("\\s+", 2)[0];
            return List.of("Atlas telescope specifications\nURL: https://" + domain + "/atlas");
        }
        private final ChatHistoryService history = mock(ChatHistoryService.class);
        private final ChatService chat = mock(ChatService.class);
        private final WebSearchProvider search = mock(WebSearchProvider.class);
        private final JevDecisionAdvisor auxiliary = mock(JevDecisionAdvisor.class);
        private final ChatRunRegistry registry = new ChatRunRegistry();
        private final ChatApiController controller;

        private RoutingFixture() {
            var settings = mock(SettingsService.class);
            var owners = mock(ClientOwnerKeyResolver.class);
            ReflectionTestUtils.setField(registry, "replayCapacity", 32);
            ReflectionTestUtils.setField(registry, "ttlSeconds", 60);
            controller = new ChatApiController(history, chat, null, settings, null, search,
                    null, null, null, null, null, null, null, null, null, new ChatStreamEmitter(),
                    new ObjectMapper(), null, registry, owners);
            ReflectionTestUtils.setField(controller, "publicRequestBudgetGuard", mock(PublicRequestBudgetGuard.class));
            ReflectionTestUtils.setField(controller, "jevDecisionAdvisor", auxiliary);

            when(settings.getAllSettings()).thenReturn(Map.of());
            when(settings.getChatAdminOverrides()).thenReturn(Map.of());
            when(owners.ownerKey()).thenReturn(OWNER);
            var session = new ChatSession("routing fixture", OWNER, "ANON");
            session.setId(42L);
            when(history.startNewSession(any(), any(), any(), any(), any())).thenReturn(Optional.of(session));
            when(history.getSessionForRequest(42L)).thenReturn(session);
            when(history.getSessionWithMessages(42L)).thenReturn(session);
            when(history.appendMessageReturningId(eq(42L), eq("assistant"), anyString())).thenReturn(43L);
            when(chat.continueChat(any(ChatRequestDto.class), any()))
                    .thenReturn(ChatResult.of("fixture answer", "fixture-model", false));
            when(search.searchWithTrace(anyString(), anyInt()))
                    .thenAnswer(call -> new NaverSearchService.SearchResult(snippetsFor(call.getArgument(0)), null));
            when(search.search(anyString(), anyInt())).thenAnswer(call -> snippetsFor(call.getArgument(0)));
        }

        private ChatResponseDto send(String query, SearchMode searchMode, boolean publicSurface) {
            TraceStore.clear();
            GuardContextHolder.clear();
            var request = new MockHttpServletRequest("POST", "/api/chat/sync");
            if (publicSurface) request.addHeader("X-Awx-Chat-Surface", "chat");
            var dto = ChatRequestDto.builder().message(query).executionMode(ExecutionMode.AUTO)
                    .searchMode(searchMode).webTopK(3);
            if (!publicSurface) dto.useWebSearch(true).useRag(false);
            var response = controller.chatSync(dto.build(), null, request);
            assertEquals(HttpStatus.OK, response.getStatusCode());
            return response.getBody();
        }

        @Override
        public void close() {
            ReflectionTestUtils.invokeMethod(registry, "shutdown");
            GuardContextHolder.clear();
        }
    }
}
