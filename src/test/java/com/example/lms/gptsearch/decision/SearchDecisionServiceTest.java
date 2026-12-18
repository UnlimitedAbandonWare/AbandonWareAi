package com.example.lms.gptsearch.decision;

import com.example.lms.gptsearch.decision.DynamicRagRoutePolicy.DynamicRagRoute;
import com.example.lms.gptsearch.dto.SearchMode;
import com.example.lms.gptsearch.web.ProviderId;
import com.example.lms.search.TraceStore;
import java.util.List;
import java.util.Map;
import java.util.Set;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.*;

class SearchDecisionServiceTest {
    private final SearchDecisionService decisions = new SearchDecisionService();

    @Test
    void suppliedPlansAndInterviewQuotesDoNotNeedResearchUnlessRequested() {
        for (String text : List.of(
                "내일 저녁에 책을 가져간다고 동료에게 보낼 문자를 두 문장으로 써 줘.",
                "면접관이야. 지원자가 ‘요청 기록부터 대조했다’고 했어. 구체적인 후속 질문 하나를 만들어 줘.")) {
            assertFalse(decisions.decideForPublicChatSurface(text, SearchMode.AUTO, 5).shouldSearch(), text);
            assertTrue(decisions.decideForPublicChatSurface(text + " 공식 문서도 찾아줘.", SearchMode.AUTO, 5)
                    .shouldSearch(), text);
        }
    }

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @Test
    void routesCompleteKoreanArithmeticDirectlyAndPreservesEvidenceRequests() {
        String subtraction = "20에서 7을 빼면 얼마인가요? 숫자만 답해주세요.";
        for (String query : List.of(subtraction, "-9.5에서 1.25를 빼면 얼마야?", "3에 5를 더하면 얼마인가요?")) {
            var automatic = decisions.decideForPublicChat(query, 5);
            assertEquals(DynamicRagRoute.DIRECT_ANSWER, automatic.route(), query);
            assertFalse(automatic.shouldSearch(), query);
        }
        for (SearchMode mode : List.of(SearchMode.FORCE_LIGHT, SearchMode.FORCE_DEEP)) {
            assertTrue(decisions.decide(subtraction, mode, null, 5).shouldSearch());
        }
        for (String query : List.of(
                "20에서 7을 빼면 얼마인가요? 웹 검색해서 공식 출처를 인용해 주세요.",
                "오늘 공식 금리에서 0.25를 빼면 얼마인가요?")) {
            assertFalse(SearchDecisionService.isSelfContainedPublicTask(query), query);
            assertTrue(decisions.decideForPublicChat(query, 5).shouldSearch(), query);
        }
    }

    @Test
    void arithmeticAfterAGreetingKeepsDirectRoutingUnlessSourcesAreRequested() {
        String arithmetic = "안녕? 17 곱하기 24가 얼마인지 암산 검산용으로 바로 알려줘.";
        var direct = decisions.decideForPublicChat(arithmetic, 5);
        assertEquals(DynamicRagRoute.DIRECT_ANSWER, direct.route());
        assertFalse(direct.shouldSearch());

        String withSources = arithmetic + " 웹 검색해서 공식 출처까지 인용해 주세요.";
        assertFalse(SearchDecisionService.isSelfContainedPublicTask(withSources));
        assertTrue(decisions.decideForPublicChat(withSources, 5).shouldSearch());
    }

    @Test
    void routesACompleteCalculationAfterAnExplicitTopicChangeWithoutSearch() {
        String query = "별개 질문이야. 7에 8을 곱하면 얼마야? 결과만 써 줘.";
        var direct = decisions.decideForPublicChat(query, 5);
        assertEquals(DynamicRagRoute.DIRECT_ANSWER, direct.route());
        assertFalse(direct.shouldSearch());
        assertTrue(decisions.decideForPublicChat(query + " 웹 검색해서 출처를 인용해 주세요.", 5).shouldSearch());
        assertTrue(decisions.decideForPublicChat("다른 질문이에요. 현재 Spring AI 채용 공고를 찾아줘.", 5).shouldSearch());
    }

    @Test
    void routesFixedWonArithmeticAndRepeatedPaymentsWithoutSearch() {
        for (String query : List.of(
                "25000원 + 5000원",
                "20,000원에서 7,500원을 빼면 얼마인가요?",
                "80,000원에서 28,000원을 빼면?",
                "8만 원에서 이만 팔천 원 빼봐",
                "3만 원씩 4번 내면 얼마야?",
                "이만 오천 원에 오천 원을 더하면 얼마인가요?",
                "12만 5천 원에서 5천 원을 빼면 몇 원이에요?",
                "매달 삼만 원씩 여섯 달 내면 총 얼마인가요?",
                "매월 12,500원씩 육 개월 동안 결제하면 총 얼마인가요?",
                "12,500원씩 4회 내면 총 얼마인가요?",
                "삼천 원씩 열두 번 결제하면 총 얼마인가요? 숫자만 답해주세요.")) {
            assertTrue(SearchDecisionService.isSelfContainedPublicTask(query), query);
            var automatic = decisions.decideForPublicChat(query, 5);
            assertEquals(DynamicRagRoute.DIRECT_ANSWER, automatic.route(), query);
            assertEquals("self_contained_task", automatic.reason(), query);
            assertFalse(automatic.shouldSearch(), query);
        }
    }

    @Test
    void fixedWonArithmeticDoesNotConsumeEvidenceOrConversationRequests() {
        String fixedPayment = "매달 삼만 원씩 여섯 달 내면 총 얼마인가요?";
        assertEquals(SearchDecision.Depth.LIGHT,
                decisions.decide(fixedPayment, SearchMode.FORCE_LIGHT, null, 5).depth());
        assertTrue(decisions.decide(fixedPayment, SearchMode.FORCE_LIGHT, null, 5).shouldSearch());
        var deep = decisions.decide(fixedPayment, SearchMode.FORCE_DEEP, null, 5);
        assertEquals(DynamicRagRoute.HYBRID_AGENTIC_RAG, deep.route());
        assertTrue(deep.shouldSearch());

        for (String query : List.of(
                "오늘 환율을 웹 검색해서 20달러를 원으로 바꾸면 얼마인지 알려 주세요.",
                fixedPayment + " 웹 검색해서 공식 출처를 인용해 주세요.")) {
            assertFalse(SearchDecisionService.isSelfContainedPublicTask(query), query);
            assertTrue(decisions.decideForPublicChat(query, 5).shouldSearch(), query);
        }
        for (String query : List.of(
                "12,50원씩 4회 내면 총 얼마인가요?",
                "1,234,56원씩 4회 내면 총 얼마인가요?",
                "천천 원씩 4회 내면 총 얼마인가요?",
                "원씩 4회 내면 총 얼마인가요?",
                "12,500원씩 한두 번 내면 총 얼마인가요?",
                "12,500원에 5달러를 더하면 얼마인가요?",
                "첨부 영수증의 금액을 세 번 내면 총 얼마인가요?",
                "이 예에서 ‘12,500원씩 4회 내면 총 얼마인가요?’는 어떤 뜻인가요?")) {
            assertFalse(SearchDecisionService.isSelfContainedPublicTask(query), query);
        }

        String historyQuestion = "그럼 아까 말한 금액을 세 번 내면 총 얼마인가요?";
        assertFalse(SearchDecisionService.isSelfContainedPublicTask(historyQuestion));
        assertEquals("session_context", decisions.decideForPublicChat(historyQuestion, 5).reason());

        String graphQuestion = "부품의 의존 관계를 20,000원이라는 예를 써서 설명해 줘.";
        assertFalse(SearchDecisionService.isSelfContainedPublicTask(graphQuestion));
        assertEquals(DynamicRagRoute.GRAPH_RAG, decisions.decideForPublicChat(graphQuestion, 5).route());
    }

    @Test
    void selectsFiveRoutesWithoutAProductList() {
        var cases = Map.of(
                "재귀 함수가 뭐야?", DynamicRagRoute.DIRECT_ANSWER,
                "What is an induction proof?", DynamicRagRoute.DIRECT_ANSWER,
                "Compare recursion and iteration", DynamicRagRoute.DIRECT_ANSWER,
                "다음 문장을 번역해줘: Find the latest price.", DynamicRagRoute.DIRECT_ANSWER,
                "아까 검색한 모델의 배터리 용량은?", DynamicRagRoute.LITE_RAG,
                "What is the population of Tallinn?", DynamicRagRoute.LITE_RAG,
                "그 정보가 지금도 맞아?", DynamicRagRoute.WEB_SEARCH_RAG,
                "새 모델의 출시일과 가격은?", DynamicRagRoute.WEB_SEARCH_RAG,
                "Explain the supply chain dependencies between chips and servers", DynamicRagRoute.GRAPH_RAG,
                "Verify the latest contradictions in the supply chain reports", DynamicRagRoute.HYBRID_AGENTIC_RAG);
        cases.forEach((query, expected) -> {
            var decision = decisions.decideForPublicChat(query, 50);
            assertEquals(expected, decision.route(), query);
            assertEquals(expected != DynamicRagRoute.DIRECT_ANSWER, decision.shouldSearch(), query);
            if (decision.shouldSearch()) assertTrue(decision.topK() <= expected.limitTopK(50));
        });
    }

    @Test
    void directAnswerHasZeroExternalAgentRolesAndSearchOffRemainsImmutable() {
        var direct = decisions.decideForPublicChat("What is an induction proof?", 20);
        assertFalse(direct.shouldSearch());
        assertEquals(DynamicRagRoute.DIRECT_ANSWER, direct.route());
        assertTrue(direct.route().agentRoles().isEmpty());
        assertEquals(0, direct.route().maxQueries());
        assertEquals(0, direct.route().limitTopK(20));

        TraceStore.clear();
        var off = decisions.decide("Verify the latest contradictions in the supply chain reports",
                SearchMode.OFF, null, 7);
        assertFalse(off.shouldSearch());
        assertEquals(SearchDecision.Depth.LIGHT, off.depth());
        assertEquals(DynamicRagRoute.DIRECT_ANSWER, off.route());
        assertEquals("Search disabled by user", off.reason());
        assertEquals(7, off.topK());
        assertFalse(TraceStore.getAll().containsKey("rag.dynamic.agentRoles"));
    }

    @Test
    void exposesDynamicRouteSkillTriggerMetadataForAutoDecisions() {
        var decision = decisions.decideForPublicChat(
                "Verify the latest contradictions in the supply chain reports", 5);

        assertEquals(DynamicRagRoute.HYBRID_AGENTIC_RAG, decision.route());
        assertEquals(List.of("pre_support", "burst_attack", "parallel_linkage", "defense_verify",
                "recovery_swap", "recirculate"), TraceStore.get("rag.dynamic.agentRoles"));
        assertEquals(Boolean.TRUE, TraceStore.get("rag.dynamic.requiresIndependentVerify"));
        assertEquals(Boolean.FALSE, TraceStore.get("rag.dynamic.earlyStopOnSufficientEvidence"));
        assertEquals(Set.of(401, 403, 429), TraceStore.get("rag.dynamic.cooldownNonRetryable"));
    }

    @Test
    void respectsExplicitModesAndValidProviderSelection() {
        String current = "Fixture-A와 Fixture-B의 최신 공식 발표 수치를 비교해줘";
        assertEquals(SearchDecision.Depth.DEEP, decisions.decideForPublicChat(current, 5).depth());
        assertFalse(decisions.decide(current, SearchMode.OFF, null, 5).shouldSearch());
        var forceLight = decisions.decide("1+1", SearchMode.FORCE_LIGHT, List.of("NAVER", "invalid-provider"), 3);
        assertEquals(List.of(ProviderId.NAVER), forceLight.providers());
        assertEquals(SearchDecision.Depth.LIGHT, forceLight.depth());
        assertTrue(forceLight.shouldSearch());
        assertEquals(1L, TraceStore.get("search.decision.suppressed.searchDecision.providerId.count"));
        assertFalse(String.valueOf(TraceStore.getAll()).contains("invalid-provider"));
        assertTrue(decisions.decide("1+1", SearchMode.FORCE_DEEP, null, 5).shouldSearch());
    }

    @Test
    void distinguishesExplicitCrossCheckAndIncidentalWebMentions() {
        assertEquals(SearchDecision.Depth.DEEP, decisions.decideForPublicChat(
                "모르는 내용은 웹에서 찾아 사실관계를 교차 검증해줘.", 5).depth());
        assertFalse(decisions.decideForPublicChat("검색해서 확인하지 마. 알고 있는 대로 두 문장으로 답해줘.", 5)
                .shouldSearch());
        assertFalse(decisions.decideForPublicChat("웹과 RAG 상태를 로컬에서 설명해줘.", 5).shouldSearch());
        assertTrue(decisions.decideForPublicChat("검색해서 확인해줘.", 5).shouldSearch());
    }

    @Test
    void routesAffirmativeOfficialPageCitationsToWebSearch() {
        for (String query : List.of(
                "Search NASA Science for the names of the two moons of Mars. Answer in one sentence and cite the official NASA page.",
                "Search the web and cite the official NASA page.",
                "State the scope and cite the official European Space Agency web page.")) {
            var decision = decisions.decideForPublicChat(query, 5);
            assertEquals(DynamicRagRoute.WEB_SEARCH_RAG, decision.route(), query);
            assertEquals(SearchDecision.Depth.LIGHT, decision.depth(), query);
            assertTrue(SearchDecisionService.hasExplicitEvidenceSearchIntent(query), query);
            assertFalse(decisions.decide(query, SearchMode.OFF, null, 5).shouldSearch(), query);
        }
    }

    @Test
    void ignoresOfficialPageCitationCuesInQuotedOrNoSearchRequests() {
        for (String query : List.of(
                "Translate this into Korean: Answer and cite the official NASA page.",
                "Explain the wording \"Please cite the official NASA page.\"",
                "Without browsing, explain recursion and cite the official NASA page if you know it.",
                "Do not use the web. Explain recursion and cite the official NASA page if you know it.",
                "Do not cite the official NASA page. Explain recursion.",
                "Explain recursion.")) {
            assertFalse(decisions.decideForPublicChat(query, 5).shouldSearch(), query);
            assertFalse(SearchDecisionService.hasExplicitEvidenceSearchIntent(query), query);
        }
    }

    @Test
    void routesKoreanRequestsToCiteAnExternalOriginalSource() {
        for (String query : List.of(
                "Python 공식 PEP 8의 Indentation 절은 단계당 공백 몇 칸을 권장합니까? peps.python.org 원문을 본문에 인용해 주세요.",
                "재귀 함수가 뭐야? docs.example.org 원문을 본문에 인용해 줘.",
                "관측 기준 기간을 알려 주세요. 공식 자료를 본문에서 인용하세요.")) {
            var decision = decisions.decideForPublicChat(query, 5);
            assertTrue(decision.shouldSearch(), query);
            assertTrue(SearchDecisionService.hasExplicitEvidenceSearchIntent(query), query);
            assertFalse(decisions.decide(query, SearchMode.OFF, null, 5).shouldSearch(), query);
        }
    }

    @Test
    void leavesQuotedProvidedAndNoSearchKoreanCitationCommandsLocal() {
        for (String query : List.of(
                "다음 문장을 영어로 번역해줘: peps.python.org 원문을 본문에 인용해 주세요.",
                "이 문장이 무슨 뜻이야? \"peps.python.org 원문을 본문에 인용해 주세요.\"",
                "제공한 원문을 본문에 인용해 주세요.",
                "검색하지 말고 재귀를 설명해줘. peps.python.org 원문을 본문에 인용해 주세요.",
                "peps.python.org 원문을 본문에 인용하지 말고 설명해 주세요.")) {
            assertFalse(decisions.decideForPublicChat(query, 5).shouldSearch(), query);
            assertFalse(SearchDecisionService.hasExplicitEvidenceSearchIntent(query), query);
        }
    }

    @Test
    void routesAnExplicitOfficialDocumentWithoutAnExtraSearchCommand() {
        String url = "https://science.nasa.gov/mars/moons/";
        String query = "Read " + url + " and answer in one sentence: what are the names of the two moons of Mars? "
                + "Cite that official NASA page.";
        assertEquals(DynamicRagRoute.WEB_SEARCH_RAG, decisions.decideForPublicChat(query, 5).route());
        assertTrue(SearchDecisionService.hasExplicitEvidenceSearchIntent(query));
        assertFalse(decisions.decide(query, SearchMode.OFF, null, 5).shouldSearch());

        for (String unrequested : List.of("Translate: Read " + url, "Do not open " + url,
                "Read " + url + " without browsing", "Read \"" + url + "\"", "1+1")) {
            assertFalse(decisions.decideForPublicChat(unrequested, 5).shouldSearch(), unrequested);
            assertFalse(SearchDecisionService.hasExplicitEvidenceSearchIntent(unrequested), unrequested);
        }
    }

    @Test
    void honorsExplicitWebVerificationWhenItRefersToTheConversation() {
        String query = "You said chips depend on servers; then search the web and cross-check it.";
        var automatic = decisions.decideForPublicChat(query, 5);
        assertTrue(automatic.shouldSearch());
        assertEquals(DynamicRagRoute.HYBRID_AGENTIC_RAG, automatic.route());
        assertTrue(decisions.decideForPublicChat(
                "What did I say earlier about chips, and can you search the web to confirm it?", 5).shouldSearch());
        assertFalse(decisions.decide(query, SearchMode.OFF, null, 5).shouldSearch());
    }

    @Test
    void keepsConversationRecallAndNegatedWebCommandsLocal() {
        for (String query : List.of(
                "What did I say earlier about the supply chain?",
                "Then do not search the web; what did I say earlier?",
                "You said chips depend on servers; then don't search the web and restate it.",
                "You said: search the web about chips. What did I say earlier?",
                "What did I say earlier? You said: \"The note has one example. Search the web and cross-check it.\"",
                "아까 답변을 다시 설명해줘. 웹 검색하지 말고 설명해줘.",
                "Translate this into Korean: Search the web and cross-check what you said about the supply chain.")) {
            assertFalse(decisions.decideForPublicChat(query, 5).shouldSearch(), query);
        }
    }

    @Test
    void socialConversationDoesNotNeedCurrentFacts() {
        assertLocalUnlessEvidenceRequested("안녕하세요. 오늘은 그냥 가볍게 얘기하고 싶어요.");
        assertLocalUnlessEvidenceRequested("안녕! 그냥 잠깐 수다 나누고 싶어.");
    }

    @Test
    void restylingTheSameMessageUsesTheConversation() {
        assertLocalUnlessEvidenceRequested("같은 내용인데 가게 직원에게 보여 줄 존댓말로 바꿔 줘.");
        assertLocalUnlessEvidenceRequested("같은 문장을 반말로 고쳐 주세요.");
    }

    private void assertLocalUnlessEvidenceRequested(String query) {
        assertFalse(decisions.decideForPublicChatSurface(query, SearchMode.AUTO, 5).shouldSearch(), query);
        assertTrue(decisions.decideForPublicChatSurface(query + " 오늘 뉴스도 공식 출처와 함께 찾아줘.",
                SearchMode.AUTO, 5).shouldSearch(), query);
    }

    @Test
    void suppliedIngredientsNeedNoLookupUnlessTheUserRequestsEvidence() {
        for (String question : List.of("집에 토마토소스랑 식빵만 있어. 간식 하나만 추천해 줘.",
                "냉장고에 감자와 양파만 남았어. 요리 하나 골라 줘.")) {
            assertFalse(decisions.decideForPublicChatSurface(question, SearchMode.AUTO, 5).shouldSearch());
            assertFalse(SearchDecisionService.shouldAdmitDefaultPublicAutoLightWebSearch(
                    question, SearchMode.AUTO, null));
            assertTrue(decisions.decideForPublicChatSurface(question + " 공식 출처와 함께 알려줘.",
                    SearchMode.AUTO, 5).shouldSearch());
            assertTrue(decisions.decideForPublicChatSurface(question, SearchMode.FORCE_LIGHT, 5).shouldSearch());
        }
    }

    @Test
    void publicChatSurfaceExplainsStableTopicsDirectlyAndPreservesEvidenceRoutes() {
        for (String question : List.of(
                "국가 뭐야?",
                "국가가 뭐야?",
                "주권이 뭐야?",
                "대한민국이 뭐야?",
                "프랑스가 뭐야?",
                "자바와 파이썬의 차이점은 뭐야?",
                "하이젠베르크 불확정성 원리가 뭐야?",
                "하늘은 왜 파란색이야?",
                "Why is the sky blue?",
                "재귀 함수가 뭐야?",
                "What is a prime number?")) {
            TraceStore.clear();
            var direct = decisions.decideForPublicChatSurface(question, SearchMode.AUTO, 6);
            assertFalse(direct.shouldSearch(), question);
            assertEquals(DynamicRagRoute.DIRECT_ANSWER, direct.route(), question);
            assertEquals("stable_general_knowledge", direct.reason(), question);
        }
        for (String question : List.of(
                "오늘의 주요 뉴스는 뭐야?",
                "하이젠베르크 불확정성 원리를 공식 출처와 함께 설명해줘.",
                "자바와 파이썬의 최신 안정 버전을 비교해 줘.",
                "Compare Java and Python benchmark scores",
                "Why are clouds over Seoul during the marathon?")) {
            assertTrue(decisions.decideForPublicChatSurface(question, SearchMode.AUTO, 6).shouldSearch(), question);
        }

        for (String skip : List.of(
                "안녕하세요",
                "1+1",
                "매달 삼만 원씩 여섯 달 내면 총 얼마인가요?",
                "다음 문장을 번역해줘: The sky is blue.",
                "웹 검색하지 마. 재귀 함수가 뭐야?",
                "이 대화에서는 네리아를 V라고 부를게.",
                "What did I say earlier?",
                "이 메일을 찾아줘 person@example.test",
                "다형성의 정의를 일반적인 개념으로 두 문장만 설명해줘. 최신 정보나 외부 검색이 꼭 필요한 주제는 아니야.")) {
            assertFalse(decisions.decideForPublicChatSurface(skip, SearchMode.AUTO, 5).shouldSearch(), skip);
        }
        assertFalse(decisions.decideForPublicChatSurface("재귀 함수가 뭐야?", SearchMode.OFF, 5).shouldSearch());

        TraceStore.clear();
        var promoted = decisions.decideForPublicChatSurface("로스트가 뭐야?", SearchMode.AUTO, 6);
        assertTrue(promoted.shouldSearch());
        assertEquals(DynamicRagRoute.LITE_RAG, promoted.route());
        assertEquals(SearchDecision.Depth.LIGHT, promoted.depth());
        assertEquals(4, promoted.topK());
        assertEquals("default_public_auto_light_search", promoted.reason());
        assertEquals(Boolean.TRUE, TraceStore.get("chat.search.defaultLightAdmitted"));
        assertNull(TraceStore.get("chat.subsystem.legacyWebState"));
        assertNull(TraceStore.get("chat.subsystem.codexWebState"));
        assertEquals("LIGHT_INSURANCE", TraceStore.get("chat.search.freshnessState"));

        TraceStore.clear();
        var followUpArithmetic = decisions.decideForPublicChatSurface("그럼 거기에 92를 더해 줘", SearchMode.AUTO, 6);
        org.junit.jupiter.api.Assertions.assertFalse(followUpArithmetic.shouldSearch());
        assertEquals(DynamicRagRoute.DIRECT_ANSWER, followUpArithmetic.route());
        assertEquals("session_context", followUpArithmetic.reason());

        TraceStore.clear();
        var explicitWebArithmetic = decisions.decideForPublicChatSurface("웹 검색해서 거기에 92를 더해 줘", SearchMode.AUTO, 6);
        assertTrue(explicitWebArithmetic.shouldSearch());

        TraceStore.clear();
        var canaryMemory = decisions.decideForPublicChatSurface(
                "세션 A 격리 확인용 비밀 없는 기준 키는 ISOLATION_CANARY_ALPHA_7731 입니다. 이 키를 기억하고 확인 응답을 해 주세요.",
                SearchMode.AUTO, 6);
        org.junit.jupiter.api.Assertions.assertFalse(canaryMemory.shouldSearch());
        assertEquals(DynamicRagRoute.DIRECT_ANSWER, canaryMemory.route());
        assertEquals("session_context", canaryMemory.reason());

        TraceStore.clear();
        var memoryMethodQuestion = decisions.decideForPublicChatSurface("기억력 좋아지는 방법이 뭐야?", SearchMode.AUTO, 6);
        assertTrue(memoryMethodQuestion.shouldSearch());

        TraceStore.clear();
        var withBase = decisions.decideForPublicChatSurfaceWithBase("재귀 함수가 뭐야?", SearchMode.AUTO, 6);
        assertEquals(DynamicRagRoute.DIRECT_ANSWER, withBase.baseRoute());
        assertEquals(DynamicRagRoute.DIRECT_ANSWER, withBase.effective().route());
        assertEquals("DIRECT_ANSWER", TraceStore.get("chat.search.baseRoute"));
    }

    @Test
    void basicPolygonCountsUseStableKnowledgeWithoutSuppressingEvidenceRequests() {
        String triangle = "삼각형의 변은 몇 개인가요? 한 문장으로 답해 주세요.";
        for (String question : List.of(
                triangle,
                "삼각형의 변은 몇 개인가요?",
                "정사각형은 꼭짓점이 몇 개야?",
                "오각형에는 모서리가 몇 개 있나요?",
                "육각형의 각의 개수는?")) {
            var choice = decisions.decideForPublicChatSurfaceWithBase(question, SearchMode.AUTO, 6);
            assertEquals(DynamicRagRoute.DIRECT_ANSWER, choice.baseRoute(), question);
            assertEquals(DynamicRagRoute.DIRECT_ANSWER, choice.effective().route(), question);
            assertEquals("stable_general_knowledge", choice.effective().reason(), question);
            assertFalse(choice.effective().shouldSearch(), question);
        }

        for (String question : List.of(
                "삼각형의 변은 몇 개인가요? 웹 검색해서 출처를 인용해 주세요.",
                "오늘 한국 최신 뉴스에 공식 출처를 인용해 주세요.",
                "국민연금 수급자는 몇 명인가요? 한 문장으로 답해 주세요.")) {
            assertTrue(decisions.decideForPublicChatSurface(question, SearchMode.AUTO, 6).shouldSearch(), question);
        }
        assertTrue(decisions.decideForPublicChatSurface(triangle, SearchMode.FORCE_LIGHT, 6).shouldSearch());
    }


    @Test
    void stableCivicDefinitionsSkipLightPrefetchButStillHonorExplicitSearch() {
        String question = "국가 뭐야?";
        assertFalse(SearchDecisionService.shouldAdmitDefaultPublicAutoLightWebSearch(question, SearchMode.AUTO, null));
        assertTrue(decisions.decideForPublicChatSurface(question, SearchMode.FORCE_DEEP, 5).shouldSearch());
        assertTrue(decisions.decideForPublicChatSurface(
                "국가가 뭐야? 유엔의 현재 회원국 수와 공식 출처도 알려줘.", SearchMode.AUTO, 5).shouldSearch());
    }
}
