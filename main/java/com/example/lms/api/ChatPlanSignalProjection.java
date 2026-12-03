package com.example.lms.api;

import com.example.lms.dto.ChatStreamEvent;
import com.example.lms.dto.ChatStreamEvent.PlanStageSnapshot;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.StringJoiner;

final class ChatPlanSignalProjection {
    private static final Set<String> WHEN_STATES = Set.of("true", "false", "unknown");
    private static final Set<String> PLAN_STAGES = Set.of(
            "analyze.selfAsk", "expand.queryBurst", "expand.extremeZ",
            "narrow.overdrive.anchor", "retrieve.dynamicChain", "fuse.rrf.weighted",
            "rerank.biEncoder", "rerank.crossEncoder.onnx", "diversity.dpp",
            "prompt.build", "answer.generate");
    private static final Set<String> PLAN_STATUSES = Set.of(
            "executed", "enabled", "declared", "skipped_flag_off",
            "skipped_when_inactive", "skipped_dependency", "skipped_duplicate",
            "failed", "unavailable", "delegated");
    private static final Set<String> PLAN_REASONS = Set.of(
            "duplicate_stage", "no_binding", "caller_owned", "when_not_true",
            "planner_absent", "marker", "no_marker", "selfask_off",
            "no_retrieval_marker", "no_fusion_marker", "biencoder_off",
            "onnx_off", "diversity_off", "stage_error", "dependency_skipped");
    private static final int MAX_STAGES = 32;
    private static final int MAX_STORED_CHARS = 3_000;

    private ChatPlanSignalProjection() {
    }

    static String whenState(Object value) {
        return value instanceof String state && WHEN_STATES.contains(state) ? state : null;
    }

    static String publicActivityMessage(String stage, String publicSearchTargetName) {
        return ChatStreamEvent.StatusSignal.publicActivityMessage(stage, publicSearchTargetName);
    }

    static String publicSearchTargetName(String candidate) {
        return ChatStreamEvent.StatusSignal.sanitizedPublicSearchTargetName(candidate);
    }

    static List<PlanStageSnapshot> stages(Object ledger) {
        if (!(ledger instanceof List<?> rows)) {
            return null;
        }
        if (rows.isEmpty()) {
            return List.of();
        }
        List<PlanStageSnapshot> projected = new ArrayList<>();
        for (Object item : rows) {
            if (projected.size() >= MAX_STAGES) {
                break;
            }
            if (!(item instanceof Map<?, ?> row)
                    || !(row.get("stage") instanceof String stage) || !PLAN_STAGES.contains(stage)
                    || !(row.get("status") instanceof String status) || !PLAN_STATUSES.contains(status)) {
                continue;
            }
            Integer count = row.get("count") instanceof Number n
                    ? (int) Math.max(0L, Math.min(1_000_000L, n.longValue())) : null;
            Long durationMs = row.get("durationMs") instanceof Number n
                    ? Math.max(0L, Math.min(3_600_000L, n.longValue())) : null;
            projected.add(new PlanStageSnapshot(stage, status, count, durationMs, publicReason(row.get("detail"))));
        }
        return projected.isEmpty() ? null : List.copyOf(projected);
    }

    static String encodeStages(Object ledger) {
        var rows = stages(ledger);
        if (rows == null || rows.isEmpty()) return null;
        StringJoiner encoded = new StringJoiner(";");
        for (var row : rows) {
            encoded.add(String.join(",", row.stage(), row.status(),
                    java.util.Objects.toString(row.count(), ""), java.util.Objects.toString(row.durationMs(), ""),
                    java.util.Objects.toString(row.reason(), "")));
        }
        return encoded.length() <= MAX_STORED_CHARS ? encoded.toString() : null;
    }

    static List<PlanStageSnapshot> decodeStages(String encoded) {
        if (encoded == null || encoded.isEmpty() || encoded.length() > MAX_STORED_CHARS) return List.of();
        String[] values = encoded.split(";", -1);
        if (values.length > MAX_STAGES) return List.of();
        List<PlanStageSnapshot> rows = new ArrayList<>();
        for (String value : values) {
            String[] row = value.split(",", -1);
            if (row.length != 5 || !PLAN_STAGES.contains(row[0]) || !PLAN_STATUSES.contains(row[1])
                    || !row[2].matches("[0-9]{0,7}") || !row[3].matches("[0-9]{0,7}")
                    || (!row[4].isEmpty() && !PLAN_REASONS.contains(row[4]))) return List.of();
            Integer count = row[2].isEmpty() ? null : Integer.valueOf(row[2]);
            Long millis = row[3].isEmpty() ? null : Long.valueOf(row[3]);
            if ((count != null && count > 1_000_000) || (millis != null && millis > 3_600_000)) return List.of();
            rows.add(new PlanStageSnapshot(row[0], row[1], count, millis, row[4].isEmpty() ? null : row[4]));
        }
        return List.copyOf(rows);
    }

    private static String publicReason(Object value) {
        if (!(value instanceof String detail)) {
            return null;
        }
        if (PLAN_REASONS.contains(detail)) {
            return detail;
        }
        return detail.startsWith("skipped:") || detail.startsWith("disabled:") ? "dependency_skipped" : null;
    }
}
