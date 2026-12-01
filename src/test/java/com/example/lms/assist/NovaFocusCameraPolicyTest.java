package com.example.lms.assist;

import java.util.List;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

/** Photo-only instructions shared by the direct vision and existing multi-image paths. */
class NovaFocusCameraPolicyTest {
    @Test void describesVisibleCuesWithoutPersonalOrInterviewInferences() {
        String instruction=NovaFocusService.snapshotInstruction(List.of(
            new NovaFocusState.SnapImage("phone","synthetic","image/jpeg")));
        for(String rule:List.of("눈에 보이는 자세", "손동작", "사물", "신원", "감정", "속마음", "면접 평가", "단정하지"))
            assertTrue(instruction.contains(rule),"missing photo observation boundary: "+rule);
        assertTrue(instruction.contains("이후 질문"),"later lens or question instructions retain the boundary");
    }

    @Test void preservesIndependentPhotoVerdictsWithoutExposingSourceLabels() {
        String instruction=NovaFocusService.snapshotInstruction(List.of(
            new NovaFocusState.SnapImage("phone","synthetic-one","image/jpeg"),
            new NovaFocusState.SnapImage("watch","synthetic-two","image/jpeg")));
        for(String contract:List.of("사진 2장", "SNAPSHOT_USABLE", "SNAPSHOT_UNUSABLE", "1부터", "독립적으로", "하나도 없으면"))
            assertTrue(instruction.contains(contract),"photo verdict contract: "+contract);
        assertFalse(instruction.contains("phone"));assertFalse(instruction.contains("watch"));
        assertFalse(instruction.contains("synthetic-one"));
    }
}
