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
}
