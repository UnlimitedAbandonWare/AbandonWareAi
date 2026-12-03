package com.example.lms.orchestration.control;

import com.example.lms.llm.ModelRuntimeHealthTracker;
import com.example.lms.search.TraceStore;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

class RagControlPublishedCharacterReleaseTest {
    private static final String TIMELINE = "published-character-test-timeline";
    private static final String REASON = "published_character_excerpt";
    private static final String EXCERPT = "베스나의 나비의 우화는 별 확산 피해를 높인다. [D1]";
    private static final String PROVISIONAL_REASON = "verification_provisional_answer";
    private static final String PROVISIONAL_BODY = "잠정 답변 · 검증 미완료\n\n역할을 확인하면 팀을 조정할 수 있습니다.";
    private final RagControlRuntimeAdapter adapter = new RagControlRuntimeAdapter();
    private final RagGuardProbeComposer composer = new RagGuardProbeComposer();

    @BeforeEach
    void startTrace() {
        TraceStore.put(ModelRuntimeHealthTracker.REQUEST_TIMELINE_TRACE_KEY, TIMELINE);
    }

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @Test
    void releasesTheBoundPublicationAfterRejectionOfTheDraft() {
        var input = input(1, false);
        assertTrue(input.matchesNonModelBody(EXCERPT));
        assertFalse(input.matchesNonModelBody("different body"));

        var plan = compose(input, TIMELINE);
        assertEquals(REASON, plan.reasonCode());
        assertFalse(plan.shouldStop());
    }

    @Test
    void missingCitationWrongRequestOrHardGuardKeepsTheAnswerHeld() {
        assertTrue(compose(input(0, false), TIMELINE).shouldStop());
        assertTrue(compose(input(1, false), "another-request").shouldStop());
        assertTrue(compose(input(1, true), TIMELINE).shouldStop());
    }

    @Test
    void enforcedPresentationKeepsTheBoundVerifiedSubset() {
        String body = "The inspection confirms the recorded identifier is TEST-17.";
        var boundary = enforcingBoundary();
        captureSubset(body, false, 0);

        var projection = boundary.projectResult(body, true);

        assertFalse(projection.held());
        assertEquals(body, projection.visibleAnswer());
        assertEquals(body, projection.persistableAnswer());
        assertEquals("verification_supported_subset", projection.plan().reasonCode());
    }

    @Test
    void enforcedPresentationRejectsAnAlteredOrHardHeldSubset() {
        String body = "The inspection confirms the recorded identifier is TEST-17.";
        var boundary = enforcingBoundary();
        captureSubset(body, false, 0);
        assertTrue(boundary.projectResult("different draft", true).held());

        captureSubset(body, true, 0);
        assertTrue(boundary.projectResult(body, true).held());

        captureSubset(body, false, 1);
        assertTrue(boundary.projectResult(body, true).held());

        String linkedBody = body + " [Source](/record)";
        captureSubset(linkedBody, false, 0);
        assertTrue(boundary.projectResult(linkedBody, true).held());

        captureSubset(body, false, 0);
        TraceStore.put(ModelRuntimeHealthTracker.REQUEST_TIMELINE_TRACE_KEY, "another-request");
        assertTrue(boundary.projectResult(body, true).held());
    }

    @Test
    void boundAttributedSubsetKeepsItsCitationsAtPresentation() {
        var boundary = enforcingBoundary();
        String body = "The compiler initializes component fields after the body. [W1](https://openjdk.org/jeps/395)";
        TraceStore.put("finalAnswer.verificationStatus", "partial");
        var input = new RagControlRuntimeAdapter.RuntimeInput(true, 1, 1, false, true, false, false, true, true);
        for (String reason : List.of("verification_attributed_supported_subset", "verification_cited_supported_subset")) {
            TraceStore.put("factVerifier.attributedRepair.accepted", true);
            RagControlRuntimeAdapter.capturePresentationInput(input.withNonModelRelease(reason, body));
            var projection = boundary.projectResult(body, true);
            assertFalse(projection.held(), reason);
            assertEquals(body, projection.visibleAnswer());
            assertEquals(reason, projection.plan().reasonCode());
            assertTrue(boundary.projectResult(body + " an unverified claim", true).held());
            TraceStore.put("factVerifier.attributedRepair.accepted", false);
            assertTrue(boundary.projectResult(body, true).held());
        }
    }

    @Test
    void enforcedPresentationKeepsTheIndependentProvisionalAnswer() {
        var boundary = enforcingBoundary();
        for (String status : List.of("unknown", "fail_soft", "insufficient", "partial")) {
            captureProvisional(status, false, false, true);

            var projection = boundary.projectResult(PROVISIONAL_BODY, true);

            assertFalse(projection.held(), status);
            assertEquals(PROVISIONAL_BODY, projection.visibleAnswer());
            assertEquals(PROVISIONAL_BODY, projection.persistableAnswer());
            assertEquals(PROVISIONAL_REASON, projection.plan().reasonCode());
            assertEquals(RagActionPlan.Action.DEGRADE, projection.plan().action());
        }
    }

    @Test
    void provisionalAnswerCannotBypassTheHardGuardOrRequestAndBodyBinding() {
        var boundary = enforcingBoundary();
        captureProvisional("unknown", false, false, true);
        assertTrue(boundary.projectResult(PROVISIONAL_BODY + " 변경된 본문", true).held());

        TraceStore.put(ModelRuntimeHealthTracker.REQUEST_TIMELINE_TRACE_KEY, "another-request");
        assertTrue(boundary.projectResult(PROVISIONAL_BODY, true).held());
        TraceStore.put(ModelRuntimeHealthTracker.REQUEST_TIMELINE_TRACE_KEY, TIMELINE);

        captureProvisional("unknown", true, false, true);
        assertTrue(boundary.projectResult(PROVISIONAL_BODY, true).held());
    }

    @Test
    void recoveredFeatureGuidanceRequiresServerProofAndTheSameEvidenceFreeBody() {
        var boundary = enforcingBoundary();
        captureProvisional("rejected", false, false, true);
        TraceStore.put("finalAnswer.originalReleaseReason", "verification_rejected");
        assertTrue(boundary.projectResult(PROVISIONAL_BODY, true).held());

        TraceStore.putInternal("finalAnswer.recoveredFeatureGuidance", true);
        assertFalse(TraceStore.getAll().containsKey("finalAnswer.recoveredFeatureGuidance"));
        var projection = boundary.projectResult(PROVISIONAL_BODY, true);
        assertFalse(projection.held());
        assertEquals(PROVISIONAL_BODY, projection.visibleAnswer());
        assertEquals(PROVISIONAL_REASON, projection.plan().reasonCode());
        assertTrue(boundary.projectResult(PROVISIONAL_BODY + " 변경된 본문", true).held());

        captureProvisional("rejected", false, false, true, 1);
        assertTrue(boundary.projectResult(PROVISIONAL_BODY, true).held());
        captureProvisional("rejected", true, false, true);
        assertTrue(boundary.projectResult(PROVISIONAL_BODY, true).held());
    }

    @Test
    void provisionalAnswerRequiresAnUnverifiedReleaseTupleAndAnUnacceptedVerdict() {
        var boundary = enforcingBoundary();
        for (String status : List.of("rejected", "inconsistent", "not_run", "pass", "corrected")) {
            captureProvisional(status, false, false, true);
            assertTrue(boundary.projectResult(PROVISIONAL_BODY, true).held(), status);
        }

        captureProvisional("unknown", false, true, true);
        assertTrue(boundary.projectResult(PROVISIONAL_BODY, true).held());
        captureProvisional("unknown", false, false, false);
        assertTrue(boundary.projectResult(PROVISIONAL_BODY, true).held());

        captureProvisional("unknown", false, false, true);
        TraceStore.put("finalAnswer.releaseStatus", "APPROVE");
        assertTrue(boundary.projectResult(PROVISIONAL_BODY, true).held());
        TraceStore.put("finalAnswer.releaseStatus", "UNVERIFIED");
        TraceStore.put("finalAnswer.releaseAllowed", false);
        assertTrue(boundary.projectResult(PROVISIONAL_BODY, true).held());
        TraceStore.put("finalAnswer.releaseAllowed", true);
        TraceStore.put("finalAnswer.releaseReason", "claim_source_binding_unresolved");
        assertTrue(boundary.projectResult(PROVISIONAL_BODY, true).held());
        TraceStore.put("finalAnswer.releaseReason", PROVISIONAL_REASON);
        TraceStore.put("finalAnswer.memorySaveAllowed", true);
        assertTrue(boundary.projectResult(PROVISIONAL_BODY, true).held());
    }

    @Test
    void provisionalAnswerWithoutAVerdictRequiresTheOriginalEvidenceFreeRelease() {
        var boundary = enforcingBoundary();
        captureProvisional("not_run", false, false, true);
        for (String reason : List.of("verification_not_required", "general_background_without_verified_evidence")) {
            TraceStore.put("finalAnswer.originalReleaseReason", reason);
            assertEquals(PROVISIONAL_REASON, boundary.projectResult(PROVISIONAL_BODY, true).plan().reasonCode());
            assertFalse(boundary.projectResult(PROVISIONAL_BODY, true).held());
        }

        captureProvisional("not_run", false, false, true, 1);
        assertTrue(boundary.projectResult(PROVISIONAL_BODY, true).held());
        captureProvisional("not_run", false, false, true);
        TraceStore.put("finalAnswer.originalReleaseReason", "verification_rejected");
        assertTrue(boundary.projectResult(PROVISIONAL_BODY, true).held());
    }

    private RagControlPresentationBoundary enforcingBoundary() {
        var rollout = new RagControlRolloutState(new RagControlProperties(1, 1.0, Long.MAX_VALUE));
        rollout.record(new RagControlRolloutState.Observation(true, false, false, false, 0));
        assertEquals(RagControlRolloutState.Mode.ENFORCE, rollout.mode());
        return new RagControlPresentationBoundary(new RagControlCoordinator(composer, rollout), adapter,
                new RagControlProjectionRenderer(), (ModelRuntimeHealthTracker) null);
    }

    private static void captureSubset(String body, boolean hardGuard, int citableCount) {
        TraceStore.put("finalAnswer.verificationStatus", "partial");
        var input = new RagControlRuntimeAdapter.RuntimeInput(true, 1, citableCount, false,
                true, false, hardGuard, true, true).withNonModelRelease("verification_supported_subset", body);
        RagControlRuntimeAdapter.capturePresentationInput(input);
    }

    private static void captureProvisional(
            String status, boolean hardGuard, boolean accepted, boolean verificationRequired) {
        captureProvisional(status, hardGuard, accepted, verificationRequired, 0);
    }

    private static void captureProvisional(
            String status, boolean hardGuard, boolean accepted, boolean verificationRequired, int citableCount) {
        TraceStore.put("finalAnswer.verificationStatus", status);
        TraceStore.put("finalAnswer.releaseStatus", "UNVERIFIED");
        TraceStore.put("finalAnswer.releaseAllowed", true);
        TraceStore.put("finalAnswer.releaseReason", PROVISIONAL_REASON);
        TraceStore.put("finalAnswer.memorySaveAllowed", false);
        boolean known = "partial".equals(status) || "insufficient".equals(status) || "rejected".equals(status);
        var input = new RagControlRuntimeAdapter.RuntimeInput(
                true, citableCount, citableCount, false, known, accepted, hardGuard, true, verificationRequired);
        RagControlRuntimeAdapter.capturePresentationInput(input.withNonModelRelease(PROVISIONAL_REASON, PROVISIONAL_BODY));
    }

    @Test
    void boundedAttemptLedgerOverflowDoesNotHoldPublishedCharacterExcerpt() {
        List<Map<String, Object>> attempts = new ArrayList<>();
        for (int i = 1; i <= 8; i++) {
            attempts.add(Map.of(
                    "timelineId", TIMELINE,
                    "requestHash", "hash:abcdef123456",
                    "logicalCallOrdinal", i,
                    "attemptOrdinal", 1,
                    "attemptTotal", 9,
                    "attemptDropped", 1));
        }
        var plan = composer.compose(adapter.collect(input(1, false), TIMELINE, List.of(), attempts));
        assertEquals(REASON, plan.reasonCode());
        assertFalse(plan.shouldStop());

        List<Map<String, Object>> inconsistent = new ArrayList<>(attempts);
        inconsistent.set(0, Map.of(
                "timelineId", TIMELINE,
                "requestHash", "hash:abcdef123456",
                "logicalCallOrdinal", 1,
                "attemptOrdinal", 1,
                "attemptTotal", 11,
                "attemptDropped", 1));
        assertTrue(composer.compose(adapter.collect(input(1, false), TIMELINE, List.of(), inconsistent)).shouldStop());
    }

    private RagControlRuntimeAdapter.RuntimeInput input(int citableCount, boolean hardGuard) {
        return new RagControlRuntimeAdapter.RuntimeInput(true, 1, citableCount, false,
                true, false, hardGuard, true, true).withNonModelRelease(REASON, EXCERPT);
    }

    private RagActionPlan compose(RagControlRuntimeAdapter.RuntimeInput input, String timeline) {
        return composer.compose(adapter.collect(input, timeline, List.of(), List.of()));
    }
}
