package com.example.lms.api;

import com.example.lms.dto.ChatStreamEvent.PlanStageSnapshot;
import org.junit.jupiter.api.Test;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;

class PipelineSnapshotCountsFocusedTest {
    @Test
    void observedEmptyWebResultsRemainZeroWhileUnobservedVectorRemainsNull() {
        var snapshot = ChatStreamSignalBuilder.buildPipelineSnapshot(
                Map.of("finalWebTopK", List.of()), null, null, null);

        assertNotNull(snapshot);
        assertEquals(0, snapshot.webCount());
        assertNull(snapshot.vectorCount());
        assertEquals(0, snapshot.finalContextCount());
    }

    @Test
    void absentOrMalformedEvidenceDoesNotInventZeroResults() {
        assertNull(ChatStreamSignalBuilder.buildPipelineSnapshot(Map.of(), null, null, null));
        var snapshot = ChatStreamSignalBuilder.buildPipelineSnapshot(
                Map.of("plan.id", "safe.v1", "finalWebTopK", "unavailable"), null, null, null);

        assertNull(snapshot.webCount());
        assertNull(snapshot.vectorCount());
        assertNull(snapshot.finalContextCount());
    }

    @Test
    void nonemptyAndExplicitCountsKeepTheirExistingPrecedence() {
        var snapshot = ChatStreamSignalBuilder.buildPipelineSnapshot(
                Map.of("finalWebTopK", List.of("public-a", "public-b"),
                        "finalVectorTopK", Map.of(), "webCount", 0), null, null, null);

        assertEquals(0, snapshot.webCount());
        assertEquals(0, snapshot.vectorCount());
        assertEquals(0, snapshot.finalContextCount());

        var nonempty = ChatStreamSignalBuilder.buildPipelineSnapshot(
                Map.of("finalWebTopK", List.of("public-a", "public-b")), null, null, null);
        assertEquals(2, nonempty.webCount());
        assertEquals(2, nonempty.finalContextCount());
    }

    @Test
    void planLedgerDistinguishesAnObservedEmptyListFromAbsentOrInvalidData() {
        var absent = ChatStreamSignalBuilder.buildPipelineSnapshot(
                Map.of("plan.id", "safe.v1"), null, null, null);
        var empty = ChatStreamSignalBuilder.buildPipelineSnapshot(
                Map.of("plan.id", "safe.v1", "plan.stageLedger", List.of()), null, null, null);
        var invalid = ChatStreamSignalBuilder.buildPipelineSnapshot(
                Map.of("plan.id", "safe.v1", "plan.stageLedger", List.of(Map.of("stage", "unknown"))),
                null, null, null);

        assertNull(absent.planStages());
        assertEquals(List.of(), empty.planStages());
        assertNull(invalid.planStages());
    }

    @Test
    void planProjectionKeepsOnlyPublicStatesAndBounds() {
        var snapshot = ChatStreamSignalBuilder.buildPipelineSnapshot(
                Map.of("plan.id", "safe.v1", "plan.when", "unknown", "plan.when.post", "raw-condition",
                        "plan.stageLedger", List.of(
                                Map.of("stage", "unrecognized-stage", "status", "executed"),
                                Map.of("stage", "prompt.build", "status", "unrecognized-status"),
                                Map.of("stage", "retrieve.dynamicChain", "status", "skipped_dependency",
                                        "count", -1, "durationMs", 9_000_000L, "detail", "skipped:opaque"),
                                Map.of("stage", "prompt.build", "status", "executed",
                                        "count", 2_000_000, "durationMs", -1L, "detail", "raw-detail"),
                                Map.of("stage", "answer.generate", "status", "failed", "detail", "stage_error"))),
                null, null, null);

        assertEquals("unknown", snapshot.planWhen());
        assertNull(snapshot.planWhenPost());
        assertEquals(List.of(
                new PlanStageSnapshot("retrieve.dynamicChain", "skipped_dependency", 0, 3_600_000L,
                        "dependency_skipped"),
                new PlanStageSnapshot("prompt.build", "executed", 1_000_000, 0L, null),
                new PlanStageSnapshot("answer.generate", "failed", null, null, "stage_error")),
                snapshot.planStages());
    }

    @Test
    void planLedgerLimitsAcceptedStagesInTheirOriginalOrder() {
        List<Object> rows = new ArrayList<>();
        rows.add("invalid");
        for (int index = 0; index < 33; index++) {
            rows.add(Map.of("stage", "prompt.build", "status", "executed", "count", index));
        }
        var snapshot = ChatStreamSignalBuilder.buildPipelineSnapshot(
                Map.of("plan.id", "safe.v1", "plan.stageLedger", rows), null, null, null);

        assertEquals(32, snapshot.planStages().size());
        for (int index = 0; index < 32; index++) {
            assertEquals(index, snapshot.planStages().get(index).count());
        }
    }
}
