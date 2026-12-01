package com.example.lms.assist;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.util.List;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

/** D8's observed grammar with synthetic body/URLs; no provider or device calls. */
class NovaFocusSourceTailTest {
    private static final String CORE = "목성은 태양계에서 가장 큰 행성입니다. 토성보다 평균 밀도가 높습니다.";
    private static final String TAIL = "\n---\n[W1] WEB:DOCS - https://example.invalid/reference";
    private static NovaFocusState.View view(String raw, boolean complete) {
        return new NovaFocusState.View("server", "activation", "turn", 7, 2, true,
            complete ? "ANSWER_READY" : "THINKING", "", "question", raw, "fold", complete ? "receipt" : "", 0, "",
            NovaFocusSettings.defaults().effectivePresentation(), false, false, 400, null, complete);
    }
    @Test void observedTerminalHeaderIsRemovedWithOrWithoutUrl() {
        for (String tail : List.of("\n---\n[W1] WEB:DOCS -", TAIL))
            assertEquals(CORE, NovaFocusAnswerService.displayText(CORE + tail, true));
    }
    @Test void bothPublicSurfacesAndJsonKeepCoreAndCanonicalRetainsSources() throws Exception {
        String raw = CORE + TAIL;
        var canonical = view(raw, true);
        var result = new NovaFocusAnswer.Result(raw, null);
        for (String surface : List.of("fold", "lens")) {
            var projected = canonical.forTarget(surface);
            assertEquals(CORE, projected.answerText(), surface);
            assertEquals(CORE, projected.publicAnswerText(), "idempotent public text");
            assertEquals(CORE, new ObjectMapper().readTree(new ObjectMapper().writeValueAsString(projected)).path("answerText").asText());
        }
        assertEquals(raw, canonical.answerText(), "canonical wire identity and source bytes stay intact");
        assertEquals(raw, result.text(), "canonical adapter result is not rewritten");
    }
    @Test void crlfAndMultipleKnownRowsAreOneTrailingBlock() {
        String tail = "\r\n---\r\n[W1] WEB:DOCS - first title https://example.invalid/one\r\n\r\n  [W22] WEB:DOCS - second (title) https://example.invalid/two\r\n";
        assertEquals(CORE, NovaFocusAnswerService.displayText(CORE + tail, true));
    }
    @Test void everyCumulativeSourceHeaderSplitKeepsOnlyCompletedCoreThroughFinal() {
        String tail = TAIL + "\n[W2] WEB:DOCS - second";
        for (int split = 0; split <= tail.length(); split++) {
            String raw = CORE + tail.substring(0, split);
            for (String surface : List.of("fold", "lens")) {
                var shown = view(raw, false).forTarget(surface);
                assertEquals(CORE, shown.answerText(), surface + " split=" + split);
                assertEquals(raw, view(raw, false).answerText());
                assertFalse(shown.answerComplete());
            }
        }
        assertEquals(CORE, view(CORE + tail, true).forTarget("lens").answerText());
    }
    @Test void ordinaryBracketsParenthesesUnicodeAndInlineLabelsStayLiteral() {
        for (String text : List.of(
                "정상 문장입니다. [W1]은 변수 이름이며 WEB:DOCS - 라벨을 설명합니다.",
                "[W1] WEB:DOCS - 이 문자열은 구분선 없는 일반 설명입니다.",
                "괄호 (주의 사항), [대괄호], x < 5, C++17, Δx · Δp ≥ ħ/2를 보존합니다.",
                CORE + "\n---\n[W1] 보통 문장과 (괄호)입니다.",
                CORE + "\n---\n[W1] WEB:DOCUMENT - 비슷한 이름을 설명합니다."))
            assertEquals(text, NovaFocusAnswerService.displayText(text, true));
    }
    @Test void sourceLookingBlockWithFollowingAnswerParagraphIsNotATrailingBlock() {
        String raw = CORE + "\n---\n[W1] WEB:DOCS - literal label\n다음 정상 문장과 (괄호)를 보존합니다.";
        assertEquals(raw, NovaFocusAnswerService.displayText(raw, true));
    }
    @Test void fencedCodeThatQuotesTheKnownSyntaxIsPreserved() {
        String body = "---\n[W1] WEB:DOCS - literal code";
        assertEquals(body, NovaFocusAnswerService.displayText("```text\n" + body + "\n```", true));
        assertEquals(body, NovaFocusAnswerService.displayText("```text\n" + body, true));
    }
    @Test void anEarlierNormalSeparatorAndParagraphRemainBeforeTheSourceTail() {
        String body = CORE + "\n---\n정상 후속 문장입니다.";
        assertEquals(body, NovaFocusAnswerService.displayText(body + TAIL, true));
    }
    @Test void terminalFormatExamplePreservesItsSubstantivePayload() {
        String raw = "\uD615\uC2DD \uC608\uC2DC\uB294 \uB2E4\uC74C\uACFC \uAC19\uC2B5\uB2C8\uB2E4.\n---\n[W1] WEB:DOCS - \uC774 \uBB38\uC790\uC5F4\uC740 \uCD9C\uB825 \uD615\uC2DD\uC758 \uC608\uC2DC\uC785\uB2C8\uB2E4.";
        assertEquals(raw, NovaFocusAnswerService.displayText(raw, true));
    }
    @Test void terminalExamplesNeedNoKeywordOrSentencePunctuation() throws Exception {
        for (String payload : List.of("an arbitrary label", "value (x < 5), [index], C++17", "`x[0] < y`", "A finished sentence. More text.")) {
            String raw = CORE + "\n---\n[W1] WEB:DOCS - " + payload;
            String expected = raw.replace("`", "");
            for (String surface : List.of("fold", "lens")) {
                var projected = view(raw, true).forTarget(surface);
                assertEquals(expected, projected.answerText());
                assertEquals(expected, projected.publicAnswerText());
                assertEquals(expected, new ObjectMapper().readTree(new ObjectMapper().writeValueAsString(projected)).path("answerText").asText());
            }
            assertEquals(raw, view(raw, true).answerText());
        }
    }
    @Test void completedExampleSentencesSurviveEveryCumulativeSplitAndJson() throws Exception {
        String first = CORE + "\n---\n[W1] WEB:DOCS - A literal format example.";
        String raw = first + " Additional substantive detail (x < 5).\n";
        for (int split = first.length(); split <= raw.length(); split++) {
            String prefix = raw.substring(0, split);
            for (String surface : List.of("fold", "lens")) {
                var projected = view(prefix, false).forTarget(surface);
                assertTrue(projected.answerText().startsWith(first), surface + " split=" + split);
                assertTrue(projected.publicAnswerText().startsWith(first), "idempotent split=" + split);
                assertTrue(new ObjectMapper().readTree(new ObjectMapper().writeValueAsString(projected)).path("answerText").asText().startsWith(first));
            }
            assertEquals(prefix, view(prefix, false).answerText());
        }
        assertEquals(raw.strip(), view(raw, true).forTarget("lens").answerText());
        String line = CORE + "\n---\n[W1] WEB:DOCS - arbitrary (label)\n";
        assertEquals(line.strip(), view(line, false).forTarget("lens").answerText().strip());
    }
    @Test void substantiveExampleBeforeActualTailRemainsOnBothSurfaces() {
        String body = CORE + "\n---\n[W1] WEB:DOCS - A literal example (not metadata).";
        for (String surface : List.of("fold", "lens")) {
            assertEquals(body, view(body + TAIL, true).forTarget(surface).answerText());
            assertEquals(body, view(body + TAIL, false).forTarget(surface).answerText());
        }
        assertEquals(body + TAIL, view(body + TAIL, true).answerText());
    }

}
