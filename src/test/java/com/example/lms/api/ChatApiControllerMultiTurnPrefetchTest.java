package com.example.lms.api;

import com.example.lms.domain.ChatSession;
import com.example.lms.domain.enums.AnswerMode;
import com.example.lms.dto.ChatRequestDto;
import com.example.lms.gptsearch.dto.SearchMode;
import com.example.lms.orchestration.WorkflowOrchestrator;
import com.example.lms.plan.PlanHintApplier;
import com.example.lms.rag.model.QueryDomain;
import com.example.lms.service.ChatHistoryService;
import com.example.lms.service.SettingsService;
import com.example.lms.service.guard.GuardContext;
import com.example.lms.service.postprocess.OutputSanitizer;
import com.example.lms.web.ClientOwnerKeyResolver;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.EnumSource;

import java.util.List;
import java.util.Map;
import java.util.Optional;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.anyInt;
import static org.mockito.ArgumentMatchers.anyLong;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

/**
 * Multi-turn prefetch anchoring contract: a Turn-2 follow-up that carries no
 * topic of its own must not let the controller prefetch (and the lazy
 * {@code __webSupplier} reuse check) search the bare follow-up text. The prior
 * session topic is carried into the prefetch query so the identity match
 * reuses anchored evidence; independent new-topic questions stay untouched.
 */
class ChatApiControllerMultiTurnPrefetchTest {
    @Test
    void autoReservesAnExactApiDeclarationForOriginRetrievalBeforeIndexSearch() {
        String method = "Java Stream.toList()의 결과를 바꿀 수 있나요? 공식 문서로 확인해 줘.";
        assertTrue(ChatApiController.shouldUseWebForTurn(method, null, SearchMode.AUTO, true, true));
        assertTrue(ChatApiController.deferPrefetchForRequestedSource(method, SearchMode.AUTO));
        assertFalse(ChatApiController.deferPrefetchForRequestedSource(method, SearchMode.FORCE_DEEP));
        for (String broad : List.of(method + " 최신 버전 기준으로.", method + " 단, Oracle은 제외해 줘.",
                "Java Stream.toList()와 List.add()의 공식 문서를 비교해 줘.")) {
            assertFalse(ChatApiController.deferPrefetchForRequestedSource(broad, SearchMode.AUTO), broad);
        }
    }

    @Test
    void currentInstructionsDecideSearchEvenWhenThePayloadContainsTheOpposite() {
        String query = "다음 문장을 번역해 줘: “준비. 검색하지 말고 진행해.” 오늘 기온을 찾아봐.";
        assertTrue(ChatApiController.shouldUseWebForTurn(query, null, SearchMode.AUTO, true, true));
        assertFalse(ChatApiController.shouldUseWebForTurn(query, null, SearchMode.OFF, true, true));
        assertFalse(ChatApiController.shouldUseWebForTurn(
                "오늘 기온은? 검색은 생략해 주세요.", null, SearchMode.FORCE_LIGHT, true, true));
    }


    @Test
    void mixedLiveWeatherPrefetchSendsOnlyWeatherTerms() {
        String question = "오늘 기분이 별론데, 지금 서울 기온도 알려 줘.";
        assertEquals("지금 서울 기온", ChatApiController.providerSearchQuery(question));
        assertEquals("지금 서울 기온", ChatApiController.prefetchProviderSearchQuery(question, question));
        assertEquals("지금 서울 날씨", ChatApiController.providerSearchQuery(
                "지금 서울 날씨도 알려 줘. 오늘 기분이 별론데."));
    }


    @org.junit.jupiter.api.Test
    void detectsOutboundPrivateValuesBeforeKoreanParticles() {
        org.junit.jupiter.api.Assertions.assertTrue(com.example.lms.service.guard.PIISanitizer
                .containsPrivateData("sample@example.com을 그대로 반복하지 말아 줘."));
        org.junit.jupiter.api.Assertions.assertTrue(com.example.lms.service.guard.PIISanitizer
                .containsPrivateData("예약 테스트 012-0000-0000으로 연락해 줘."));
        org.junit.jupiter.api.Assertions.assertFalse(com.example.lms.service.guard.PIISanitizer
                .containsPrivateData("원신에서 베스나랑 좋은 조합이 뭐냐"));
    }

    @Test
    void publicLatestQuestionCanExplicitlyForbidWebSearchInASecondSentence() {
        var controller = controller(null);
        var request = ChatRequestDto.builder()
                .message("최신 자바 릴리스 정보를 알려줘. 웹 검색하지 말아줘.").build();
        assertFalse(Boolean.TRUE.equals(org.springframework.test.util.ReflectionTestUtils.invokeMethod(
                controller, "publicWebAllowed", request, null)));
        for (String query : java.util.List.of("최신 OpenJDK 배포일을 알려줘, 웹 검색 없이.",
                "Explain the latest release, but do not browse.")) {
            assertFalse(Boolean.TRUE.equals(org.springframework.test.util.ReflectionTestUtils.invokeMethod(
                    controller, "publicWebAllowed", request.toBuilder().message(query).build(), null)));
        }
        var vectorOnly = ChatRequestDto.builder().message("최신 Java 릴리스")
                .searchScopes(java.util.List.of("vector")).build();
        assertFalse(Boolean.TRUE.equals(org.springframework.test.util.ReflectionTestUtils.invokeMethod(
                controller, "publicWebAllowed", vectorOnly, null)));
    }

    @Test
    void aSupportedResearchFollowUpDoesNotNeedToRestateTheSearchTopic() {
        String topic = "잡코리아에, 현재 rag쪽 일자리 많냐?";
        for (String followUp : List.of("그걸 네가 찾아야 하잖아..", "rag공고 많나 찾아봐.", "집계해.",
                "RAG가 핵심 업무인 공고와 우대사항에만 언급된 공고를 나눠 집계 해줘.")) {
            assertTrue(ChatApiController.shouldUseWebForTurn(followUp, topic, SearchMode.AUTO, true, false), followUp);
            assertFalse(ChatApiController.shouldUseWebForTurn(followUp, null, SearchMode.AUTO, true, false), followUp);
            assertFalse(ChatApiController.shouldUseWebForTurn(followUp, topic, SearchMode.OFF, true, false), followUp);
        }
        assertFalse(ChatApiController.shouldUseWebForTurn("검색하지 말고 집계해.", topic, SearchMode.AUTO, true, false));
        assertFalse(ChatApiController.shouldUseWebForTurn("RAG가 뭐야?", topic, SearchMode.AUTO, true, false));
    }

    @Test
    void ownedResearchHistoryCarriesTheScopeAndKeepsCurrentInstructions() {
        String first = "잡코리아에, 현재 rag쪽 일자리 많냐?";
        var history = new java.util.ArrayList<ChatHistoryService.RecentHistoryTurn>();
        history.add(new ChatHistoryService.RecentHistoryTurn(1L, "user", first, 0));
        history.add(new ChatHistoryService.RecentHistoryTurn(2L, "assistant", "아직 확인되지 않았습니다.", 1));

        long messageId = 3L;
        for (String turn : List.of("그걸 네가 찾아야 하잖아..", "rag공고 많나 찾아봐.", "집계해.",
                "RAG가 핵심 업무인 공고와 우대사항에만 언급된 공고를 나눠 집계 해줘.")) {
            String searchQuery = ChatApiController.continuedWebQuery(history, turn);
            assertTrue(searchQuery.startsWith(first), turn);
            if (turn.contains("우대사항")) assertTrue(searchQuery.endsWith(turn));
            var request = ChatRequestDto.builder().message(turn).build();
            request.bindContinuedWebQuery(searchQuery);
            var effective = ChatApiController.applyAutomaticSearch(request);
            assertEquals(turn, effective.getMessage());
            assertEquals(searchQuery, effective.getContinuedWebQuery());
            assertTrue(effective.isUseWebSearch(), turn);
            history.add(new ChatHistoryService.RecentHistoryTurn(messageId++, "user", turn, history.size()));
        }

        String newSite = ChatApiController.continuedWebQuery(history, "사람인도 찾아봐.");
        assertTrue(newSite.startsWith("사람인에서"));
        assertEquals(newSite, ChatApiController.continuedWebQuery(history, "그걸 사람인에서 찾아봐."));
        assertTrue(newSite.contains("rag쪽 일자리"));
        assertFalse(newSite.contains("잡코리아"));
        assertNull(ChatApiController.continuedWebQuery(history, "부산 간호사 공고를 직급별로 집계해줘."));
        assertNull(ChatApiController.continuedWebQuery(history, "검색하지 말고 집계해."));
        assertNull(ChatApiController.continuedWebQuery(history, "https://example.org/list에서 찾아봐."));
        history.add(new ChatHistoryService.RecentHistoryTurn(messageId, "user", "이제 다른 주제로 이야기하자.", history.size()));
        assertNull(ChatApiController.continuedWebQuery(history, "집계해."));
    }

    @Test
    void deicticCountRetainsOnlyTheOwnedResearchScope() {
        String seed = "잡코리아에, 현재 RAG 관련 일자리가 많냐?";
        String question = "그중 RAG가 주요업무인 공고는 몇 개야?";
        var history = List.of(new ChatHistoryService.RecentHistoryTurn(1L, "user", seed, 0));

        assertTrue(ChatApiController.shouldUseWebForTurn(question, seed, SearchMode.AUTO, true, false));
        assertEquals(seed + " site:jobkorea.co.kr " + question, ChatApiController.continuedWebQuery(history, question));
        assertNull(ChatApiController.continuedWebQuery(List.of(), question));
        assertFalse(ChatApiController.shouldUseWebForTurn(question, seed, SearchMode.OFF, true, false));
    }

    @Test
    void knownSourceComparisonAndExplicitNewScopeDoNotMixSites() {
        String seed = "잡코리아에, 현재 RAG 관련 일자리가 많냐?";
        String question = "사람인은 어때?";
        var history = List.of(new ChatHistoryService.RecentHistoryTurn(1L, "user", seed, 0));

        assertTrue(ChatApiController.shouldUseWebForTurn(question, seed, SearchMode.AUTO, true, false));
        String switched = ChatApiController.continuedWebQuery(history, question);
        assertEquals("사람인에서 현재 RAG 관련 일자리가 많냐? site:saramin.co.kr", switched);
        assertNull(ChatApiController.continuedWebQuery(history, "리눅스는 어때?"));
        assertNull(ChatApiController.continuedWebQuery(List.of(), question));
        assertFalse(ChatApiController.shouldUseWebForTurn(question, seed, SearchMode.OFF, true, false));

        var switchedHistory = List.of(history.get(0),
                new ChatHistoryService.RecentHistoryTurn(2L, "user", question, 1));
        assertEquals(switched, ChatApiController.continuedWebQuery(switchedHistory, "집계해."));
        for (String standalone : List.of("사람인에서 현재 RAG 채용공고를 찾아봐.",
                "사람인에서 현재 Spring AI 채용공고를 찾아봐.")) {
            String scoped = standalone + " site:saramin.co.kr";
            assertEquals(scoped, ChatApiController.continuedWebQuery(history, standalone));
            assertEquals(scoped, ChatApiController.continuedWebQuery(List.of(history.get(0),
                    new ChatHistoryService.RecentHistoryTurn(2L, "user", standalone, 1)), "집계해."));
        }
    }

    @Test
    void independentUnmappedResearchScopeDoesNotInheritPreviousProviderConstraints() {
        String seed = "잡코리아에, 현재 RAG 관련 서울 일자리가 많냐?";
        String current = "원티드에서 최신 RAG 일자리를 찾아봐.";
        var prior = new ChatHistoryService.RecentHistoryTurn(1L, "user", seed, 0);
        var history = List.of(prior);

        assertNull(ChatApiController.continuedWebQuery(history, current));
        assertTrue(ChatApiController.applyAutomaticSearch(ChatRequestDto.builder().message(current).build())
                .isUseWebSearch());
        assertEquals(seed + " site:jobkorea.co.kr",
                ChatApiController.continuedWebQuery(history, "그걸 다시 찾아봐."));
        assertTrue(ChatApiController.continuedWebQuery(history, "거기에서 최신 RAG 일자리를 다시 찾아봐.")
                .startsWith(seed));
        assertEquals(current, ChatApiController.continuedWebQuery(List.of(prior,
                new ChatHistoryService.RecentHistoryTurn(2L, "user", current, 1)), "집계해."));
        assertFalse(ChatApiController.applyAutomaticSearch(ChatRequestDto.builder()
                .message(current + " 웹 검색하지 말아줘.").build()).isUseWebSearch());
    }

    @Test
    void sharedAttributeDoesNotAttachAnIndependentResearchTopicToTheOldOne() {
        String previous = "테라리아 무기 최신 정보를 웹에서 확인해줘.";
        var history = List.of(new ChatHistoryService.RecentHistoryTurn(1L, "user", previous, 0));

        assertNull(ChatApiController.continuedWebQuery(history, "스타듀밸리 무기 추천을 찾아봐."));
        assertEquals(previous, ChatApiController.continuedWebQuery(history, "그걸 다시 찾아봐."));
        String sameTopic = "테라리아 무기 추천을 찾아봐.";
        assertEquals(previous + " " + sameTopic, ChatApiController.continuedWebQuery(history, sameTopic));
    }

    @Test
    void publicAutomaticSearchIgnoresStoredOffAndManualProviderFlags() {
        var legacy = ChatRequestDto.builder().searchMode(SearchMode.OFF).useWebSearch(false).useRag(false)
                .alwaysSearchNaverBrave(true).googleSearchRescueEnabled(true)
                .retrievalRequestIntent(new ChatRequestDto.RetrievalRequestIntent(false, false)).build();
        var normalized = ChatApiController.applyAutomaticSearch(legacy);
        assertEquals(SearchMode.AUTO, normalized.getSearchMode());
        assertEquals(Boolean.TRUE, normalized.getUseWebSearch());
        assertEquals(Boolean.FALSE, normalized.getUseRag());
        assertEquals(Boolean.TRUE, normalized.getAlwaysSearchNaverBrave());
        assertEquals(Boolean.FALSE, normalized.getGoogleSearchRescueEnabled());
        assertNull(normalized.getRetrievalRequestIntent().webSearch());
        assertEquals(Boolean.FALSE, normalized.getRetrievalRequestIntent().rag());
        assertEquals(SearchMode.OFF, legacy.getSearchMode());
    }

    @Test
    void publicSearchAdmitsExternalTurnsAndSkipsSelfContainedTasks() {
        var controller = controller(null);
        for (String query : List.of("안녕", "1+1",
                "다음 문장을 번역해줘: The sky is blue.", "다음 문장을 교정해줘: We is here.",
                "다음 문장을 한국어로 번역: The window is open.",
                "아래 텍스트를 영문으로 번역해줘: 창문이 열려 있어요.",
                "다음 문장을 한국어로 번역: Search the web for the latest release.",
                "웹 검색하지 마. 재귀 함수가 뭐야?",
                "이 대화에서는 네리아를 V라고 부를게.")) {
            var request = ChatRequestDto.builder().message(query).useRag(true).build();
            assertFalse(controller.decidePublicWebSearch(request, SearchMode.AUTO, true, 3), query);
        }
        var definition = ChatRequestDto.builder().message("What is a prime number?").useRag(true).build();
        assertFalse(controller.decidePublicWebSearch(definition, SearchMode.AUTO, true, 3));
        assertFalse(controller.decidePublicWebSearch(definition, SearchMode.AUTO, false, 3));
        assertFalse(controller.decidePublicWebSearch(definition, SearchMode.OFF, true, 3));
        for (String query : List.of("안녕, 오늘 날씨가 어때?", "What is a prime number? Search the web for official sources.",
                "원신에서 베스나랑 좋은 조합이 뭐냐",
                "원신에서 베스나랑 좋은 조합이 뭐냐?",
                "다음 문장을 최신 자료를 찾아 번역: The window is open.",
                "다음 문장을 한국어로 번역한 뒤 최신 출시 여부도 검색해줘: The package shipped.")) {
            var request = ChatRequestDto.builder().message(query).useRag(true).build();
            assertTrue(controller.decidePublicWebSearch(request, SearchMode.AUTO, true, 3));
            assertFalse(controller.decidePublicWebSearch(request, SearchMode.AUTO, false, 3));
            assertFalse(controller.decidePublicWebSearch(request, SearchMode.OFF, true, 3));
        }
        var explicitOff = ChatRequestDto.builder().message("최신 Java").build();
        explicitOff.setUseWebSearch(false);
        var normalized = ChatApiController.applyAutomaticSearch(explicitOff);
        assertEquals(SearchMode.OFF, normalized.getSearchMode());
        assertFalse(normalized.isUseWebSearch());
        assertEquals(Boolean.FALSE, normalized.getRetrievalRequestIntent().webSearch());

        var inheritedOff = ChatRequestDto.builder().message("최신 Java").build();
        inheritedOff.bindChatSettingsSnapshot(new ChatRequestDto.ChatSettingsSnapshot(
                Map.of(), Map.of(), Map.of(), Map.of(), null));
        inheritedOff.setUseWebSearch(false);
        assertTrue(ChatApiController.applyAutomaticSearch(inheritedOff).isUseWebSearch());

        var rawModeOff = ChatRequestDto.builder().message("최신 Java").build();
        rawModeOff.bindChatSettingsSnapshot(new ChatRequestDto.ChatSettingsSnapshot(
                Map.of(), Map.of(), Map.of("searchMode", "OFF"), Map.of(), null));
        assertFalse(ChatApiController.applyAutomaticSearch(rawModeOff).isUseWebSearch());
    }

    @Test
    void fixedWonArithmeticPreservesForcedAndScopedSearchAdmission() {
        var controller = controller(null);
        var request = ChatRequestDto.builder().message("매달 삼만 원씩 여섯 달 내면 총 얼마인가요?")
                .searchMode(SearchMode.AUTO).useRag(true).build();
        assertFalse(ChatApiController.applyAutomaticSearch(request).isUseWebSearch());
        assertFalse(controller.decidePublicWebSearch(request, SearchMode.AUTO, true, 3));

        var attached = request.toBuilder()
                .attachmentIds(List.of("00000000-0000-4000-8000-000000000001")).build();
        assertTrue(ChatApiController.applyAutomaticSearch(attached).isUseWebSearch());
        assertTrue(controller.decidePublicWebSearch(attached, SearchMode.AUTO, true, 3));

        for (SearchMode mode : List.of(SearchMode.FORCE_LIGHT, SearchMode.FORCE_DEEP)) {
            var forced = request.toBuilder().searchMode(mode).build();
            assertTrue(ChatApiController.applyAutomaticSearch(forced).isUseWebSearch());
            assertTrue(controller.decidePublicWebSearch(forced, mode, true, 3));

            var optedOut = forced.toBuilder().message(forced.getMessage() + " 검색하지 마세요.").build();
            assertFalse(Boolean.TRUE.equals(org.springframework.test.util.ReflectionTestUtils.invokeMethod(
                    controller, "publicWebAllowed", optedOut, null)));
        }
    }

    @Test
    void publicSearchProtectsUnredactedPrivateInputBeforePrefetch() {
        var controller = controller(null);
        for (String query : List.of("이 메일을 찾아줘 person@example.test", "내 전화는 010-1234-5678",
                "Authorization: Bearer sample-token", "api_key=example-input")) {
            var request = ChatRequestDto.builder().message(query).build();
            assertFalse(Boolean.TRUE.equals(org.springframework.test.util.ReflectionTestUtils.invokeMethod(
                    controller, "publicWebAllowed", request, null)));
        }
    }

    @Test
    void recommendationSearchPreservesTheNamedSubjectAndDropsUnrelatedSnippets() {
        String original = "원신에서 베스나랑 좋은 조합이 뭐냐";
        assertEquals("원신 베스나 추천 파티 조합", ChatApiController.providerSearchQuery(original));
        assertEquals("베스나 추천 무기", ChatApiController.providerSearchQuery("베스나한테 좋은 무기는 뭐냐"));
        assertEquals("Nova-X 호환 장비 추천", ChatApiController.providerSearchQuery("Nova-X용 호환 장비 추천"));
        assertEquals(original, ChatApiController.scopedWebQuery(original, "원신 바레사 추천 조합"));
        assertEquals("베스나", com.example.lms.service.FollowUpTopicCarryoverHelper.extractTopicFromQuery(original));
        assertNull(com.example.lms.util.QueryTypeHeuristics.recommendationEntityQuestion("베스나랑 바레사 비교해줘"));
        var unrelated = "원신 바레사 파티 조합\nURL: https://example.test/first";
        var relevant = "베스나의 추천 파티 조합\nURL: https://example.test/second";
        assertEquals(List.of(relevant), ChatApiController.prioritizeDomainEvidenceSnippets(original, List.of(unrelated, relevant)));
    }

    @Test
    void namedRecommendationCarriesOnlyTheMatchingUserScopeIntoTheSameProviderQuery() {
        String followUp = "푸른별한테 좋은 무기는 뭐냐";
        var prior = new ChatHistoryService.RecentHistoryTurn(1L, "user", "달빛전설에서 푸른별이랑 좋은 조합이 뭐냐", 0);
        var other = new ChatHistoryService.RecentHistoryTurn(2L, "user", "원신에서 붉은별이랑 좋은 조합이 뭐냐", 1);
        var assistant = new ChatHistoryService.RecentHistoryTurn(3L, "assistant", "다른게임에서 푸른별이랑 좋은 조합이 뭐냐", 2);

        String scope = ChatApiController.resolvePrefetchAnchorSubject(List.of(prior, assistant), followUp, null, false);
        assertEquals("달빛전설", scope);
        String prefetch = ChatApiController.anchoredPrefetchQuery(followUp, scope);
        assertEquals("달빛전설 푸른별 추천 무기", ChatApiController.providerSearchQuery(prefetch));
        String supplier = ChatApiController.effectiveSupplierRequestedQuery(followUp, "붉은별 추천 무기", scope, prefetch);
        assertEquals(prefetch, supplier);
        assertNull(ChatApiController.resolvePrefetchAnchorSubject(List.of(prior, other, assistant), followUp, null, false));
        assertEquals("푸른별 추천 무기", ChatApiController.providerSearchQuery(followUp));
    }

    @Test
    void mainBrowserIdentificationDoesNotCaptureTheInterviewOrGenericApi() {
        var request = new org.springframework.mock.web.MockHttpServletRequest();
        request.addHeader("X-Awx-Rag-Inspector", "true");
        request.addHeader("Sec-Fetch-Site", "same-origin");
        request.addHeader("Referer", "https://example.test/interview");
        assertFalse(ChatApiController.isPublicChatBrowser(request));
        request.removeHeader("Referer");
        request.addHeader("Referer", "https://example.test/chat?debug=true");
        assertTrue(ChatApiController.isPublicChatBrowser(request));
        request.removeHeader("Referer");
        assertFalse(ChatApiController.isPublicChatBrowser(request));
        request.addHeader("X-Awx-Chat-Surface", "chat");
        assertTrue(ChatApiController.isPublicChatBrowser(request));
    }

    @Test
    void automaticNeedDistinguishesLocalWorkFromFreshAndComparativeEvidence() {
        var decisions = new com.example.lms.gptsearch.decision.SearchDecisionService();
        assertFalse(decisions.decideForPublicChat("Translate: Did the new release ship today?", 5).shouldSearch());
        assertFalse(decisions.decideForPublicChat("What is a prime number?", 5).shouldSearch());
        assertTrue(decisions.decideForPublicChat("신규 캐릭터의 공식 발표 자료를 알려줘.", 5).shouldSearch());
        assertTrue(decisions.decideForPublicChat("오늘 기준 최신 버전은?", 5).shouldSearch());
        assertEquals(com.example.lms.gptsearch.decision.SearchDecision.Depth.DEEP,
                decisions.decideForPublicChat("OpenJDK JEP 395와 JEP 359의 변경점을 비교해줘.", 5).depth());
    }

    @Test
    void officialTechnicalQuestionsAddRetrievalTermsInTheExistingSearchSlot() {
        Map<String, String> cases = Map.of(
                "PostgreSQL에서 MVCC가 기술적으로 어떻게 작동하는지 공식 문서 근거와 함께 자세히 설명해줘.",
                "PostgreSQL MVCC concurrency control official documentation",
                "현재 Java의 최신 정식 피처 릴리스가 무엇인지 출시일과 공식 출처를 들어 설명해 줘.",
                "Java JDK general availability feature release official notes");
        cases.forEach((question, terms) -> {
            String providerQuery = ChatApiController.providerSearchQuery(question);
            assertEquals(question + " " + terms, providerQuery);
            assertEquals(1, ChatApiController.maxWebSearchCallsPerPhase(question));
            assertNull(ChatApiController.domainEvidenceFallbackSearchQuery(question, providerQuery, List.of()));
            assertNull(ChatApiController.domainEvidenceFallbackSearchQuery(question, providerQuery, List.of("one hit")));
            assertFalse(ChatApiController.shouldUseWebForTurn(question, null, SearchMode.OFF, true, false));
            assertFalse(ChatApiController.shouldUseWebForTurn(question, null, SearchMode.AUTO, false, false));
            assertFalse(ChatApiController.shouldUseWebForTurn("검색하지 말고 " + question, null, SearchMode.AUTO, true, false));
            String explicitlyScoped = "site:example.org " + question;
            assertEquals(explicitlyScoped, ChatApiController.providerSearchQuery(explicitlyScoped));
        });
        String casual = "PostgreSQL MVCC가 어떻게 동작하는지 설명해 주세요.";
        assertEquals(casual, ChatApiController.providerSearchQuery(casual));
        String javascript = "JavaScript의 최신 릴리스를 공식 출처로 설명해 주세요.";
        assertEquals(javascript, ChatApiController.providerSearchQuery(javascript));
    }

    @org.junit.jupiter.api.Test
    void explicitJavaNormativeDocumentScopesSearchAndAdmitsOnlyMatchingProviderLocations() {
        var jep = "OpenJDK JEP 395 공식 문서에서 record 생성자 설명을 인용해줘";
        var oracle = "Oracle Java SE 25 언어 명세의 compact constructor 조항을 새로 검색해줘";
        var genuineJep = "Record rules\nURL: https://openjdk.org/jeps/395";
        var genuineOracle = "Constructor rules\nURL: https://docs.oracle.com/javase/specs/jls/se25/html/jls-8.html#jls-8.10.4.2";
        var snippets = java.util.List.of("NASA Java archive\nURL: https://nasa.gov/jeps/395", genuineJep, genuineOracle,
                "Wrong version\nURL: https://docs.oracle.com/javase/specs/jls/se24/html/jls-8.html",
                "Unrelated JEP\nURL: https://openjdk.org/jeps/359",
                "False host\nURL: https://openjdk.org.example.net/jeps/395",
                "JLS contents only\nURL: https://docs.oracle.com/javase/specs/jls/se25/html/index.html",
                "JLS PDF without a bound section\nURL: https://docs.oracle.com/javase/specs/jls/se25/jls25.pdf");
        org.junit.jupiter.api.Assertions.assertTrue(ChatApiController.providerSearchQuery(jep).startsWith("site:openjdk.org/jeps/ "));
        String jepOrder = "OpenJDK JEP 395 컴팩트 생성자의 검증과 필드 초기화 순서를 공식 문서에서 인용해줘.";
        org.junit.jupiter.api.Assertions.assertEquals(
                "site:openjdk.org/jeps/ OpenJDK JEP 395 compact constructor \"validating and normalizing parameters\"",
                ChatApiController.providerSearchQuery(jepOrder));
        org.junit.jupiter.api.Assertions.assertFalse(ChatApiController.providerSearchQuery(jep)
                .contains("\"validating and normalizing parameters\""));
        org.junit.jupiter.api.Assertions.assertTrue(ChatApiController.providerSearchQuery(oracle)
                .startsWith("site:docs.oracle.com/javase/specs/jls/se25/html/jls-8.html Java records compact constructor"));
        org.junit.jupiter.api.Assertions.assertEquals(java.util.List.of(genuineJep), ChatApiController.prioritizeDomainEvidenceSnippets(jep, snippets));
        org.junit.jupiter.api.Assertions.assertEquals(java.util.List.of(genuineOracle), ChatApiController.prioritizeDomainEvidenceSnippets(oracle, snippets));
        org.junit.jupiter.api.Assertions.assertEquals(snippets, ChatApiController.prioritizeDomainEvidenceSnippets("Java String 비교", snippets));
        org.junit.jupiter.api.Assertions.assertNull(com.example.lms.util.QueryTypeHeuristics.javaOfficialSource("Compare OpenJDK JEP 395 and JEP 359"));
        org.junit.jupiter.api.Assertions.assertNotNull(
                com.example.lms.util.QueryTypeHeuristics.javaOfficialSource("OpenJDK JEP 395 공식 문서의 JEP 395를 인용해줘"));
        org.junit.jupiter.api.Assertions.assertTrue(ChatAttachmentQuestionDetector.looksLikeAttachmentQuestion(jep));
        org.junit.jupiter.api.Assertions.assertTrue(ChatApiController.explicitNamedWebDocument(jep));
        org.junit.jupiter.api.Assertions.assertFalse(ChatApiController.explicitNamedWebDocument("이 첨부 문서를 읽어줘"));
    }


    @Test
    void missingPriorEvidenceAllowsOnlyAnchoredElaborationInAutoMode() {
        assertTrue(ChatApiController.shouldUseWebForTurn("더 자세히 말해줘봐.", "OpenJDK",
                SearchMode.AUTO, true, false));
        assertFalse(ChatApiController.shouldUseWebForTurn("더 자세히 말해줘봐.", null,
                SearchMode.AUTO, true, false));
        assertFalse(ChatApiController.shouldUseWebForTurn("더 자세히 말해줘봐.", "OpenJDK",
                SearchMode.OFF, true, false));
        assertFalse(ChatApiController.shouldUseWebForTurn("더 자세히 말해줘봐.", "OpenJDK",
                SearchMode.AUTO, false, false));
        assertFalse(ChatApiController.shouldUseWebForTurn("검색하지 말고 더 자세히 설명해줘.", "OpenJDK",
                SearchMode.AUTO, true, false));
    }

    @Test
    void officialFacetRecoveryKeepsTheOwnedTopicAndSearchControls() {
        String query = "공식 음반이나 활동을 조금 더 설명해줘.";
        var history = mock(ChatHistoryService.class);
        when(history.getRecentHistoryWindow(eq(19L), anyInt())).thenReturn(Optional.of(List.of(
                new ChatHistoryService.RecentHistoryTurn(1L, "user", "hebi가 뭐냐?", 0),
                new ChatHistoryService.RecentHistoryTurn(2L, "user", "더 자세히 말해줘봐.", 2))));
        var controller = controller(history);
        String anchor = controller.resolveTurnPrefetchAnchorSubject(session(19L), query, false);

        assertEquals("hebi", anchor);
        assertEquals("hebi " + query, ChatApiController.anchoredPrefetchQuery(query, anchor));
        assertTrue(ChatApiController.shouldUseWebForTurn(query, anchor, SearchMode.AUTO, true, false));
        assertTrue(ChatApiController.shouldUseWebForTurn("공식 사양과 호환성을 좀 더 알려줘.", "OpenJDK",
                SearchMode.AUTO, true, false));
        assertFalse(ChatApiController.mayRecoverFollowUpSearch(query, SearchMode.AUTO, true, false));
        assertTrue(ChatApiController.mayRecoverFollowUpSearch(
                "더 자세히 말해줘봐.", SearchMode.AUTO, true, false));
        assertFalse(ChatApiController.shouldUseWebForTurn(query, null, SearchMode.AUTO, true, false));
        assertFalse(ChatApiController.shouldUseWebForTurn(query, anchor, SearchMode.OFF, true, false));
        assertFalse(ChatApiController.shouldUseWebForTurn(query, anchor, SearchMode.AUTO, false, false));
        assertFalse(ChatApiController.shouldUseWebForTurn("추가 검색 없이 " + query, anchor,
                SearchMode.AUTO, true, false));
        assertFalse(ChatApiController.shouldUseWebForTurn(query + " 검색은 하지 마.", anchor,
                SearchMode.AUTO, true, false));
        assertFalse(ChatApiController.shouldUseWebForTurn("다른 주제로, " + query, anchor,
                SearchMode.AUTO, true, false));
    }

    // ===== follow-up detection =====

    @Test
    void relationshipFollowUpThroughGenericComparisonUsesLastScopedSubject() {
        String query = "인물 간 관계를 설명해줘.";
        var history = mock(ChatHistoryService.class);
        when(history.getRecentHistoryWindow(eq(19L), anyInt())).thenReturn(Optional.of(List.of(
                new ChatHistoryService.RecentHistoryTurn(1L, "user", "원신에 베스나가 뭐냐.", 0),
                new ChatHistoryService.RecentHistoryTurn(2L, "user", "다른 캐릭터와의 차이를 비교해줘.", 2))));
        var controller = controller(history);
        String anchor = controller.resolveTurnPrefetchAnchorSubject(session(19L), query, true);
        assertEquals("원신 베스나", anchor);
        assertEquals("원신 베스나 " + query, ChatApiController.anchoredPrefetchQuery(query, anchor));
        assertTrue(ChatApiController.shouldUseWebForTurn(query, anchor, SearchMode.AUTO, true, false));
        assertFalse(ChatApiController.shouldUseWebForTurn(query, null, SearchMode.AUTO, true, false));
        assertFalse(ChatApiController.shouldUseWebForTurn(query, anchor, SearchMode.OFF, true, false));
        assertFalse(ChatApiController.shouldUseWebForTurn(query, anchor, SearchMode.AUTO, false, false));
        assertFalse(ChatApiController.mayRecoverFollowUpSearch(query, SearchMode.AUTO, true, false));
        assertFalse(ChatApiController.shouldUseWebForTurn("검색하지 말고 " + query, anchor,
                SearchMode.AUTO, true, false));
        assertFalse(ChatApiController.shouldUseWebForTurn("다른 주제로, " + query, anchor,
                SearchMode.AUTO, true, false));
        assertFalse(anchor.equals(controller.resolveTurnPrefetchAnchorSubject(session(19L), query, false)));
        String scopedRewrite = "site:genshin.hoyoverse.com Vesna relationships";
        assertEquals(scopedRewrite, ChatApiController.effectiveSupplierRequestedQuery(
                query, scopedRewrite, anchor, ChatApiController.anchoredPrefetchQuery(query, anchor)));
    }

    @Test
    void relationshipRecoveryAlsoRecognizesTechnicalContext() {
        assertTrue(ChatApiController.shouldUseWebForTurn("모듈 간 의존성을 분석해줘.", "Gradle",
                SearchMode.AUTO, true, false));
        assertTrue(ChatApiController.shouldUseWebForTurn("Explain the relationship between these modules.", "Gradle",
                SearchMode.AUTO, true, false));
    }

    @Test
    void bareFollowUpIsDetectedAsNonAnchored() {
        assertTrue(ChatApiController.isNonAnchoredFollowUpQuery("조화가 좋은 캐릭터는 누구냐?", null));
        assertTrue(ChatApiController.isNonAnchoredFollowUpQuery("트랜잭션 전파는?", null));
    }

    @Test
    void scopedOrEntityCarryingQuestionsStayIndependent() {
        assertFalse(ChatApiController.isNonAnchoredFollowUpQuery("원신에서 조화 캐릭터는 누구냐?", null));
        assertFalse(ChatApiController.isNonAnchoredFollowUpQuery("스프링에서 트랜잭션 전파는?", null));
        assertFalse(ChatApiController.isNonAnchoredFollowUpQuery("\"Spring Security\"가 뭐야?", null));
        assertFalse(ChatApiController.isNonAnchoredFollowUpQuery("JPA 영속성 컨텍스트가 뭐야?", null));
        assertFalse(ChatApiController.isNonAnchoredFollowUpQuery(null, null));
        assertFalse(ChatApiController.isNonAnchoredFollowUpQuery("   ", null));
    }

    // ===== anchor resolution from session history =====

    @Test
    void turnTwoFollowUpResolvesPriorTurnTopic() {
        var history = mock(ChatHistoryService.class);
        when(history.getRecentHistoryWindow(eq(7L), anyInt())).thenReturn(Optional.of(List.of(
                new ChatHistoryService.RecentHistoryTurn(1L, "user", "원신에서 조화가 좋은 캐릭터는 누구냐?", 0),
                new ChatHistoryService.RecentHistoryTurn(2L, "assistant", "원신의 조화 캐릭터는 여행자 등이 있습니다.", 1),
                new ChatHistoryService.RecentHistoryTurn(3L, "user", "조화가 좋은 캐릭터는 누구냐?", 2))));
        var controller = controller(history);
        var session = session(7L);

        String anchor = controller.resolveTurnPrefetchAnchorSubject(session, "조화가 좋은 캐릭터는 누구냐?", false);

        // the current-turn echo is skipped; the Turn-1 scope survives as the anchor
        assertEquals("원신", anchor);
        String anchored = ChatApiController.anchoredPrefetchQuery("조화가 좋은 캐릭터는 누구냐?", anchor);
        assertEquals("원신 조화가 좋은 캐릭터는 누구냐?", anchored);
    }

    @Test
    void prefetchResolvesAliasUsingOnlyItsOwnSession() {
        var history = mock(ChatHistoryService.class);
        when(history.getRecentHistoryWindow(eq(7L), anyInt())).thenReturn(Optional.of(List.of(
                new ChatHistoryService.RecentHistoryTurn(1L, "user", "이 대화에서는 네리아를 V라고 부를게.", 0))));
        var controller = controller(history);
        String query = "V 조합은?";
        String anchor = controller.resolveTurnPrefetchAnchorSubject(session(7L), query, false);
        assertEquals("네리아", anchor);
        assertEquals("네리아 조합은?", ChatApiController.anchoredPrefetchQuery(query, anchor));
        assertNull(controller.resolveTurnPrefetchAnchorSubject(session(8L), query, false));
        assertFalse(ChatApiController.shouldUseWebForTurn("이 대화에서는 네리아를 V라고 부를게.",
                null, SearchMode.AUTO, true, true));
        assertFalse(ChatApiController.shouldUseWebForTurn(query, null, SearchMode.AUTO, true, true));
        assertTrue(ChatApiController.shouldUseWebForTurn(query, anchor, SearchMode.AUTO, true, true));
    }

    @Test
    void anchorSkipsRecallSentinelAndMetaTurns() {
        var history = mock(ChatHistoryService.class);
        when(history.getRecentHistoryWindow(eq(9L), anyInt())).thenReturn(Optional.of(List.of(
                new ChatHistoryService.RecentHistoryTurn(1L, "user", "원신에서 조화 캐릭터 추천해줘", 0),
                new ChatHistoryService.RecentHistoryTurn(2L, "assistant", OutputSanitizer.MISSING_BODY_NOTICE, 1),
                new ChatHistoryService.RecentHistoryTurn(3L, "system", "?MODEL?local-model", 2),
                new ChatHistoryService.RecentHistoryTurn(4L, "user", OutputSanitizer.MISSING_BODY_NOTICE, 3),
                new ChatHistoryService.RecentHistoryTurn(5L, "user", "방금 뭐라고 했지?", 4))));
        var controller = controller(history);

        String anchor = controller.resolveTurnPrefetchAnchorSubject(session(9L), "조합 추천해줘", false);

        // blank/failure sentinel, meta prefix, assistant and recall turns are all skipped
        assertEquals("원신", anchor);
    }

    @Test
    void freshSessionYieldsNoAnchor() {
        var history = mock(ChatHistoryService.class);
        when(history.getRecentHistoryWindow(anyLong(), anyInt())).thenReturn(Optional.of(List.of(
                new ChatHistoryService.RecentHistoryTurn(1L, "user", "트랜잭션 전파는?", 0))));
        var controller = controller(history);

        // Turn-1 style: only the current message exists (echo) -> no carry, raw query stays
        assertNull(controller.resolveTurnPrefetchAnchorSubject(session(8L), "트랜잭션 전파는?", false));

        when(history.getRecentHistoryWindow(anyLong(), anyInt())).thenReturn(Optional.empty());
        assertNull(controller.resolveTurnPrefetchAnchorSubject(session(8L), "트랜잭션 전파는?", false));
    }

    // ===== prefetch query + supplier identity contract =====

    @ParameterizedTest
    @EnumSource(value = SearchMode.class, names = {"AUTO", "FORCE_LIGHT"})
    void bareIdentityPlanUsesExistingDiscoveryForUnscopedWeb(SearchMode searchMode) {
        var request = ChatRequestDto.builder().message("Rovexa가 뭐냐?").searchMode(searchMode).build();
        request.setUseWebSearch(true);
        var orchestrator = new WorkflowOrchestrator(mock(PlanHintApplier.class));
        org.springframework.test.util.ReflectionTestUtils.setField(orchestrator, "enabled", true);
        var defaultContext = GuardContext.defaultContext();
        boolean preferred = ChatApiController.prefersAutomaticIdentityPlan(
                request, AnswerMode.ALL_ROUNDER, false, null, null);
        assertTrue(preferred);
        assertEquals("safe_autorun.v1", orchestrator.ensurePlanSelected(
                defaultContext, AnswerMode.ALL_ROUNDER, QueryDomain.GENERAL, request.getMessage(), false, preferred));
        assertEquals("safe_autorun.v1", orchestrator.ensurePlanSelected(
                defaultContext, AnswerMode.ALL_ROUNDER, QueryDomain.GENERAL, request.getMessage(), false));

        var explicit = GuardContext.defaultContext();
        explicit.setPlanId("S1");
        assertEquals("S1", orchestrator.ensurePlanSelected(
                explicit, AnswerMode.ALL_ROUNDER, QueryDomain.GENERAL, request.getMessage(), false, true));
        var highRisk = GuardContext.defaultContext();
        highRisk.setHighRiskQuery(true);
        assertEquals("safe", orchestrator.ensurePlanSelected(
                highRisk, AnswerMode.ALL_ROUNDER, QueryDomain.GENERAL, request.getMessage(), false, true));
        assertFalse(ChatApiController.prefersAutomaticIdentityPlan(request, AnswerMode.FACT, false, null, null));
        assertFalse(ChatApiController.prefersAutomaticIdentityPlan(request, AnswerMode.ALL_ROUNDER, true, null, null));
        assertFalse(ChatApiController.prefersAutomaticIdentityPlan(request, AnswerMode.ALL_ROUNDER, false, "S1", null));
        assertFalse(ChatApiController.prefersAutomaticIdentityPlan(request, AnswerMode.ALL_ROUNDER, false, null, "strict"));
        request.setImageBase64("fixture");
        assertFalse(ChatApiController.prefersAutomaticIdentityPlan(request, AnswerMode.ALL_ROUNDER, false, null, null));
        request.setImageBase64(null);
        request.setSearchScopes(List.of("documents"));
        assertFalse(ChatApiController.prefersAutomaticIdentityPlan(request, AnswerMode.ALL_ROUNDER, false, null, null));
        request.setSearchScopes(List.of("web"));
        assertTrue(ChatApiController.prefersAutomaticIdentityPlan(request, AnswerMode.ALL_ROUNDER, false, null, null));

        request.setOfficialSourcesOnly(true);
        assertFalse(ChatApiController.prefersAutomaticIdentityPlan(request, AnswerMode.ALL_ROUNDER, false, null, null));
        request.setOfficialSourcesOnly(false);
        request.setUseVerification(true);
        assertFalse(ChatApiController.prefersAutomaticIdentityPlan(request, AnswerMode.ALL_ROUNDER, false, null, null));
        request.setUseVerification(false);
        request.setSearchMode(SearchMode.OFF);
        assertFalse(ChatApiController.prefersAutomaticIdentityPlan(request, AnswerMode.ALL_ROUNDER, false, null, null));
        request.setSearchMode(SearchMode.FORCE_DEEP);
        assertFalse(ChatApiController.prefersAutomaticIdentityPlan(request, AnswerMode.ALL_ROUNDER, false, null, null));
        request.setSearchMode(searchMode);
        request.setRagAnswerPolicy("evidence_only");
        assertFalse(ChatApiController.prefersAutomaticIdentityPlan(request, AnswerMode.ALL_ROUNDER, false, null, null));
        request.setRagAnswerPolicy(null);
        for (String excluded : List.of("항암치료가 뭐냐?", "형량이 뭐야?", "수익률이 뭐야?",
                "일본어로 Rovexa가 뭐냐?", "첨부문서가 뭐야?")) {
            request.setMessage(excluded);
            assertFalse(ChatApiController.prefersAutomaticIdentityPlan(request, AnswerMode.ALL_ROUNDER, false, null, null),
                    excluded);
        }
    }

    @Test
    void bareIdentityLookupRemovesKoreanQuestionFormWithoutChangingScopeOrHistory() {
        assertEquals("Rovexa 소개", ChatApiController.providerSearchQuery("Rovexa가 뭐냐?"));
        assertEquals("헤비 소개", ChatApiController.providerSearchQuery("헤비가 누구야？"));
        assertEquals("일본어로 Rovexa가 뭐냐?", ChatApiController.providerSearchQuery("일본어로 Rovexa가 뭐냐?"));
        assertEquals("그게 뭐야?", ChatApiController.providerSearchQuery("그게 뭐야?"));
        assertEquals("Rovexa가 무슨 뜻이야?", ChatApiController.providerSearchQuery("Rovexa가 무슨 뜻이야?"));
        for (String local : List.of("대화가 뭐야?", "이름이 뭐야?", "설정이 뭐야?")) {
            assertEquals(local, ChatApiController.providerSearchQuery(local));
        }
    }

    @Test
    void bareIdentityAdmitsAutoWithoutAsciiQuestionMarkAndRespectsWebOff() {
        for (String query : List.of("Rovexa가 뭐냐", "Rovexa가 뭐냐？")) {
            assertTrue(ChatApiController.shouldUseWebForSearchMode(query, SearchMode.AUTO, true, true, null, 3));
            assertFalse(ChatApiController.shouldUseWebForSearchMode(query, SearchMode.AUTO, false, true, null, 3));
            assertFalse(ChatApiController.shouldUseWebForSearchMode(query, SearchMode.OFF, true, true, null, 3));
        }
    }

    @Test
    void namedOrganizationDefinitionsPreserveTheSubjectInAutoSearch() {
        for (String query : List.of("그런데 더그림 엔터테인먼트가 뭐냐", "그런데 더그림 엔터테인먼트가 뭐냐?",
                "푸른별 프로덕션은 어떤 회사야", "푸른별 프로덕션은 무슨 회사야？")) {
            String subject = query.contains("엔터테인먼트") ? "더그림 엔터테인먼트" : "푸른별 프로덕션";
            assertEquals(subject + " 소개", ChatApiController.providerSearchQuery(query));
            assertTrue(ChatApiController.shouldUseWebForSearchMode(query, SearchMode.AUTO, true, true, null, 3));
            assertFalse(ChatApiController.shouldUseWebForSearchMode(query, SearchMode.OFF, true, true, null, 3));
            assertFalse(ChatApiController.shouldUseWebForSearchMode(query, SearchMode.AUTO, false, true, null, 3));
        }
        for (String query : List.of("그런데 그게 뭐야", "아까 말한 스튜디오가 뭐야", "우리 회사가 뭐냐",
                "내가 만든 스튜디오가 뭐냐", "우리가 준비한 프로덕션이 뭐야", "이전 스튜디오가 어떤 회사야",
                "새로 만든 스튜디오가 뭐냐", "우리팀 스튜디오가 뭐야", "추천받은 스튜디오가 뭐야",
                "검색하지 말고 더그림 엔터테인먼트가 뭐냐",
                "‘더그림 엔터테인먼트가 뭐냐’", "2+2")) {
            assertEquals(query, ChatApiController.providerSearchQuery(query));
        }
    }

    @Test
    void anchoredPrefetchIdentityIsReusedWhenRewriteStaysBare() {
        String raw = "트랜잭션 전파는?";
        String anchored = ChatApiController.anchoredPrefetchQuery(raw, "Spring");
        String prefetchProvider = ChatApiController.providerSearchQuery(anchored);

        // supplier sees q == raw (workflow passed the bare follow-up): re-anchored
        String requested = ChatApiController.effectiveSupplierRequestedQuery(raw, raw, "Spring", anchored);

        assertEquals(anchored, requested);
        assertTrue(ChatApiController.prefetchQueryIdentityMatches(
                prefetchProvider, ChatApiController.providerSearchQuery(requested)),
                "anchored prefetch identity must match the re-anchored supplier request");
    }

    @Test
    void bareRequestedQueryWouldBreakIdentityWithoutReAnchor() {
        String raw = "트랜잭션 전파는?";
        String prefetchProvider = ChatApiController.providerSearchQuery("Spring " + raw);

        // documents the defect: a bare follow-up request can never match the
        // anchored prefetch identity, so it must be re-anchored, not re-searched
        assertFalse(ChatApiController.prefetchQueryIdentityMatches(
                prefetchProvider, ChatApiController.providerSearchQuery(raw)));
    }

    @Test
    void workflowRewriteIsNotClobberedByReAnchor() {
        String raw = "트랜잭션 전파는?";
        String anchored = "Spring " + raw;

        // the workflow supplied its own anchored rewrite: keep it verbatim
        String requested = ChatApiController.effectiveSupplierRequestedQuery(
                raw, "Spring 트랜잭션 전파 옵션", "Spring", anchored);

        assertEquals("Spring 트랜잭션 전파 옵션", requested);
    }

    @Test
    void independentTurnKeepsRawIdentityPath() {
        String raw = "JPA 영속성 컨텍스트가 뭐야?";

        String requested = ChatApiController.effectiveSupplierRequestedQuery(raw, raw, null, raw);

        assertEquals(raw, requested);
        assertTrue(ChatApiController.prefetchQueryIdentityMatches(
                ChatApiController.providerSearchQuery(raw),
                ChatApiController.providerSearchQuery(requested)));
    }

    @Test
    void koreanParticlesAreStrippedFromTopicTokens() {
        assertEquals("원신", ChatApiController.stripKoreanParticleSuffix("원신에서"));
        assertEquals("조화", ChatApiController.stripKoreanParticleSuffix("조화가"));
        assertEquals("트랜잭션", ChatApiController.stripKoreanParticleSuffix("트랜잭션이"));
        // 1-char stems are not produced (시계 -> 시 방지)
        assertEquals("시계", ChatApiController.stripKoreanParticleSuffix("시계"));
    }

    private static ChatSession session(long id) {
        var session = new ChatSession("multi-turn", "guest-key", "ANON");
        session.setId(id);
        return session;
    }

    private static ChatApiController controller(ChatHistoryService history) {
        var settings = mock(SettingsService.class);
        when(settings.getAllSettings()).thenReturn(Map.of());
        return new ChatApiController(history, null, null, settings, null,
                null, null, null, null, null, null, null, null, null, null, null,
                new ObjectMapper(), null, null, mock(ClientOwnerKeyResolver.class));
    }
}
