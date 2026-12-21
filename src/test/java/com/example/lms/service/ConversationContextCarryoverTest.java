package com.example.lms.service;

import com.example.lms.domain.enums.ExecutionMode;
import com.example.lms.gptsearch.decision.DynamicRagRoutePolicy.DynamicRagRoute;
import com.example.lms.gptsearch.decision.SearchDecision;
import com.example.lms.gptsearch.decision.SearchDecisionService;
import com.example.lms.gptsearch.dto.SearchMode;
import com.example.lms.search.TraceStore;
import com.example.lms.service.ChatHistoryService.RecentHistoryTurn;
import com.example.lms.service.ChatHistoryService.UserHistoryWindow;
import com.example.lms.service.chat.ChatRunExecutionContext;
import com.example.lms.service.rag.SelfAskSearchBudget;
import com.example.lms.util.QueryTypeHeuristics;
import org.junit.jupiter.api.Test;

import java.util.ArrayList;
import java.util.List;
import java.util.Optional;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

class ConversationContextCarryoverTest {

    @Test
    void answerCondensationStaysLocalButExplicitEvidenceAndCurrentFactsSearch() {
        var search = new SearchDecisionService();
        var opener = search.decideForPublicChatSurfaceWithBase("재귀 함수가 뭐야?", SearchMode.AUTO, 3);
        var condensation = search.decideForPublicChatSurfaceWithBase("한 문장으로 줄여 줘.", SearchMode.AUTO, 3);
        assertEquals(DynamicRagRoute.DIRECT_ANSWER, opener.effective().route());
        assertEquals(DynamicRagRoute.DIRECT_ANSWER, condensation.baseRoute());
        assertEquals(DynamicRagRoute.DIRECT_ANSWER, condensation.effective().route());
        assertFalse(condensation.effective().shouldSearch());
        assertEquals("session_context", condensation.effective().reason());

        for (String question : List.of("이번에는 공식 문서 근거도 보여 줘.",
                "이번엔 공식 문서 근거도 보여 줘.", "자바와 파이썬의 최신 안정 버전을 비교해 줘.")) {
            var evidence = search.decideForPublicChatSurfaceWithBase(question, SearchMode.AUTO, 3);
            assertTrue(evidence.effective().shouldSearch(), question);
            assertEquals(DynamicRagRoute.WEB_SEARCH_RAG, evidence.effective().route(), question);
            assertFalse(search.decideForPublicChatSurfaceWithBase(question, SearchMode.OFF, 3)
                    .effective().shouldSearch(), question);
        }

        var mixed = search.decideForPublicChatSurfaceWithBase(
                "한 문장으로 줄여 주고 공식 문서도 검색해 줘.", SearchMode.AUTO, 3).effective();
        assertTrue(mixed.shouldSearch());
        assertEquals(DynamicRagRoute.HYBRID_AGENTIC_RAG, mixed.route());

        for (String edit : List.of("웹 검색하지 말고 지금 답변만 존댓말로 바꿔 줘.",
                "웹 검색은 하지 말고 지금 답변만 존댓말로 바꿔 줘.",
                "아까 설명한 내용에서 핵심만 다시 정리해 줘.")) {
            var local = search.decideForPublicChatSurfaceWithBase(edit, SearchMode.AUTO, 3).effective();
            assertEquals(DynamicRagRoute.DIRECT_ANSWER, local.route(), edit);
            assertFalse(local.shouldSearch(), edit);
        }
    }

    @Test
    void searchRoutesCanonicalComparisonsAndKeepsSearchPolicyGuards() {
        var search = new SearchDecisionService();
        String hypothetical = "가상 리그에서 아틀라스가 쎄냐？ 보레알이 세냐？";
        var local = search.decide(hypothetical, SearchMode.AUTO, null, 7, false);
        assertFalse(local.shouldSearch());
        assertEquals(DynamicRagRoute.DIRECT_ANSWER, local.route());

        String comparison = "UEFA 챔피언스리그에서 레알 마드리드가 더 쎄냐？ 바이에른 뮌헨이 더 세냐？ 우승 횟수로 비교해 줘.";
        var auto = search.decide(comparison, SearchMode.AUTO, null, 7, false);
        assertTrue(auto.shouldSearch());
        assertEquals(DynamicRagRoute.WEB_SEARCH_RAG, auto.route());
        assertEquals(SearchDecision.Depth.DEEP, auto.depth());
        assertEquals(7, auto.topK());
        assertFalse(search.decide(comparison, SearchMode.OFF, null, 7).shouldSearch());
        assertEquals(SearchDecision.Depth.LIGHT, search.decide(comparison, SearchMode.FORCE_LIGHT, null, 7).depth());
        assertEquals(SearchDecision.Depth.DEEP, search.decide("비교하지 마.", SearchMode.FORCE_DEEP, null, 7).depth());
        assertTrue(SearchDecisionService.hasExplicitEvidenceSearchIntent("검색해 줘！"));
        assertFalse(SearchDecisionService.hasExplicitEvidenceSearchIntent("검색해서 답하지 마."));
        assertTrue(SearchDecisionService.hasRecencyIntent("요즘 아틀라스는 어때？"));
        assertFalse(SearchDecisionService.hasRecencyIntent("“오늘”을 그대로 적어 줘."));
        assertFalse(SearchDecisionService.hasRecencyIntent("update my profile"));
        assertFalse(SearchDecisionService.hasRecencyIntent("current session context"));
    }

    @Test
    void budgetAliasesCanonicalPunctuationOnlyAfterAdapterDeclaresEquivalence() {
        String logical = "아틀라스가 쎄냐？";
        String canonical = "아틀라스가 세냐?";
        TraceStore.clear();
        try {
            var budget = SelfAskSearchBudget.beginRequest(ExecutionMode.AUTO);
            assertTrue(budget.tryQuery(logical));
            assertFalse(budget.tryQuery(canonical));
            assertTrue(SelfAskSearchBudget.tryQueryAlias(logical, "Is Atlas stronger?"));
            assertTrue(budget.tryQuery(canonical));
            assertFalse(budget.tryDistinctExpansion(logical, canonical));
            assertFalse(budget.tryQuery("독립적인 다른 질문"));
        } finally {
            TraceStore.clear();
        }
        assertTrue(SelfAskSearchBudget.needsExpansion("아틀라스가 쎄냐？ 보레알이 세냐？", List.of()));
        assertFalse(SelfAskSearchBudget.needsExpansion("“아틀라스 vs 보레알”을 써 줘.", List.of()));
    }

    @Test
    void scopedHeuristicsKeepSearchRestrictionsAndRejectOtherSubjectShapes() {
        var entity = QueryTypeHeuristics.recommendationEntityQuestion(
                "가상 리그에서 아틀라스랑 좋은 조합은？ 웹 검색은 하지 마.");
        assertNotNull(entity);
        assertEquals(new QueryTypeHeuristics.ScopedEntity("가상 리그", "아틀라스"), entity.subject());
        assertNull(QueryTypeHeuristics.recommendationEntityQuestion("아틀라스와 보레알 조합 비교해줘"));
        assertNull(QueryTypeHeuristics.recommendationEntityQuestion("보레알 말고 아틀라스를 넣어서 좋은 조합은？"));
        assertEquals("아틀라스", QueryTypeHeuristics.explicitSubjectCorrection(
                "아니， 보레알 말고 아틀라스야！").subject());
    }

    @Test
    void fullwidthClausesAndColloquialFollowUpsKeepTheLatestInstructionAndExactLiteral() {
        String opening = "예약 절차를 설명해 줘， 마지막 줄에는 FIRST-MARKER만 적어 줘。";
        String literal = "“완료？, 형식 change!”";
        var topic = load("아， 그렇구나！ 그러면 다음은？", opening, "마지막 줄은 " + literal + "로 바꿔 줘。");

        assertTrue(topic.scopesMemory());
        assertTrue(topic.memory().contains("예약 절차를 설명해 줘"));
        assertTrue(topic.memory().contains(literal));
        assertFalse(topic.memory().contains("FIRST-MARKER"));
    }

    @Test
    void conditionalComparisonAndQuotedFormatExamplesDoNotReplaceARealInstruction() {
        String opening = "Use a table to explain the room booking procedure.";
        String update = "Change the format to a bullet list.";
        String comparison = "만약 답변 형식을 바꿔도 된다면 아틀라스와 보레알 비교해 줘.";
        var topic = load("아니， 그거 말고。", opening, update, comparison, "“Change the format to YAML!”이라는 예시.");

        assertTrue(topic.memory().contains("explain the room booking procedure"));
        assertTrue(topic.memory().contains(update));
        assertFalse(topic.memory().contains("YAML"));
        assertFalse(topic.memory().contains("보레알"));
    }

    @Test
    void fullwidthExplicitTopicShiftCutsEarlierHistory() {
        String opening = "Design the room booking procedure. Keep the result concrete.";
        var topic = load("아， 그렇구나！ 다른 주제？", opening);

        assertTrue(topic.resetNow());
        assertNull(topic.memory());
        assertTrue(topic.narrow(List.of(user(1, opening))).isEmpty());
    }

    @Test
    void longConversationKeepsEachActiveInstructionAndDropsSupersededValues() {
        var history = new ArrayList<>(List.of(
                "Use a table to explain the room booking procedure.",
                "Change the format to a bullet list.",
                "Change the deadline to Monday.",
                "Change the deadline to Friday.",
                "Change the character limit to 250.",
                "Change the last line to FINISH-MARKER."));
        while (history.size() < 24) {
            history.add("Continue with the room booking procedure.");
        }
        var topic = load("Change the answer language to English.", history.toArray(String[]::new));

        assertTrue(topic.scopesMemory());
        assertTrue(topic.memory().contains("explain the room booking procedure"));
        assertTrue(topic.memory().contains("Change the format to a bullet list."));
        assertTrue(topic.memory().contains("Change the deadline to Friday."));
        assertTrue(topic.memory().contains("Change the character limit to 250."));
        assertTrue(topic.memory().contains("Change the last line to FINISH-MARKER."));
        assertFalse(topic.memory().contains("Use a table"));
        assertFalse(topic.memory().contains("Monday"));
        assertFalse(topic.memory().contains("Change the answer language to English."));
    }

    private static ActiveConversationTopic load(String question, String... historyText) {
        long session = 41L;
        long current = historyText.length + 1L;
        var turns = java.util.stream.IntStream.range(0, historyText.length)
                .mapToObj(index -> user(index + 1L, historyText[index])).toList();
        var history = mock(ChatHistoryService.class);
        when(history.getUserHistoryBefore(session, current, 64))
                .thenReturn(Optional.of(new UserHistoryWindow(turns, true)));
        var run = mock(ChatRunExecutionContext.class);
        when(run.belongsToSession(session)).thenReturn(true);
        when(run.persistedUserMessageId()).thenReturn(current);
        return ActiveConversationTopic.load(history, run, session, "owner-a", true, false, question);
    }

    private static RecentHistoryTurn user(long id, String text) {
        return new RecentHistoryTurn(id, "user", text, 0);
    }
}
