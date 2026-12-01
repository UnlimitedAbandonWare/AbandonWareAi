package com.example.lms.service;

import org.junit.jupiter.api.Test;

import java.util.List;

import static org.junit.jupiter.api.Assertions.*;

class FollowUpNaturalExpressionTest {

    @Test
    void recognizesNaturalKoreanCoreferenceAsFollowUps() {
        for (String query : List.of(
                "그거 알려줘",
                "저거 설명해줘",
                "아까 말한 것",
                "아까 말한 거 다시 설명해줘",
                "둘 중 하나",
                "둘 중 어느 캐릭터가 더 좋아?",
                "특정 조건에서는 둘 중 누가 유리해?",
                "전자 말고 후자는?")) {
            assertTrue(FollowUpTopicCarryoverHelper.isFollowUpQuery(query), query);
        }
    }

    @Test
    void carriesBothEntitiesIntoConditionalDualEntityFollowUps() {
        String followUp = "특정 조건에서는 둘 중 누가 유리해?";
        var history = List.of(
                "User: 원신에서는 루멘 vs 베스나 비교해줘",
                "Assistant: 루멘과 베스나를 비교했습니다.");

        String carried = FollowUpTopicCarryoverHelper.extractTopicFromHistory(history, followUp);

        assertNotNull(carried);
        assertTrue(carried.contains("루멘"), carried);
        assertTrue(carried.contains("베스나"), carried);
        assertFalse(FollowUpTopicCarryoverHelper.hasExplicitTopicShift(followUp, carried));
        assertEquals(carried, FollowUpTopicCarryoverHelper.resolveEffectiveCarrySubject(
                followUp, null, history, null));
        String anchored = FollowUpTopicCarryoverHelper.anchorFollowUpQuery(followUp, carried);
        assertTrue(anchored.contains("루멘"), anchored);
        assertTrue(anchored.contains("베스나"), anchored);
    }

    @Test
    void ordinalNegationStillRefersToThePriorPair() {
        String query = "전자 말고 후자는?";
        var history = List.of("User: 루멘 vs 베스나 비교해줘");

        String carried = FollowUpTopicCarryoverHelper.extractTopicFromHistory(history, query);

        assertNotNull(carried);
        assertTrue(carried.contains("루멘"), carried);
        assertTrue(carried.contains("베스나"), carried);
        assertFalse(FollowUpTopicCarryoverHelper.hasExplicitTopicShift(query, carried));
        assertEquals(carried, FollowUpTopicCarryoverHelper.resolveEffectiveCarrySubject(
                query, null, history, null));
    }

    @Test
    void namedConditionDoesNotReplaceThePriorComparisonPair() {
        String query = "HDR 모드에서는 둘 중 뭐가 더 좋아?";
        var history = List.of("User: LG UltraGear vs Samsung Odyssey 비교해줘");
        String carried = FollowUpTopicCarryoverHelper.extractTopicFromHistory(history, query);

        assertNotNull(carried);
        assertAll(
                () -> assertTrue(carried.contains("UltraGear"), carried),
                () -> assertTrue(carried.contains("Odyssey"), carried),
                () -> assertFalse(FollowUpTopicCarryoverHelper.hasExplicitTopicShift(query, carried)),
                () -> assertEquals(carried, FollowUpTopicCarryoverHelper.resolveEffectiveCarrySubject(
                        query, null, history, null))
        );
    }

    @Test
    void negatedAndSeparatedQualifiersDoNotReplaceThePair() {
        String carried = "LG UltraGear Samsung Odyssey";
        var history = List.of("User: LG UltraGear vs Samsung Odyssey 비교해줘");
        for (String query : List.of("without HDR, 둘 중 뭐가 더 좋아?",
                "HDR 모드에서는 둘 중 뭐가 더 좋아? under VRR",
                "under VRR, HDR 모드에서는 둘 중 뭐가 더 좋아?")) {
            assertAll(query,
                    () -> assertFalse(FollowUpTopicCarryoverHelper.hasExplicitTopicShift(query, carried)),
                    () -> assertEquals(carried, FollowUpTopicCarryoverHelper.resolveEffectiveCarrySubject(
                            query, null, history, carried))
            );
        }
        assertTrue(FollowUpTopicCarryoverHelper.hasExplicitTopicShift(
                "HDR 모드에서는 RTX 4090이랑 RTX 5090 둘 중 뭐가 더 좋아? under VRR", carried));
    }

    @Test
    void ordinalCorrectionDistinguishesDescriptivePredicatesFromReplacementSubjects() {
        var history = List.of("User: 루멘 vs 베스나 비교해줘");
        String carried = "루멘 베스나";
        for (String query : List.of("전자 말고 후자는 얼마나 안정적이야?",
                "전자 말고 후자는 얼마나 효율적이에요?", "전자 말고 후자는 훨씬 빨라?")) {
            assertAll(query,
                    () -> assertFalse(FollowUpTopicCarryoverHelper.hasExplicitTopicShift(query, carried)),
                    () -> assertEquals(carried, FollowUpTopicCarryoverHelper.resolveEffectiveCarrySubject(
                            query, null, history, carried))
            );
        }
        assertTrue(FollowUpTopicCarryoverHelper.hasExplicitTopicShift(
                "전자 말고 라벤더는 얼마나 빠를까?", carried));
    }

    @Test
    void bareReferenceRejectionBlocksThePriorSubject() {
        String carried = "루멘 베스나";
        var history = List.of("User: 루멘 vs 베스나 비교해줘");
        for (String query : List.of("그거 말고", "저거 말고", "이거 말고")) {
            assertAll(query,
                    () -> assertTrue(FollowUpTopicCarryoverHelper.hasExplicitTopicShift(query, carried)),
                    () -> assertNull(FollowUpTopicCarryoverHelper.resolveEffectiveCarrySubject(
                            query, null, history, carried)),
                    () -> assertNull(FollowUpTopicCarryoverHelper.resolveEffectiveCarrySubject(
                            query, carried, history, carried))
            );
        }
    }

    @Test
    void explicitResetsAndNamedNegationsSuppressPriorCarryover() {
        var history = List.of("User: 루멘 vs 베스나 비교해줘");

        assertNull(FollowUpTopicCarryoverHelper.resolveEffectiveCarrySubject(
                "주제 바꿔서 파이썬 GIL 설명해줘", null, history, null));
        assertNull(FollowUpTopicCarryoverHelper.resolveEffectiveCarrySubject(
                "스커크 말고 베스나 설명해줘", null, history, null));
        assertNull(FollowUpTopicCarryoverHelper.resolveEffectiveCarrySubject(
                "루멘은 빼고 다른 얘기 해줘", null, history, null));
        assertTrue(FollowUpTopicCarryoverHelper.hasExplicitTopicShift(
                "스커크 말고 베스나 설명해줘", "루멘 베스나"));
        assertTrue(FollowUpTopicCarryoverHelper.hasExplicitTopicShift(
                "RTX 4090 성능은?", "RTX 3090"));
    }
}
