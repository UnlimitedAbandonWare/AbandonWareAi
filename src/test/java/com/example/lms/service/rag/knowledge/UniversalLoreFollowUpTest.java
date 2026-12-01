package com.example.lms.service.rag.knowledge;

import com.example.lms.service.ChatHistoryService;
import org.junit.jupiter.api.Test;

import java.util.List;

import static org.junit.jupiter.api.Assertions.*;

class UniversalLoreFollowUpTest {

    @Test
    void elaborationVariantsFindTheEarlierCharacterWithoutForcingACatalogMatch() {
        UniversalLoreRegistry registry = new UniversalLoreRegistry();
        registry.loadAll();
        for (String detail : List.of("자세히 말해봐.", "자세히 말해줘봐.", "설명해 봐", "더 좀 자세히 설명해 줘",
                "Tell me more.")) {
            var turn = registry.resolveCharacterTurn(detail, List.of("원신에서 베스나가 뭐냐")).orElseThrow();
            assertEquals("베스나", turn.name());
            assertTrue(turn.followUp());
            assertTrue(registry.resolveCharacterTurn(detail, List.of("태양광 발전 원리는?")).isEmpty());
        }
    }

    @Test
    void bareSynergyFollowUpCarriesPublishedCharacterFromTurnOne() {
        UniversalLoreRegistry registry = new UniversalLoreRegistry();
        registry.loadAll();

        var t1 = registry.resolveCharacterTurn("원신에서 베스나는 누구냐?", List.of());
        assertTrue(t1.isPresent());
        assertEquals("베스나", t1.get().name());

        var t2 = registry.resolveCharacterTurn(
                "조화가 좋은 캐릭터는 누구냐?",
                List.of("원신에서 베스나는 누구냐?"));
        assertTrue(t2.isPresent());
        assertEquals("베스나", t2.get().name());
        assertTrue(t2.get().followUp());
        assertTrue(t2.get().retrievalQuery("조화가 좋은 캐릭터는 누구냐?").contains("베스나"));

        var t3 = registry.resolveCharacterTurn(
                "스킬 특성도 알려줘",
                List.of("원신에서 베스나는 누구냐?", "조화가 좋은 캐릭터는 누구냐?"));
        assertTrue(t3.isPresent());
        assertEquals("베스나", t3.get().name());
        assertTrue(t3.get().followUp());
    }

    @Test
    void heldPairingFollowUpUsesOnlyThePublishedPairingDescription() {
        UniversalLoreRegistry registry = new UniversalLoreRegistry();
        registry.loadAll();
        String query = "조화가 좋은 캐릭터는 누구냐?";
        var turn = registry.resolveCharacterTurn(query, List.of("원신에서 베스나가 뭐냐")).orElseThrow();

        String recovered = turn.recoveryText(query, "Unsupported draft: invented teammate", false).orElseThrow();
        assertTrue(recovered.contains("베스나"));
        assertTrue(recovered.contains("보댜니차"));
        assertTrue(recovered.contains("별 확산"));
        assertFalse(recovered.contains("invented teammate"));
        assertTrue(turn.character().document().text().contains(recovered));
        assertTrue(turn.recoveryText(query, "already released", true).isEmpty());
        assertTrue(turn.recoveryText("스킬 특성도 알려줘", "unsupported", false).isEmpty());
        assertTrue(turn.recoveryText("스킬은 어떤 파티에서 별 확산 피해를 주나요?", "unsupported", false).isEmpty());
        assertTrue(turn.recoveryText("조합은 누구를 추천해, 보댜니차는 빼고?", "unsupported", false).isEmpty());
        assertTrue(turn.recoveryText("조화가 좋은 딜러는 누구냐?", "unsupported", false).isEmpty());

        var other = registry.resolveCharacterTurn(query, List.of("원신에서 스커크가 뭐냐")).orElseThrow();
        assertTrue(other.recoveryText(query, "unsupported", false).isEmpty());
    }

    @Test
    void explicitNewCharacterQueryDoesNotInheritStaleCharacter() {
        UniversalLoreRegistry registry = new UniversalLoreRegistry();
        registry.loadAll();

        var switchTurn = registry.resolveCharacterTurn(
                "원신에서 스커크와 조화가 좋은 캐릭터는 누구냐?",
                List.of("원신에서 베스나는 누구냐?"));
        assertTrue(switchTurn.isPresent());
        assertEquals("스커크", switchTurn.get().name());
        assertFalse(switchTurn.get().followUp());
    }

    @Test
    void handlesRecentHistoryTurnPrefixesAndAssistantLinesWithoutPoisoningTopicSwitches() {
        UniversalLoreRegistry registry = new UniversalLoreRegistry();
        registry.loadAll();

        List<String> formattedHistory = List.of(
                "User: 원신에서 베스나는 누구냐? [W1]",
                "Assistant: 베스나와 스커크 조합이 자주 언급됩니다. [D1]",
                "System: ?MODEL?chatgpt-oauth:gpt-6.2-sol",
                "User: 더 설명해줘"
        );
        var turn = registry.resolveCharacterTurn("자세히 말해봐.", formattedHistory).orElseThrow();
        assertEquals("베스나", turn.name());
        assertTrue(turn.followUp());

        List<ChatHistoryService.RecentHistoryTurn> recentTurns = List.of(
                new ChatHistoryService.RecentHistoryTurn(1L, "user", "원신에서 베스나는 누구냐?", 1),
                new ChatHistoryService.RecentHistoryTurn(2L, "assistant", "베스나 설명입니다. [W1]", 2),
                new ChatHistoryService.RecentHistoryTurn(3L, "user", "자세히 말해봐.", 3)
        );
        var fromHistory = registry.resolveCharacterTurnFromHistory("더 설명해줘", recentTurns).orElseThrow();
        assertEquals("베스나", fromHistory.name());
        assertTrue(fromHistory.followUp());

        // Topic switch in history or current query must not stay poisoned by prior character
        assertTrue(registry.resolveCharacterTurn("자세히 말해봐.", List.of(
                "User: 원신에서 베스나는 누구냐?",
                "Assistant: 베스나 설명 [W1]",
                "User: 그럼 파이썬 GIL은 뭐야?",
                "Assistant: GIL 설명 [W1]"
        )).isEmpty());
        assertTrue(registry.resolveCharacterTurn("주제 바꿔서 자세히 말해봐.", formattedHistory).isEmpty());
    }
}
