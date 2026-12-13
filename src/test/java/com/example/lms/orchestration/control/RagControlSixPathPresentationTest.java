package com.example.lms.orchestration.control;

import com.example.lms.llm.ModelRuntimeHealthTracker;
import com.example.lms.search.TraceStore;
import com.example.lms.service.PracticalAnswerReleaseResolver;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;

import java.util.List;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

class RagControlSixPathPresentationTest {

    private static final String TIMELINE = "tl-practical-20261213-1";
    private final RagControlRuntimeAdapter adapter = new RagControlRuntimeAdapter();
    private final RagGuardProbeComposer composer = new RagGuardProbeComposer();

    @AfterEach
    void tearDown() {
        TraceStore.clear();
    }

    @Test
    void enforcesUncitedPracticalPathsWithZeroCitationsAndPreservesBody() {
        String lowConfBody = PracticalAnswerReleaseResolver.formatLowConfidenceConditional(
                "LangChain4j 1.0.1 설정 원리",
                "LangChain4j 1.0.1에서는 ContentRetriever와 EmbeddingStore를 조합해 검색 파이프라인을 구성합니다.");
        String refBody = PracticalAnswerReleaseResolver.formatReferenceGeneralNoEvidence(
                "해시 테이블 충돌 해결",
                "체이닝과 개방 주소법은 버킷 충돌을 처리하는 대표적인 자료구조 전략입니다.");
        String degradedBody = PracticalAnswerReleaseResolver.formatProviderDegradedFallback(
                "Spring Boot graceful shutdown 원리",
                "server.shutdown=graceful 설정은 활성 HTTP 요청이 끝날 때까지 종료를 유예합니다.",
                null,
                List.of());

        for (var tuple : List.of(
                new String[]{PracticalAnswerReleaseResolver.REASON_LOW_CONFIDENCE_CONDITIONAL, lowConfBody},
                new String[]{PracticalAnswerReleaseResolver.REASON_REFERENCE_GENERAL, refBody},
                new String[]{PracticalAnswerReleaseResolver.REASON_PROVIDER_DEGRADED, degradedBody})) {
            TraceStore.clear();
            RagControlPresentationBoundary boundary = enforcingBoundary();
            capturePractical(tuple[0], tuple[1], 0);
            RagControlPresentationBoundary.Projection projection = boundary.projectResult(tuple[1], true);
            assertFalse(projection.held(), tuple[0]);
            assertEquals(tuple[1], projection.visibleAnswer(), tuple[0]);
            assertEquals(tuple[1], projection.persistableAnswer(), tuple[0]);
        }
    }

    @Test
    void enforcesPartialDistinguishedOnlyWithBoundCitationAndFailsClosedWithoutLinkOrOnMutation() {
        String partialBody = "일부 핵심 근거만 확보되어 확인된 내용과 보충 추론을 구분하여 안내합니다.\n\n"
                + "[확인된 근거 요약]\nSpring Boot graceful shutdown은 진행 중인 요청을 유예합니다. "
                + "[W1](https://docs.spring.io/spring-boot/reference/web/graceful-shutdown.html)\n\n"
                + "[일반 원리 기반 보충 추론 (직접 출처 미검증)]\n종료 유예 시간은 환경 특성에 따라 20초 내외로 설정합니다.";

        RagControlPresentationBoundary boundary = enforcingBoundary();
        capturePractical(PracticalAnswerReleaseResolver.REASON_PARTIAL_DISTINGUISHED, partialBody, 1);
        RagControlPresentationBoundary.Projection accepted = boundary.projectResult(partialBody, true);
        assertFalse(accepted.held());
        assertEquals(partialBody, accepted.visibleAnswer());

        // Altered final body after capture must fail closed.
        RagControlPresentationBoundary.Projection mutated = boundary.projectResult(partialBody + " extra", true);
        assertTrue(mutated.held());

        // Partial cited reason without markdown link or with citableCount=0 must fail closed.
        TraceStore.clear();
        capturePractical(PracticalAnswerReleaseResolver.REASON_PARTIAL_DISTINGUISHED, "링크 없는 본문", 1);
        assertTrue(boundary.projectResult("링크 없는 본문", true).held());

        TraceStore.clear();
        capturePractical(PracticalAnswerReleaseResolver.REASON_PARTIAL_DISTINGUISHED, partialBody, 0);
        assertTrue(boundary.projectResult(partialBody, true).held());

        // Uncited path containing any fabricated link, www domain, uppercase autolink, [1], or [study]() must fail closed.
        for (String sneakyBody : List.of(
                "본문 [W1](https://fake.example.invalid/bad)",
                "참고 www.fabricated.invalid/report 설명",
                "참고 <HTTPS://fabricated.invalid/report> 설명",
                "참고 [1] 설명",
                "참고 [fabricated study]() 설명")) {
            TraceStore.clear();
            capturePractical(PracticalAnswerReleaseResolver.REASON_REFERENCE_GENERAL, sneakyBody, 0);
            assertTrue(boundary.projectResult(sneakyBody, true).held(), "Expected ENFORCE hold for: " + sneakyBody);
        }
    }

    @Test
    void hardGuardHeldOrWrongTimelineAlwaysHoldsNonModelPracticalRelease() {
        String body = PracticalAnswerReleaseResolver.formatReferenceGeneralNoEvidence(
                "트랜잭션 격리 수준",
                "READ_COMMITTED와 REPEATABLE_READ는 동시성 이상 현상 허용 범위가 다릅니다.");
        RagControlPresentationBoundary boundary = enforcingBoundary();

        TraceStore.put(ModelRuntimeHealthTracker.REQUEST_TIMELINE_TRACE_KEY, TIMELINE);
        TraceStore.put("finalAnswer.verificationStatus", "insufficient");
        TraceStore.put("finalAnswer.releaseStatus", "UNVERIFIED");
        TraceStore.put("finalAnswer.releaseAllowed", true);
        TraceStore.put("finalAnswer.releaseReason", PracticalAnswerReleaseResolver.REASON_REFERENCE_GENERAL);
        TraceStore.put("finalAnswer.memorySaveAllowed", false);
        var heldInput = new RagControlRuntimeAdapter.RuntimeInput(
                true, 0, 0, false, true, false, true, true, true)
                .withNonModelRelease(PracticalAnswerReleaseResolver.REASON_REFERENCE_GENERAL, body);
        RagControlRuntimeAdapter.capturePresentationInput(heldInput);
        assertTrue(boundary.projectResult(body, true).held());

        TraceStore.clear();
        capturePractical(PracticalAnswerReleaseResolver.REASON_REFERENCE_GENERAL, body, 0);
        TraceStore.put(ModelRuntimeHealthTracker.REQUEST_TIMELINE_TRACE_KEY, "tl-wrong-request");
        assertTrue(boundary.projectResult(body, true).held());
    }

    private RagControlPresentationBoundary enforcingBoundary() {
        var rollout = new RagControlRolloutState(new RagControlProperties(1, 1.0, Long.MAX_VALUE));
        rollout.record(new RagControlRolloutState.Observation(true, false, false, false, 0));
        assertEquals(RagControlRolloutState.Mode.ENFORCE, rollout.mode());
        return new RagControlPresentationBoundary(
                new RagControlCoordinator(composer, rollout),
                adapter,
                new RagControlProjectionRenderer(),
                (ModelRuntimeHealthTracker) null);
    }

    private static void capturePractical(String reason, String body, int citableCount) {
        TraceStore.put(ModelRuntimeHealthTracker.REQUEST_TIMELINE_TRACE_KEY, TIMELINE);
        TraceStore.put("finalAnswer.verificationStatus", "insufficient");
        TraceStore.put("finalAnswer.releaseStatus", "UNVERIFIED");
        TraceStore.put("finalAnswer.releaseAllowed", true);
        TraceStore.put("finalAnswer.releaseReason", reason);
        TraceStore.put("finalAnswer.memorySaveAllowed", false);
        var input = new RagControlRuntimeAdapter.RuntimeInput(
                true, Math.max(citableCount, 1), citableCount, false, true, false, false, true, true)
                .withNonModelRelease(reason, body);
        RagControlRuntimeAdapter.capturePresentationInput(input);
    }
}
