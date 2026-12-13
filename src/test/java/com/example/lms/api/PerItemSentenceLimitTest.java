package com.example.lms.api;

import com.example.lms.service.verbosity.VerbosityDetector;
import java.util.HashMap;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

class PerItemSentenceLimitTest {
    private static final String DRAFT = "첫 항목은 입력을 읽습니다.\n둘째 항목은 결과를 저장합니다.";

    @Test
    void eachItemKeepsItsOwnLineAndTheNextItem() {
        String query = "두 방식의 차이와 예시를 각각 한 줄로 정리하고 예외도 알려주세요.";
        assertTrue(VerbosityDetector.suppressesGlobalSentenceLimit(query));
        assertNotEquals("brief", new VerbosityDetector().detect(query).hint());
        assertTrue(VerbosityDetector.suppressesGlobalSentenceLimit("두 결과를 각각 두 문장으로 설명해 줘."));
        assertTrue(VerbosityDetector.suppressesGlobalSentenceLimit("두 결과를 각각 한 줄씩 설명해 줘."));
    }

    @Test
    void harmonyDoesNotClipACompleteDraftToItsFirstItem() {
        assertEquals(DRAFT, shape("두 방식을 각각 한 줄로 정리해 주세요."));
    }

    @Test
    void wholeAnswerAndSeparateConclusionLimitsKeepTheirMeaning() {
        String query = "두 방식을 각각 살펴보고 전체 답변은 한 줄로 정리해 주세요.";
        assertFalse(VerbosityDetector.suppressesGlobalSentenceLimit(query));
        assertFalse(VerbosityDetector.suppressesGlobalSentenceLimit("각각 검토하고 최종 결론을 한 줄로."));
        assertEquals("첫 항목은 입력을 읽습니다.", shape("전체 답변은 한 줄로 정리해 주세요."));
    }

    @Test
    void perMethodCountPreservesItemsAndException() {
        String query = "각 방법을 한 문장으로 설명하고 예외도 알려 주세요.";
        assertNotEquals("brief", new VerbosityDetector().detect(query).hint());
        assertEquals(DRAFT, shape(query));
    }

    @Test
    void explicitWholeCountWinsOverAPreviousLocalCount() {
        String query = "각 방법을 한 문장으로 설명하되 전체 답변은 두 문장으로 제한해 주세요.";
        String visible = ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(
                new HashMap<>(), query, DRAFT + "\n셋째 항목은 검증을 수행합니다.");
        assertEquals(DRAFT.replace('\n', ' '), visible.replace('\n', ' '));
    }

    @Test
    void wholeAnswerHeadingDoesNotTurnLocalOrNegatedRequestsIntoCaps() {
        assertEquals(DRAFT, shape("전체 답변에서 각 방법을 한 문장으로 설명해 주세요."));
        assertEquals(DRAFT, shape("전체 답변을 한 문장으로 제한하지 말고 두 항목을 비교해 주세요."));
        assertEquals(DRAFT, shape("각 방법을 한 문장으로 설명하고 전체 답변은 세 문장으로 정리해 주세요."));
        assertEquals("첫 항목은 입력을 읽습니다.", shape("전체 답변은 한 줄로, 각 방법을 두 문장으로 설명해 주세요."));
    }

    @Test
    void englishItemFirstCountRetainsBothApproachesAndTheirSharedException() {
        String query = "For each approach, write one sentence. Then give the shared exception.";
        String draft = "The first approach reads input. The second saves output. Both reject null.";
        assertNotEquals("brief", new VerbosityDetector().detect(query).hint());
        assertEquals(draft, ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(new HashMap<>(), query, draft));
        assertEquals("The first approach reads input.", ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(
                new HashMap<>(), "Keep the entire answer to one sentence.", draft));
    }

    private static String shape(String query) {
        return ChatHarmonyTracePostprocessor.shapeAnswerForUserInstruction(new HashMap<>(), query, DRAFT);
    }
}
