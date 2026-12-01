package com.example.lms.assist;

import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

class NovaFocusEvidenceNeededPresentationTest {
    private static final String UNCERTAIN = "확인된 근거가 부족해 답변을 확정할 수 없습니다.";

    @Test void currentGeminiMissingEvidenceIsReadableOnPhoneAndLens() {
        String raw = "evidence_needed: 실시간";
        assertEquals(UNCERTAIN, NovaFocusAnswerService.userAnswerText(raw, true));
        assertEquals(UNCERTAIN, NovaFocusAnswerService.lensText(raw, true));
    }

    @Test void markerOnlyAndCaseVariantsRemainExplicitlyUncertain() {
        for (String raw : new String[]{"evidence_needed", "  EVIDENCE_NEEDED: unavailable", "evidence_needed: missing proof\n/ verify with fixture"}) {
            assertEquals(UNCERTAIN, NovaFocusAnswerService.userAnswerText(raw, true));
        }
    }

    @Test void incompleteEvidenceMarkerDoesNotPublishAClaim() {
        assertEquals("", NovaFocusAnswerService.userAnswerText("evidence_needed: missing proof.", false));
    }

    @Test void ordinaryAnswerAndEmbeddedMarkerExplanationArePreserved() {
        String answer = "확인한 자료가 없으므로 최신 사실은 확정할 수 없습니다.";
        assertEquals(answer, NovaFocusAnswerService.userAnswerText(answer, true));
        String explanation = "상태 코드 evidence_needed 의미를 설명합니다.";
        assertEquals(explanation, NovaFocusAnswerService.userAnswerText(explanation, true));
    }

    @Test void inlineAndFencedCodeRemainLiteral() {
        assertEquals("예제 evidence_needed: fixture", NovaFocusAnswerService.userAnswerText("예제 `evidence_needed: fixture`", true));
        assertEquals("evidence_needed: fixture", NovaFocusAnswerService.userAnswerText("```text\nevidence_needed: fixture\n```", true));
    }

    @Test void longerIdentifiersAreNotEvidenceEnvelopes() {
        assertEquals("evidence_neededness fixture", NovaFocusAnswerService.userAnswerText("evidence_neededness fixture", true));
    }
}
