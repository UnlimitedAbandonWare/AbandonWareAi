package com.example.lms.service.rag;

import com.example.lms.guard.GuardProfileProps;
import com.example.lms.service.rag.guard.EvidenceGate;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;

import java.util.List;

import static org.junit.jupiter.api.Assertions.*;

class FollowUpEvidencePromotionTest {

    private EvidenceGate memoryProfileGate() {
        EvidenceGate gate = new EvidenceGate(0.30, 0.25, 0.6, 0.8, false);
        GuardProfileProps props = new GuardProfileProps();
        props.setProfile("PROFILE_MEMORY");
        ReflectionTestUtils.setField(gate, "guardProfileProps", props);
        return gate;
    }

    @Test
    void filtersInterrogativeStopwordsSoFollowUpCoverageRecognizesRelevantEvidence() {
        EvidenceGate gate = memoryProfileGate();

        // Anchored Turn 2 query includes interrogative/noise words ("좋은", "누구냐");
        // relevant snippet mentions "베스나" and "조화".
        assertTrue(gate.hasSufficientCoverage(
                "베스나 조화가 좋은 캐릭터는 누구냐?",
                List.of("원신 베스나는 별 확산 파티에서 조화 파트너로 스커크를 활용한다."),
                List.of(),
                List.of(),
                true));

        assertTrue(gate.hasSufficientCoverage(
                "Transactional 전파 속성은?",
                List.of("Spring @Transactional의 propagation 전파 옵션에는 REQUIRED가 있다."),
                List.of(),
                List.of(),
                true));
    }

    @Test
    void unrelatedNoiseDocumentsStillFailEvidenceGate() {
        EvidenceGate gate = memoryProfileGate();

        assertFalse(gate.hasSufficientCoverage(
                "베스나 조화가 좋은 캐릭터는 누구냐?",
                List.of("오늘 서울의 최고 기온은 18도이며 맑은 날씨가 이어집니다."),
                List.of(),
                List.of(),
                true));
    }
}
