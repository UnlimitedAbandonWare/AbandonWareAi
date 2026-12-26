package com.example.lms.orchestration.control;

import com.example.lms.llm.ModelRuntimeHealthTracker;
import com.example.lms.search.TraceStore;
import org.junit.jupiter.api.Test;

import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

class RagControlHoldNoticeTest {
    private static final String DRAFT = "Unreleased synthetic answer [W1]";
    private static final String REJECTED =
            "찾은 자료로 답변의 핵심 주장을 확인하지 못했습니다. 확인할 사실을 한 가지로 좁히거나, 기준이 되는 원문이나 공식 출처를 알려 주세요.";
    private static final String INCONSISTENT =
            "검증 단계의 판정이 서로 달라 답변을 확정할 수 없습니다. 우선 확인할 사실이나 기준으로 삼을 자료를 알려 주세요.";
    private static final String UNKNOWN =
            "이번 요청에서는 검증 결과를 확인하지 못했습니다. 잠시 뒤 다시 시도하거나 확인할 자료를 함께 보내 주세요.";

    @Test
    void distinguishesVerificationReasonsInVisibleAndPersistableHold() {
        assertHold(releaseHold("diagnosis_unconfirmed"),
                "지금 주신 정보만으로는 병명을 확정할 수 없습니다. 증상이 언제 시작됐고 어떻게 달라졌는지 의료진에게 설명하고 진료를 받아 주세요.");
        assertHold(releaseHold("verification_rejected"), REJECTED);
        assertHold(releaseHold("verification_state_inconsistent"), INCONSISTENT);
        assertHold(releaseHold("verification_insufficient"),
                "찾은 자료만으로는 질문에 답할 만큼 근거가 충분하지 않습니다. 대상이나 시점을 좁혀 주시거나 확인할 원문 링크를 알려 주세요.");
        assertHold(releaseHold("claim_source_binding_unresolved"),
                "답변의 주장과 출처를 근거 문장까지 연결해 확인하지 못했습니다. 확인할 항목과 해당 원문 링크를 알려 주시면 그 범위에서 다시 살펴볼 수 있습니다.");
        assertHold(releaseHold("verification_partial_withheld"),
                "답변의 일부만 근거로 확인됐으며, 확인한 범위만 따로 공개할 조건을 충족하지 못했습니다.");
        assertHold(releaseHold("verification_outcome_unknown"), UNKNOWN);
    }

    @Test
    void distinguishesDirectUnknownFromProjectionFailureAndUnclassifiedHold() {
        assertHold(hold("verification_outcome_missing", List.of()), UNKNOWN);
        assertHold(hold("control_projection_failed", List.of()),
                RagControlPresentationBoundary.CONTROL_FAILURE_NOTICE);
        assertHold(releaseHold("unclassified_release"), RagControlProjectionRenderer.heldNotice());
    }

    @Test
    void runtimeAdapterPreservesOnlyRecognizedReleaseReasons() {
        var adapter = new RagControlRuntimeAdapter();
        var input = new RagControlRuntimeAdapter.RuntimeInput(true, 3, 3, false,
                true, false, true, true, true);
        try {
            for (String reason : List.of("diagnosis_unconfirmed", "claim_source_binding_unresolved", "verification_partial_withheld",
                    "unclassified_release")) {
                TraceStore.put("finalAnswer.releaseReason", reason);
                var finding = adapter.collect(input, null, List.of(), List.of()).stream()
                        .filter(value -> value.stage() == RagControlFinding.Stage.PROMPT_EVIDENCE)
                        .findFirst().orElseThrow();
                assertEquals("unclassified_release".equals(reason) ? null : reason,
                        finding.evidence().get("releaseReason"));
            }
        } finally {
            TraceStore.clear();
        }
    }

    @Test
    void preservesOnlyMatchingServerGeneratedRecommendationHoldNotice() {
        var input = new RagControlRuntimeAdapter.RuntimeInput(true, 1, 0, false,
                true, false, true, true, true);
        var coordinator = new RagControlCoordinator(new RagGuardProbeComposer(), new RagControlRolloutState());
        var boundary = new RagControlPresentationBoundary(coordinator, new RagControlRuntimeAdapter(),
                new RagControlProjectionRenderer(), (ModelRuntimeHealthTracker) null);
        RagControlRuntimeAdapter.capturePresentationInput(input);
        try {
            TraceStore.put("finalAnswer.releaseReason", "claim_source_binding_unresolved");
            RagControlPresentationBoundary.captureClaimSourceHoldNotice("리세나");
            String notice = "‘리세나’에 대한 추천은 원문 근거로 확인하지 못했어요.";
            var held = boundary.projectResult(notice, true);
            assertTrue(held.held());
            assertEquals(notice, held.visibleAnswer());
            assertEquals(notice, held.persistableAnswer());
            assertFalse(boundary.projectResult(notice + "\n" + DRAFT, true).visibleAnswer().contains(DRAFT));
            RagControlPresentationBoundary.captureClaimSourceHoldNotice("[W1](https://example.org/)");
            assertFalse(boundary.projectResult(notice, true).visibleAnswer().contains("리세나"));
        } finally {
            TraceStore.clear();
        }
    }

    @Test
    void reportsUnresolvedIdentityWhileWithholdingTheUnverifiedDraft() {
        var input = new RagControlRuntimeAdapter.RuntimeInput(true, 4, 0, false,
                false, false, true, true, true);
        var coordinator = new RagControlCoordinator(new RagGuardProbeComposer(), new RagControlRolloutState());
        var boundary = new RagControlPresentationBoundary(coordinator, new RagControlRuntimeAdapter(),
                new RagControlProjectionRenderer(), (ModelRuntimeHealthTracker) null);
        RagControlRuntimeAdapter.capturePresentationInput(input);
        try {
            TraceStore.put("finalAnswer.releaseReason", "unresolved_identity_clarification_required");
            TraceStore.put("finalAnswer.releaseStatus", "UNVERIFIED");
            TraceStore.put("finalAnswer.releaseAllowed", true);
            TraceStore.put("finalAnswer.memorySaveAllowed", false);

            String notice = "현재 자료로는 정확한 대상을 확인하지 못했어요. 다른 표기나 번역명일 수 있어요.";
            var held = boundary.projectResult(DRAFT, true);
            assertTrue(held.held());
            assertTrue(held.identityClarificationNotice());
            assertEquals(notice, held.visibleAnswer());
            assertEquals(notice, held.persistableAnswer());
            assertFalse(held.visibleAnswer().contains(DRAFT));

            TraceStore.put("finalAnswer.memorySaveAllowed", true);
            assertFalse(boundary.projectResult(DRAFT, true).identityClarificationNotice());
            TraceStore.put("finalAnswer.memorySaveAllowed", false);
            RagControlRuntimeAdapter.capturePresentationInput(new RagControlRuntimeAdapter.RuntimeInput(
                    true, 4, 1, false, false, false, true, true, true));
            assertFalse(boundary.projectResult(DRAFT, true).identityClarificationNotice());
            RagControlRuntimeAdapter.capturePresentationInput(input);
            TraceStore.put("finalAnswer.releaseReason", "claim_source_binding_unresolved");
            assertFalse(boundary.projectResult(DRAFT, true).identityClarificationNotice());
        } finally {
            TraceStore.clear();
        }
    }

    @Test
    void preservesTheNormalBodyForAnAllowedPlan() {
        var plan = new RagActionPlan(RagActionPlan.Action.CONTINUE, false, true, false, false,
                "verification_accepted", List.of(), RagControlRolloutState.Mode.SHADOW, 0, false);
        String rendered = new RagControlProjectionRenderer().append(DRAFT, true, plan);
        assertTrue(rendered.startsWith(DRAFT));
        assertFalse(plan.shouldStop());
    }

    @Test
    void explainsProjectionFailureWhenAnExistingHardGuardIsAlreadyHolding() {
        var input = new RagControlRuntimeAdapter.RuntimeInput(true, 1, 1, false,
                true, false, true, true, true);
        var adapter = mock(RagControlRuntimeAdapter.class);
        when(adapter.collect(input, (ModelRuntimeHealthTracker) null))
                .thenThrow(new IllegalStateException("Synthetic projection failure"));
        var coordinator = new RagControlCoordinator(new RagGuardProbeComposer(), new RagControlRolloutState());
        var boundary = new RagControlPresentationBoundary(coordinator, adapter,
                new RagControlProjectionRenderer(), (ModelRuntimeHealthTracker) null);

        RagControlRuntimeAdapter.capturePresentationInput(input);
        try {
            var projection = boundary.projectResult(DRAFT, true);
            assertTrue(projection.held());
            assertTrue(projection.plan().hardGuardLocked());
            assertTrue(projection.plan().shouldStop());
            assertEquals(RagControlPresentationBoundary.CONTROL_FAILURE_NOTICE, projection.visibleAnswer());
            assertEquals(projection.visibleAnswer(), projection.persistableAnswer());
        } finally {
            TraceStore.clear();
        }
    }

    private static void assertHold(RagActionPlan plan, String expectedNotice) {
        var projection = RagControlPresentationBoundary.Projection.failClosed(plan);
        String rendered = new RagControlProjectionRenderer().append(DRAFT, true, plan);
        assertTrue(projection.held());
        assertEquals(expectedNotice, projection.visibleAnswer());
        assertEquals(expectedNotice, projection.persistableAnswer());
        assertFalse(projection.visibleAnswer().contains(RagControlProjectionRenderer.TABLE_MARKER));
        assertFalse(rendered.contains(DRAFT));
        assertTrue(RagControlPresentationBoundary.safeHeldProjection(rendered, plan));
    }

    private static RagActionPlan releaseHold(String releaseReason) {
        String reason = "existing_release_guard_hold";
        var finding = new RagControlFinding("synthetic-release-guard", RagControlFinding.Stage.PROMPT_EVIDENCE,
                RagControlFinding.FailureClass.CITATION_MISS, RagControlFinding.EvidenceStatus.VERIFIED,
                RagControlFinding.Authority.HARD_GUARD, RagActionPlan.Action.HOLD, reason, null,
                RagControlFinding.LineageStatus.MISSING, Map.of("releaseReason", releaseReason));
        return hold(reason, List.of(finding));
    }

    private static RagActionPlan hold(String reason, List<RagControlFinding> findings) {
        return new RagActionPlan(RagActionPlan.Action.HOLD, !findings.isEmpty(), false, false, false,
                reason, findings, RagControlRolloutState.Mode.SHADOW, 0, true);
    }
}
