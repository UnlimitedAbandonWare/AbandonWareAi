package com.example.lms.plan;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;

class PlanExecutionStageLedgerTest {
    private static final PlanExecutionSpec.StageFlags ALL_ON =
            new PlanExecutionSpec.StageFlags(true, true, true, true, true);

    @Test
    void plainRrfAndLegacyCountsDoNotExecuteTheWeightedStage() {
        PlanExecutionSpec spec = spec("fuse.rrf.weighted");

        PlanExecutionSpec.StageEntry plainRrf = onlyEntry(spec, Map.of(
                "retrieval.fusion.completed.v1", fusionReceipt("RRF", 1, 9)));
        assertEquals(PlanExecutionSpec.StageStatus.DECLARED, plainRrf.status());
        assertEquals("no_fusion_marker", plainRrf.detail());

        PlanExecutionSpec.StageEntry legacyCount = onlyEntry(spec, Map.of("stage.fuse", 9));
        assertEquals(PlanExecutionSpec.StageStatus.DECLARED, legacyCount.status());
        assertEquals("no_fusion_marker", legacyCount.detail());
    }

    @Test
    void weightedRrfTerminalReceiptIsExecutedEvenWhenOutputIsZero() {
        PlanExecutionSpec.StageEntry entry = onlyEntry(spec("fuse.rrf.weighted"), Map.of(
                "retrieval.fusion.completed.v1", fusionReceipt("WEIGHTED_RRF", 2, 0)));

        assertEquals(PlanExecutionSpec.StageStatus.EXECUTED, entry.status());
        assertEquals("retrieval.fusion.completed.v1", entry.evidence());
    }

    @Test
    void lateMatchingReceiptProjectsOnlyItsOwnStageIdentity() {
        PlanExecutionSpec spec = spec("fuse.rrf.weighted");

        PlanExecutionSpec.StageEntry earlyPlain = onlyEntry(spec, Map.of(
                "stage.fuse", fusionReceipt("RRF", 1, 9)));
        assertEquals(PlanExecutionSpec.StageStatus.DECLARED, earlyPlain.status());

        PlanExecutionSpec.StageEntry lateWeighted = onlyEntry(spec, Map.of(
                "stage.fuse", List.of(fusionReceipt("RRF", 1, 9), fusionReceipt("WEIGHTED_RRF", 2, 0))));
        assertEquals(PlanExecutionSpec.StageStatus.EXECUTED, lateWeighted.status());
        assertEquals("stage.fuse", lateWeighted.evidence());

        Map<String, Object> foreignStage = fusionReceipt("WEIGHTED_RRF", 2, 3);
        foreignStage.put("stage", "expand.queryBurst");
        PlanExecutionSpec.StageEntry foreign = onlyEntry(spec, Map.of("stage.fuse", foreignStage));
        assertEquals(PlanExecutionSpec.StageStatus.DECLARED, foreign.status());
    }

    @Test
    void skippedFailedDeclaredAndUnavailableStagesRemainDistinct() {
        PlanExecutionSpec spec = spec(
                "retrieve.dynamicChain", "rerank.crossEncoder.onnx",
                "expand.queryBurst", "narrow.overdrive.anchor");
        List<PlanExecutionSpec.StageEntry> skipped = spec.stageLedger(
                Map.of("stage.web", "skipped:budget_exhausted"), ALL_ON);

        assertEquals(PlanExecutionSpec.StageStatus.SKIPPED_DEPENDENCY,
                entry(skipped, "retrieve.dynamicChain").status());
        assertEquals(PlanExecutionSpec.StageStatus.DECLARED,
                entry(skipped, "rerank.crossEncoder.onnx").status());
        assertEquals(PlanExecutionSpec.StageStatus.UNAVAILABLE,
                entry(skipped, "expand.queryBurst").status());
        assertEquals(PlanExecutionSpec.StageStatus.UNAVAILABLE,
                entry(skipped, "narrow.overdrive.anchor").status());

        List<PlanExecutionSpec.StageEntry> failed = spec.stageLedger(
                Map.of("stage.web", "error:provider_exception"), ALL_ON);
        assertEquals(PlanExecutionSpec.StageStatus.FAILED,
                entry(failed, "retrieve.dynamicChain").status());
    }

    @Test
    void flagOffAndInactivePlanAreExplicitSkipsRatherThanMissingMarkers() {
        PlanExecutionSpec spec = spec("analyze.selfAsk", "retrieve.dynamicChain", "rerank.crossEncoder.onnx");
        PlanExecutionSpec.StageFlags flags =
                new PlanExecutionSpec.StageFlags(false, true, false, true, false);
        List<PlanExecutionSpec.StageEntry> rows = spec.stageLedger(Map.of(), flags);

        assertEquals(PlanExecutionSpec.StageStatus.SKIPPED_WHEN_INACTIVE,
                entry(rows, "analyze.selfAsk").status());
        assertEquals(PlanExecutionSpec.StageStatus.DECLARED,
                entry(rows, "retrieve.dynamicChain").status());
        assertEquals(PlanExecutionSpec.StageStatus.SKIPPED_FLAG_OFF,
                entry(rows, "rerank.crossEncoder.onnx").status());
    }

    @Test
    void onnxTerminalSuccessSkipFailureAndFallbackRemainDistinct() {
        PlanExecutionSpec spec = spec("rerank.crossEncoder.onnx");

        Map<String, Object> success = onnxReceipt("OK", "onnxCrossEncoderReranker", 0);
        assertEquals(PlanExecutionSpec.StageStatus.EXECUTED,
                onlyEntry(spec, Map.of("stage.onnx", success)).status());

        PlanExecutionSpec.StageEntry skipped = onlyEntry(spec, Map.of("stage.onnx", "skipped:cooldown"));
        assertEquals(PlanExecutionSpec.StageStatus.SKIPPED_DEPENDENCY, skipped.status());
        assertTrue(skipped.detail().startsWith("skipped:"));

        PlanExecutionSpec.StageEntry failed = onlyEntry(spec, Map.of("stage.onnx", "error:timeout"));
        assertEquals(PlanExecutionSpec.StageStatus.FAILED, failed.status());
        assertEquals("stage_error", failed.detail());

        Map<String, Object> fallback = onnxReceipt("OK", "embeddingCrossEncoderReranker", 4);
        assertEquals(PlanExecutionSpec.StageStatus.DECLARED,
                onlyEntry(spec, Map.of("stage.onnx", fallback)).status());

        assertEquals(PlanExecutionSpec.StageStatus.DECLARED,
                onlyEntry(spec, Map.of("stage.onnx", 4)).status());
    }

    @Test
    void onnxRawTerminalReceiptsRequireActualOnnxAndErrorWinsOverExecutedMarker() {
        PlanExecutionSpec spec = spec("rerank.crossEncoder.onnx");

        assertEquals(PlanExecutionSpec.StageStatus.EXECUTED, onlyEntry(spec, Map.of(
                "rerank.ce.executed", true,
                "rerank.backend.selected", "onnxCrossEncoderReranker")).status());

        assertEquals(PlanExecutionSpec.StageStatus.DECLARED, onlyEntry(spec, Map.of(
                "rerank.ce.executed", true,
                "rerank.backend.selected", "embeddingCrossEncoderReranker")).status());

        assertEquals(PlanExecutionSpec.StageStatus.FAILED, onlyEntry(spec, Map.of(
                "rerank.ce.executed", true,
                "rerank.ce.skipped", true,
                "rerank.ce.skipReason", "error",
                "rerank.backend.selected", "onnxCrossEncoderReranker")).status());

        PlanExecutionSpec.StageEntry cooldown = onlyEntry(spec, Map.of(
                "rerank.ce.skipped", true,
                "rerank.ce.skipReason", "cooldown"));
        assertEquals(PlanExecutionSpec.StageStatus.SKIPPED_DEPENDENCY, cooldown.status());
        assertEquals("skipped:cooldown", cooldown.detail());
    }

    private static PlanExecutionSpec spec(String... stages) {
        return PlanExecutionSpec.parse(Map.of("pipeline", List.of(stages)));
    }

    private static PlanExecutionSpec.StageEntry onlyEntry(PlanExecutionSpec spec, Map<String, Object> evidence) {
        List<PlanExecutionSpec.StageEntry> rows = spec.stageLedger(evidence, ALL_ON);
        assertEquals(1, rows.size());
        return rows.get(0);
    }

    private static PlanExecutionSpec.StageEntry entry(List<PlanExecutionSpec.StageEntry> rows, String stage) {
        return rows.stream()
                .filter(row -> row.stage().equals(stage))
                .findFirst()
                .orElseThrow(() -> new AssertionError("missing stage " + stage));
    }

    private static Map<String, Object> fusionReceipt(String method, int nonemptyInputs, int outputCount) {
        Map<String, Object> row = new LinkedHashMap<>();
        row.put("method", method);
        row.put("nonemptyInputs", nonemptyInputs);
        row.put("outputCount", outputCount);
        return row;
    }

    private static Map<String, Object> onnxReceipt(String outcome, String backend, int outputCount) {
        Map<String, Object> row = new LinkedHashMap<>();
        row.put("outcome", outcome);
        row.put("backend", backend);
        row.put("outputCount", outputCount);
        return row;
    }
}
