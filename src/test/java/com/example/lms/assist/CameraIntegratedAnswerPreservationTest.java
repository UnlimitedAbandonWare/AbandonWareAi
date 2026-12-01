package com.example.lms.assist;

import org.junit.jupiter.api.Test;
import java.util.List;
import static org.junit.jupiter.api.Assertions.*;

/** Frozen synthetic acceptance: source formatter only, no camera/provider/search. */
class CameraIntegratedAnswerPreservationTest {
    private static final String WARNING="경고: 젖은 손으로 플러그를 만지지 마세요.";
    private static final String REFERENCE="참고 자료:\n- [자료](https://example.test/manual)\n";
    @Test void normalSafetyBulletAfterReferencesSurvivesGenericAnswerProjection() {
        String result=NovaFocusAnswerService.userAnswerText("충전기를 확인하세요.\n"+REFERENCE+"- "+WARNING,true);
        assertTrue(result.contains(WARNING),result);assertFalse(result.contains("https://"),result);
    }
    @Test void normalSafetyBulletAfterReferencesSurvivesPhotoAnswerProjection() {
        String result=NovaFocusAnswerService.photoAnswerText("SNAPSHOT_USABLE: 1 | fixture\n핵심: 충전기입니다.\n"+REFERENCE+"- "+WARNING);
        assertTrue(result.contains(WARNING),result);assertFalse(result.contains("https://"),result);
    }
    @Test void purchaseRelatedVoltageAndModelNumberRemainSafetyAdviceRatherThanPrice() {
        String safety="구매 전 220V 정격과 모델 X100을 확인하세요.";
        String result=NovaFocusAnswerService.photoAnswerText("SNAPSHOT_USABLE: 1 | fixture\n핵심: 충전기입니다.\n사진 속 글자: USB-C\n"+safety);
        assertTrue(result.contains(safety),result);assertFalse(result.contains("가격: 확인되지"),result);
    }
    @Test void photoPriceWithoutTranscriptionIsWithheldWhileUsefulAnswerRemains() {
        String result=NovaFocusAnswerService.photoAnswerText("SNAPSHOT_USABLE: 1 | fixture\n핵심: 충전기입니다.\n사진 속 글자: USB-C\n예상 가격 39,900원입니다.");
        assertTrue(result.contains("충전기"),result);assertFalse(result.contains("39,900"),result);
        assertTrue(result.contains("확인되지 않았습니다"),result);
    }
    @Test void visiblePriceAndMembershipConditionSurviveTogether() {
        String condition="가격: 12,900원 (사진 표기, 회원 전용)";
        String result=NovaFocusAnswerService.photoAnswerText("SNAPSHOT_USABLE: 1 | fixture\n핵심: 회원 가격표입니다.\n사진 속 글자: 회원 전용 12,900원\n"+condition);
        assertTrue(result.contains(condition),result);assertTrue(result.contains("회원 전용"),result);
    }
    @Test void sharedPhotoInstructionAllowsExplicitDetailAndQuestionRelevantPrice() {
        String instruction=NovaFocusAnswerService.PHOTO_ANSWER_INSTRUCTION;
        assertTrue(instruction.matches("(?s).*(?:자세히|상세).*"),"shared photo contract needs explicit detail opt-in");
        assertTrue(instruction.matches("(?s).*가격.*(?:요청|묻|질문에 필요).*"),"price/OCR scaffold must be question relevant");
    }
    @Test void urlComplaintDefinitionAndDocumentIntentRemainDistinctInCurrentContract() {
        String instruction=NovaFocusService.snapshotInstruction(List.of());
        for(String clause:List.of("복구 요청","용어 정의","정상 질문","URL 문서","실제 제공되거나 확인된 본문"))
            assertTrue(instruction.contains(clause),clause);
        String definition="URL은 문서 위치를 나타내는 주소입니다.";
        String summary="문서 핵심은 전원을 끈 뒤 케이블을 연결하라는 것입니다.";
        assertEquals(definition,NovaFocusAnswerService.userAnswerText(definition,true));
        assertEquals(summary,NovaFocusAnswerService.userAnswerText(summary,true));
    }
}
