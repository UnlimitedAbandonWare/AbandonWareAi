package com.example.lms.service.rag.knowledge;

import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;

import java.util.List;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

class UniversalLoreRegistryCharacterTest {
    private static final String VESNA = "원신에 베스나가 뭐냐";
    private static final String SKIRK = "원신에 스커크가 뭐냐";
    private static final String GEAR = "그럼 무기는 뭐가 좋아?";
    private final UniversalLoreRegistry registry = new UniversalLoreRegistry();

    @BeforeEach
    void loadCatalog() {
        registry.loadAll();
    }

    @Test
    void preservesOriginalQuestionAndAttachesPublishedEquipmentFacts() {
        var turn = registry.resolveCharacterTurn(VESNA, List.of()).orElseThrow();
        var document = turn.character().document();

        assertEquals("베스나", turn.name());
        assertFalse(turn.followUp());
        assertEquals(VESNA, turn.retrievalQuery(VESNA));
        assertTrue(document.text().contains("나비의 우화"));
        assertTrue(document.text().contains("별 확산"));
        assertEquals("https://www.hoyolab.com/article/46791577", document.metadata().getString("url"));
    }

    @Test
    void carriesLatestCharacterAcrossGearFollowUpsAndThePersistedCurrentTurn() {
        var turn = registry.resolveCharacterTurn(GEAR, List.of(SKIRK, VESNA, "전용 무기는?", GEAR)).orElseThrow();

        assertEquals("베스나", turn.name());
        assertTrue(turn.followUp());
        assertEquals("원신 베스나 " + GEAR, turn.retrievalQuery(GEAR));
    }

    @Test
    void carriesPublishedEvidenceForDetailFollowUpOnlyAcrossMatchingHistory() {
        String detail = "자세히 말해줘봐.";
        var turn = registry.resolveCharacterTurn(detail, List.of(SKIRK, "상세히 설명해 주세요.", detail))
                .orElseThrow();

        assertTrue(turn.followUp());
        assertEquals("원신 스커크 " + detail, turn.retrievalQuery(detail));
        assertTrue(turn.character().document().text().contains("타르탈리아에게 무술을 가르친 스승"));
        assertTrue(turn.isDetailFollowUp(detail));
        String recovery = turn.recoveryText(detail, "확인되지 않은 설정", false).orElseThrow();
        assertEquals(turn.character().document().text(), recovery);
        assertTrue(recovery.contains("특수 에너지"));
        assertFalse(recovery.contains("확인되지 않은 설정"));
        assertTrue(turn.recoveryText(detail, "이미 공개된 답변", true).isEmpty());
        assertTrue(registry.resolveCharacterTurn(detail, List.of()).isEmpty());
        assertTrue(registry.resolveCharacterTurn(detail, List.of(SKIRK, "포트나이트 공략 알려줘")).isEmpty());
        assertEquals("베스나", registry.resolveCharacterTurn(detail, List.of(SKIRK, VESNA)).orElseThrow().name());
    }

    @Test
    void recoversPublishedEquipmentWhenDraftIsWithheldOrOverviewOmitsIt() {
        var overview = registry.resolveCharacterTurn(VESNA, List.of()).orElseThrow();
        var focused = registry.resolveCharacterTurn(GEAR, List.of(VESNA)).orElseThrow();
        String fallback = focused.recoveryText(GEAR, "withheld", false).orElseThrow();

        assertTrue(fallback.contains("나비의 우화"));
        assertTrue(fallback.contains("필드를 떠나면"));
        assertFalse(fallback.contains("겨울군 사령관"));
        assertTrue(overview.recoveryText(VESNA, "베스나는 바람 원소 한손검 캐릭터다.", true)
                .orElseThrow().contains("나비의 우화"));
        assertTrue(overview.recoveryText(VESNA, "베스나에게 나비의 우화가 잘 맞는다.", true).isPresent());
        assertTrue(overview.recoveryText(VESNA, "베스나는 나비의 우화로 별 확산을 강화한다.", true).isEmpty());
        assertTrue(focused.recoveryText("그럼 성유물은?", "", false).isEmpty());
        assertTrue(focused.recoveryText("그럼 장비는?", "", false).isEmpty());
        String namedQuestion = "원신 베스나 전용 무기 뭐야?";
        var named = registry.resolveCharacterTurn(namedQuestion, List.of()).orElseThrow();
        assertFalse(named.followUp());
        assertTrue(named.recoveryText(namedQuestion, "", false).orElseThrow().contains("나비의 우화"));
        assertTrue(named.recoveryText("원신 베스나 말투로 무기 설명해줘", "", false).isEmpty());
    }

    @Test
    void explicitCharacterChangeWinsAndUsesItsOwnSource() {
        var turn = registry.resolveCharacterTurn(SKIRK, List.of(VESNA, GEAR)).orElseThrow();

        assertEquals("스커크", turn.name());
        assertEquals("https://genshin.hoyoverse.com/ko/news/detail/157064",
                turn.character().document().metadata().getString("url"));
        assertTrue(turn.character().document().text().contains("타르탈리아에게 무술을 가르친 스승"));
        assertFalse(turn.character().document().text().contains("베스나"));
    }

    @Test
    void leavesAmbiguousNamesAndUnqualifiedHistoryOutOfTheCatalogPath() {
        for (String question : List.of("러시아어 베스나가 뭐냐", "원신에서 베스나가르가 뭐냐",
                "원신에서 베스나와 스커크가 누구야?", "원신 베스나 현재 기원 일정",
                "원신에서 푸리나 무기와 베스나 무기 비교해줘", "원신 말고 러시아어 베스나가 뭐냐")) {
            assertTrue(registry.resolveCharacterTurn(question, List.of()).isEmpty(), question);
        }
        assertTrue(registry.resolveCharacterTurn(GEAR, List.of()).isEmpty());
        assertTrue(registry.resolveCharacterTurn(GEAR, List.of(VESNA, "포트나이트 공략 알려줘", GEAR)).isEmpty());
        assertTrue(registry.resolveCharacterTurn(GEAR, List.of(VESNA, "원신에서 진이 누구야?", GEAR)).isEmpty());
        assertTrue(registry.resolveCharacterTurn("스커크 무기가 뭐야?", List.of(VESNA)).isEmpty());
    }

    @Test
    void recognizesEnglishAliasAndLeavesLegacyLookupAvailable() {
        assertEquals("베스나", registry.resolveCharacterTurn("Who is Vesna in Genshin Impact?", List.of())
                .orElseThrow().name());
        assertFalse(registry.findLore(List.of("Furina")).isEmpty());
    }

    @Test
    void doesNotOverwriteValidGroundedOrRichReleasedAnswersWithStaticStub() {
        var overview = registry.resolveCharacterTurn("원신에서 베스나는 누구냐?", List.of()).orElseThrow();

        // Live Turn 1 LLM + web grounded answer citing [W1] without literal signature weapon name
        String groundedLiveTurn1 = "베스나는 스네즈나야 겨울군 사령관이자 5성 바람 원소 한손검 딜러입니다. [W1]";
        assertTrue(overview.recoveryText("원신에서 베스나는 누구냐?", groundedLiveTurn1, true).isEmpty());

        // Rich multi-sentence released overview answer without literal weapon text
        String richOverview = "원신 7.1에 등장한 베스나는 스네즈나야 겨울군 사령관이자 5성 바람 원소 한손검 딜러다. "
                + "파티에서 바람 원소 반응과 온필드 딜링을 담당한다.";
        assertTrue(overview.recoveryText("원신에서 베스나는 누구냐?", richOverview, true).isEmpty());

        // Broken / empty / sentinel drafts must still recover
        assertTrue(overview.recoveryText("원신에서 베스나는 누구냐?", "", true).isPresent());
        assertTrue(overview.recoveryText("원신에서 베스나는 누구냐?", "정보를 찾을 수 없습니다.", true).isPresent());

        // Turn 2 detail follow-up respects valid released responses and recovers empty/broken drafts
        var detailTurn = registry.resolveCharacterTurn("자세히 말해봐.", List.of("원신에서 베스나는 누구냐?")).orElseThrow();
        assertTrue(detailTurn.recoveryText("자세히 말해봐.", "베스나의 스킬과 돌파 효과 상세 설명입니다. [W1]", true).isEmpty());
        assertTrue(detailTurn.recoveryText("자세히 말해봐.", "응답 본문을 확보하지 못했습니다.", true).isPresent());
    }
}
