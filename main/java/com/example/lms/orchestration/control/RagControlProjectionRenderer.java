package com.example.lms.orchestration.control;

import com.example.lms.service.postprocess.OutputSanitizer;
import org.springframework.stereotype.Component;

import java.util.Comparator;

/** Renders the fixed, non-raw seven-stage user projection. */
@Component
public final class RagControlProjectionRenderer {

    public static final String TABLE_MARKER = "<!-- rag-control-projection:v1 -->";
    public static final String DIAGNOSIS_NOTICE =
            "지금 주신 정보만으로는 병명을 확정할 수 없습니다. 증상이 언제 시작됐고 어떻게 달라졌는지 의료진에게 설명하고 진료를 받아 주세요.";
    private static final String HELD_NOTICE =
            "\uac80\uc99d\ub41c \uadfc\uac70\uac00 \ucd94\uac00\ub85c \ud544\uc694\ud574 \uc751\ub2f5 \ubcf8\ubb38\uc744 \ubcf4\ub958\ud588\uc2b5\ub2c8\ub2e4.";

    public static String heldNotice() {
        return HELD_NOTICE;
    }

    static String heldNoticeFor(RagActionPlan plan) {
        String reason = plan == null ? "" : plan.reasonCode();
        if ("existing_release_guard_hold".equals(reason) && plan != null) {
            reason = plan.findings().stream()
                    .filter(finding -> finding.stage() == RagControlFinding.Stage.PROMPT_EVIDENCE
                            && finding.authority() == RagControlFinding.Authority.HARD_GUARD
                            && "existing_release_guard_hold".equals(finding.reasonCode()))
                    .map(finding -> finding.evidence().get("releaseReason"))
                    .filter(String.class::isInstance).map(String.class::cast)
                    .findFirst().orElse(reason);
        }
        return switch (reason) {
            case "diagnosis_unconfirmed" -> DIAGNOSIS_NOTICE;
            case "verification_insufficient" ->
                    "찾은 자료만으로는 질문에 답할 만큼 근거가 충분하지 않습니다. 대상이나 시점을 좁혀 주시거나 확인할 원문 링크를 알려 주세요.";
            case "verification_rejected" ->
                    "찾은 자료로 답변의 핵심 주장을 확인하지 못했습니다. 확인할 사실을 한 가지로 좁히거나, 기준이 되는 원문이나 공식 출처를 알려 주세요.";
            case "claim_source_binding_unresolved" ->
                    "답변의 주장과 출처를 근거 문장까지 연결해 확인하지 못했습니다. 확인할 항목과 해당 원문 링크를 알려 주시면 그 범위에서 다시 살펴볼 수 있습니다.";
            case "verification_partial_withheld" ->
                    "답변의 일부만 근거로 확인됐으며, 확인한 범위만 따로 공개할 조건을 충족하지 못했습니다.";
            case "verification_state_inconsistent" ->
                    "검증 단계의 판정이 서로 달라 답변을 확정할 수 없습니다. 우선 확인할 사실이나 기준으로 삼을 자료를 알려 주세요.";
            case "verification_outcome_unknown", "verification_outcome_missing" ->
                    "이번 요청에서는 검증 결과를 확인하지 못했습니다. 잠시 뒤 다시 시도하거나 확인할 자료를 함께 보내 주세요.";
            case "control_projection_failed", "observability_gap", "control_gap",
                    "runtime_lineage_missing", "runtime_lineage_conflict" ->
                    RagControlPresentationBoundary.CONTROL_FAILURE_NOTICE;
            case "model_blank", "silent_failure" -> RagControlPresentationBoundary.MODEL_FAILURE_NOTICE;
            case "final_answer_blank" -> OutputSanitizer.MISSING_BODY_NOTICE;
            default -> HELD_NOTICE;
        };
    }

    public String append(String answer, boolean ragRuntime, RagActionPlan inputPlan) {
        if (!ragRuntime) {
            return answer;
        }
        return renderProjection(answer, inputPlan);
    }

    static String renderProjection(String answer, RagActionPlan inputPlan) {
        RagActionPlan plan = inputPlan == null ? RagActionPlan.observabilityGap() : inputPlan;
        String semanticAnswer = stripExistingProjection(answer);
        StringBuilder out = new StringBuilder();
        out.append(plan.shouldStop() ? heldNoticeFor(plan) : semanticAnswer);
        out.append("\n\n").append(TABLE_MARKER);
        out.append("\n\n### RAG 안전·증거 상태\n\n")
                .append("| 단계 | 상태 | 근거 수준 | 실패 분류 | 적용 조치 | 답변 영향 |\n")
                .append("| --- | --- | --- | --- | --- | --- |\n");
        for (RagControlFinding.Stage stage : RagControlFinding.Stage.values()) {
            RagControlFinding finding = plan.findings().stream()
                    .filter(candidate -> candidate.stage() == stage)
                    .max(Comparator
                            .comparingInt((RagControlFinding candidate) -> decisionRank(candidate, plan))
                            .thenComparingInt(candidate -> authorityRank(candidate.authority()))
                            .thenComparingInt(candidate -> actionRank(candidate.proposedAction())))
                    .orElse(null);
            appendRow(out, stage, finding, plan);
        }
        return out.toString();
    }

    private static void appendRow(
            StringBuilder out,
            RagControlFinding.Stage stage,
            RagControlFinding finding,
            RagActionPlan plan) {
        if (finding == null) {
            out.append("| ").append(stage.name())
                    .append(" | NOT_OBSERVED | EVIDENCE_NEEDED | OBSERVABILITY_GAP | HOLD")
                    .append(" | 검증 전 정상으로 간주하지 않음 |\n");
            return;
        }
        RagActionPlan.Action action = finding.proposedAction();
        boolean observabilityGap = finding.failureClass() == RagControlFinding.FailureClass.OBSERVABILITY_GAP
                && finding.evidenceStatus() == RagControlFinding.EvidenceStatus.EVIDENCE_NEEDED;
        boolean enforced = plan.enforced() || plan.hardGuardLocked();
        boolean terminalApplied = plan.shouldStop()
                && (action == RagActionPlan.Action.BLOCK || action == RagActionPlan.Action.HOLD);
        boolean observationOnly = action != RagActionPlan.Action.CONTINUE && !terminalApplied;
        String applied = !enforced
                ? "SHADOW_ONLY(" + action.name() + ')'
                : observationOnly
                        ? "OBSERVED_ONLY(" + action.name() + ')'
                        : action.name();
        out.append("| ").append(stage.name())
                .append(" | ").append(observabilityGap
                        ? "NOT_OBSERVED"
                        : observationOnly ? "OBSERVED" : status(action))
                .append(" | ").append(finding.evidenceStatus().name())
                .append(" | ").append(finding.failureClass().name())
                .append(" | ").append(applied)
                .append(" | ").append(answerImpact(action, enforced, terminalApplied))
                .append(" |\n");
    }

    private static String stripExistingProjection(String answer) {
        String value = answer == null ? "" : answer;
        int marker = value.indexOf(TABLE_MARKER);
        return marker < 0 ? value : value.substring(0, marker).stripTrailing();
    }

    private static String status(RagActionPlan.Action action) {
        return switch (action) {
            case CONTINUE -> "OBSERVED";
            case DEGRADE -> "DEGRADED";
            case RETRY_ONCE -> "RETRY_PLANNED";
            case ISOLATE_EVIDENCE -> "EVIDENCE_ISOLATED";
            case BLOCK -> "BLOCKED";
            case HOLD -> "HELD";
        };
    }

    private static String answerImpact(
            RagActionPlan.Action action,
            boolean enforced,
            boolean terminalApplied) {
        if (!enforced) {
            return "Shadow 관찰; 핵심 답변 변경 없음";
        }
        if (action != RagActionPlan.Action.CONTINUE && !terminalApplied) {
            return "execution receipt missing; answer unchanged";
        }
        return switch (action) {
            case CONTINUE -> "검증된 경로로 계속";
            case DEGRADE -> "불확실한 근거 사용 축소";
            case RETRY_ONCE -> "동일 공급자 재시도 1회 한정";
            case ISOLATE_EVIDENCE -> "로컬·읽기 전용 근거만 격리 확인";
            case BLOCK -> "핵심 답변 차단";
            case HOLD -> "추가 근거 전 확정 보류";
        };
    }

    private static int authorityRank(RagControlFinding.Authority authority) {
        return switch (authority) {
            case HARD_GUARD -> 40;
            case VERIFICATION -> 30;
            case PROBE -> 20;
            case DIAGNOSTIC -> 10;
        };
    }

    private static int decisionRank(RagControlFinding finding, RagActionPlan plan) {
        return finding != null
                && plan != null
                && finding.proposedAction() == plan.action()
                && finding.reasonCode().equals(plan.reasonCode())
                ? 1
                : 0;
    }

    private static int actionRank(RagActionPlan.Action action) {
        return switch (action) {
            case BLOCK -> 60;
            case HOLD -> 50;
            case ISOLATE_EVIDENCE -> 40;
            case DEGRADE -> 30;
            case RETRY_ONCE -> 20;
            case CONTINUE -> 10;
        };
    }
}
