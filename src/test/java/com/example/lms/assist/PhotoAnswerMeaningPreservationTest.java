package com.example.lms.assist;

import java.util.List;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import static org.junit.jupiter.api.Assertions.*;

/** Synthetic text seams only: no provider, camera, network, profile or server. */
class PhotoAnswerMeaningPreservationTest {
    private static final String HEADER="SNAPSHOT_USABLE: 1 | synthetic\n";
    private static final String CORE="합성 충전기의 전원을 분리하세요.";
    private static final String SAFE="젖은 손으로 플러그를 만지지 마세요.";
    private static String body(String raw) {
        return NovaFocusService.parseSnapshotVerdict(NovaFocusAnswerService.photoAnswerText(HEADER+raw),
                List.of(new NovaFocusState.SnapImage("phone","synthetic","image/png"))).body();
    }
    @ParameterizedTest
    @ValueSource(strings={"fence","link","link_then_safety","snapshot_prose"})
    void preservesCoreAndSafetyAcrossPhotoFormatting(String format) {
        String raw=switch(format) {
            case "fence" -> "```"+CORE+" "+SAFE+"```";
            case "link" -> "["+CORE+" "+SAFE+"](https://fixture.invalid/private-locator)";
            case "link_then_safety" -> "["+CORE+"](https://fixture.invalid/private-locator)\n"+SAFE;
            default -> "SNAPSHOT_ERROR is printed on this display. "+CORE+" "+SAFE;
        };
        String answer=body(raw);
        assertTrue(answer.contains(CORE),answer);assertTrue(answer.contains(SAFE),answer);
        assertFalse(answer.contains("https://"),answer);assertFalse(answer.contains("```"),answer);
    }
    @ParameterizedTest
    @ValueSource(strings={"TRACE_JSON: SYNTHETIC_PRIVATE_9","TRACE_HTML: SYNTHETIC_PRIVATE_9",
            "grounding: null","evidence_needed: missing proof.","SNAPSHOT_ERROR: SYNTHETIC_PRIVATE_9",
            "SNAPSHOT_ERROR = SYNTHETIC_PRIVATE_9","SNAPSHOT_ERROR | SYNTHETIC_PRIVATE_9","SNAPSHOT_ERROR",
            "SNAPSHOT_USABLE malformed SYNTHETIC_PRIVATE_9","SNAPSHOT_UNUSABLE malformed SYNTHETIC_PRIVATE_9"})
    void formattingCannotExposeDiagnostics(String diagnostic) {
        for(String raw:List.of(diagnostic,"```"+diagnostic+"```","["+diagnostic+"](https://fixture.invalid/private-locator)")) {
            String answer=body(CORE+"\n"+raw+"\n"+SAFE);
            assertTrue(answer.contains(CORE),answer);assertTrue(answer.contains(SAFE),answer);
            assertFalse(answer.contains("SYNTHETIC_PRIVATE_9"),answer);
            assertFalse(answer.contains("TRACE_"),answer);assertFalse(answer.contains("grounding"),answer);
            assertFalse(answer.contains("evidence_needed"),answer);assertFalse(answer.contains("SNAPSHOT_"),answer);
            assertFalse(answer.contains("https://"),answer);
        }
    }
    @ParameterizedTest
    @ValueSource(strings={"**TRACE_JSON**: SYNTHETIC_PRIVATE_9","**SNAPSHOT_ERROR**: SYNTHETIC_PRIVATE_9"})
    void unwrappedDiagnosticLabelsCannotUseEmphasisToEscapeFiltering(String diagnostic) {
        for(String raw:List.of("```"+diagnostic+"```","["+diagnostic+"](https://fixture.invalid/private-locator)")) {
            String answer=body(CORE+"\n"+raw+"\n"+SAFE);
            assertTrue(answer.contains(CORE),answer);assertTrue(answer.contains(SAFE),answer);
            assertFalse(answer.contains("SYNTHETIC_PRIVATE_9"),answer);
            assertFalse(answer.contains("TRACE_"),answer);assertFalse(answer.contains("SNAPSHOT_"),answer);
            String partial=NovaFocusAnswerService.photoPartialText(CORE+"\n"+raw+"\n"+SAFE);
            assertTrue(partial.contains(CORE),partial);assertTrue(partial.contains(SAFE),partial);
            assertFalse(partial.contains("SYNTHETIC_PRIVATE_9"),partial);
            assertFalse(partial.contains("TRACE_"),partial);assertFalse(partial.contains("SNAPSHOT_"),partial);
        }
    }
    @ParameterizedTest
    @ValueSource(strings={"reference","판매처","자료","출처"})
    void actualReferenceOnlyLabelsStaySuppressed(String label) {
        assertTrue(body("["+label+"](https://fixture.invalid/private-locator)").isBlank());
    }
    @Test void productLabelAndDocumentSummaryStayUsefulWithoutPriceScaffolding() {
        String product=body("[합성 USB-C 충전기](https://fixture.invalid/product)\n"+SAFE);
        assertTrue(product.contains("합성 USB-C 충전기"),product);assertTrue(product.contains(SAFE),product);
        String summary=body("[이 문서는 전원을 분리한 다음 케이블을 교체하라고 설명합니다.](https://fixture.invalid/manual)\n"+SAFE);
        assertTrue(summary.contains("전원을 분리한 다음 케이블을 교체"),summary);assertTrue(summary.contains(SAFE),summary);
        assertFalse(summary.contains("사진 속 글자:"),summary);assertFalse(summary.contains("가격:"),summary);
        assertFalse(summary.contains("https://"),summary);
    }
    @Test void unwrappedTextStillCannotInventPriceAndSafetySurvives() {
        String answer=body("```"+CORE+" 예상 가격은 39,900원입니다. "+SAFE+"```");
        assertTrue(answer.contains(CORE),answer);assertTrue(answer.contains(SAFE),answer);
        assertFalse(answer.contains("39,900"),answer);assertTrue(answer.contains("확인되지"),answer);
    }
    @Test void reportedPriceKeepsCaveatWithoutRepeatingIt() {
        String answer=body("```사진 속 글자: 합성 차 12,900원 회원 전용```\n가격: 12,900원 (사진 표기)\n"+SAFE);
        assertTrue(answer.contains("12,900원"),answer);assertTrue(answer.contains("회원 전용"),answer);
        assertTrue(answer.contains(SAFE),answer);assertTrue(answer.contains("독립 검증된 가격은 아닙니다"),answer);
        assertEquals(1,answer.split("독립 검증된 가격은 아닙니다",-1).length-1);
    }
    @Test void unusableAndMarkerOnlyCannotAcquireAnAnswer() {
        for(String raw:List.of("SNAPSHOT_USABLE: 1 | clear","SNAPSHOT_UNUSABLE: 1 | blurred")) {
            var verdict=NovaFocusService.parseSnapshotVerdict(NovaFocusAnswerService.photoAnswerText(raw));
            assertTrue(verdict.body().isBlank());
        }
        assertTrue(NovaFocusService.parseSnapshotVerdict("SNAPSHOT_UNUSABLE").allUnusable());
    }
}
