package com.example.lms.assist;

import org.junit.jupiter.api.Test;
import java.util.List;
import java.util.Map;
import static org.junit.jupiter.api.Assertions.*;

/** S2a 종료 Recap 순수 빌더/검증기 — 입력 절단·스킵·3블록 스키마·strict 출력 검증. */
final class ConversateRecapPromptTest {

    private static ConversateRecapPrompt.Input longInput() {
        return ConversateRecapPrompt.capture(
                List.of("오늘 논의한 내용이 충분히 길어서 요약 대상이 된다"), null, null);
    }

    @Test void skipsWhenCombinedInputIs19Chars() {
        var in = ConversateRecapPrompt.capture(List.of("1234567890123456789"), null, null);
        assertTrue(in.skipped());
        assertEquals("input_short", in.reason());
        assertThrows(IllegalArgumentException.class, () -> ConversateRecapPrompt.request(in));
    }

    @Test void proceedsWhenCombinedInputIs20Chars() {
        var in = ConversateRecapPrompt.capture(List.of("12345678901234567890"), null, null);
        assertFalse(in.skipped());
        assertNull(in.reason());
        assertEquals(20, in.text().length());
        assertNotNull(ConversateRecapPrompt.request(in));
    }

    @Test void truncatesTo2000KeepingNewestTail() {
        String turn = "A".repeat(500) + "B".repeat(2000);
        var in = ConversateRecapPrompt.capture(List.of(turn), null, null);
        assertEquals(ConversateRecapPrompt.MAX_INPUT_CHARS, in.text().length());
        assertEquals(2000, ConversateRecapPrompt.MAX_INPUT_CHARS);
        assertEquals("B".repeat(2000), in.text());
        assertFalse(in.skipped());
    }

    @Test void tailKeepPreservesLatestTurnsAndCardCaption() {
        String old = "O".repeat(1990);
        var in = ConversateRecapPrompt.capture(
                List.of(old, "최신 발화"), "마지막 카드", "마지막 캡션");
        assertEquals(2000, in.text().length());
        assertTrue(in.text().endsWith("마지막 캡션"));
        assertTrue(in.text().contains("최신 발화"));
        assertTrue(in.text().contains("마지막 카드"));
        assertTrue(in.text().startsWith("O"));
    }

    @Test void nullTurnsAndEmptyListStillUseCardOrCaption() {
        var byCard = ConversateRecapPrompt.capture(null, "마지막에 표시된 카드 본문이 충분히 길어서 요약이 가능하다", null);
        assertFalse(byCard.skipped());
        assertTrue(byCard.text().contains("카드 본문"));
        var byCaption = ConversateRecapPrompt.capture(List.of(), null, "마지막으로 들은 자막 내용이 충분히 길어서 요약이 가능하다");
        assertFalse(byCaption.skipped());
        assertTrue(byCaption.text().contains("자막"));
        var nothing = ConversateRecapPrompt.capture(null, null, null);
        assertTrue(nothing.skipped());
    }

    @Test void assistantCuePrefixedTurnsAreKept() {
        var in = ConversateRecapPrompt.capture(
                List.of("사용자 발화가 충분히 이어진다", "[assistant cue] 힌트 문구"), null, null);
        assertTrue(in.text().contains("[assistant cue] 힌트 문구"));
    }

    @Test @SuppressWarnings("unchecked") void schemaIsThreeKeyStrictObject() {
        var schema = ConversateRecapPrompt.request(longInput()).schema();
        assertEquals("object", schema.get("type"));
        assertEquals(Boolean.FALSE, schema.get("additionalProperties"));
        var props = (Map<String, Object>) schema.get("properties");
        assertEquals(java.util.Set.of("overview", "conclusion", "nextSteps"), props.keySet());
        var required = (List<String>) schema.get("required");
        assertEquals(3, required.size());
        assertTrue(required.containsAll(List.of("overview", "conclusion", "nextSteps")));
        for (String key : List.of("overview", "conclusion", "nextSteps")) {
            assertEquals(600, ((Map<String, Object>) props.get(key)).get("maxLength"));
        }
        assertEquals(600, ConversateRecapPrompt.MAX_BLOCK_CHARS);
        assertEquals(1800, ConversateRecapPrompt.MAX_TOTAL_CHARS);
        assertEquals(20, ConversateRecapPrompt.MIN_INPUT_CHARS);
        assertEquals(2, ConversateRecapPrompt.request(longInput()).messages().size());
    }

    @Test void validateAcceptsValidThreeBlockJson() {
        var r = ConversateRecapPrompt.validate(
                "{\"overview\":\"요약 본문\",\"conclusion\":\"결론 문장\",\"nextSteps\":\"다음 행동\"}");
        assertTrue(r.ok());
        assertEquals("요약 본문", r.overview());
        assertEquals("결론 문장", r.conclusion());
        assertEquals("다음 행동", r.nextSteps());
    }

    @Test void validateRejects601CharBlock() {
        String json = "{\"overview\":\"" + "가".repeat(601)
                + "\",\"conclusion\":\"끝\",\"nextSteps\":\"다음\"}";
        var r = ConversateRecapPrompt.validate(json);
        assertFalse(r.ok());
        assertEquals("block_too_long", r.reason());
    }

    @Test void validateRejectsTotalOver1800() {
        String json = "{\"overview\":\"" + "가".repeat(600) + "\",\"conclusion\":\""
                + "나".repeat(600) + "\",\"nextSteps\":\"" + "다".repeat(601) + "\"}";
        var r = ConversateRecapPrompt.validate(json);
        assertFalse(r.ok());
        assertEquals("total_too_long", r.reason());
    }

    @Test void validateAcceptsBoundary1800() {
        String json = "{\"overview\":\"" + "가".repeat(600) + "\",\"conclusion\":\""
                + "나".repeat(600) + "\",\"nextSteps\":\"" + "다".repeat(600) + "\"}";
        assertTrue(ConversateRecapPrompt.validate(json).ok());
    }

    @Test void validateRejectsExtraKey() {
        var r = ConversateRecapPrompt.validate(
                "{\"overview\":\"a\",\"conclusion\":\"b\",\"nextSteps\":\"c\",\"extra\":\"x\"}");
        assertFalse(r.ok());
        assertEquals("extra_key", r.reason());
    }

    @Test void validateRejectsMissingKey() {
        var r = ConversateRecapPrompt.validate("{\"overview\":\"a\",\"conclusion\":\"b\"}");
        assertFalse(r.ok());
        assertEquals("missing_key", r.reason());
    }

    @Test void validateRejectsBlankBlock() {
        var r = ConversateRecapPrompt.validate(
                "{\"overview\":\"   \",\"conclusion\":\"b\",\"nextSteps\":\"c\"}");
        assertFalse(r.ok());
        assertEquals("empty_block", r.reason());
    }

    @Test void validateRejectsNonObjectAndInvalidJson() {
        assertEquals("not_object", ConversateRecapPrompt.validate("[1,2,3]").reason());
        assertEquals("invalid_json", ConversateRecapPrompt.validate("{not json").reason());
        assertEquals("non_string", ConversateRecapPrompt.validate(
                "{\"overview\":1,\"conclusion\":\"b\",\"nextSteps\":\"c\"}").reason());
    }
}
