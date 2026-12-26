package com.example.lms.uaw.autolearn;

import com.example.lms.search.TraceStore;
import com.example.lms.service.VectorStoreService;
import com.example.lms.service.vector.VectorSidService;
import com.example.lms.uaw.autolearn.ingest.TrainRagIngestService;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import java.nio.file.Files;
import java.nio.file.Path;

import static java.nio.file.StandardOpenOption.*;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

class AutolearnPendingBatchTest {
    @TempDir Path dir;
    private final UawAutolearnProperties props = new UawAutolearnProperties();
    private final VectorStoreService store = mock(VectorStoreService.class);

    private AutolearnRagRetrainOrchestrator worker() {
        props.getRetrain().setIngestStatePath(dir.resolve("state.json").toString());
        var receipt = mock(VectorStoreService.VectorRecordReceipt.class);
        when(receipt.durable()).thenReturn(true);
        when(receipt.reasonCode()).thenReturn("complete");
        when(store.enqueueWithReceipt(anyString(), anyString(), anyString(), any())).thenReturn(receipt);
        when(store.flush()).thenReturn(new VectorStoreService.VectorFlushOutcome(true, 0, 0, "complete"));
        return new AutolearnRagRetrainOrchestrator(
                new TrainRagIngestService(store, mock(VectorSidService.class), props), props);
    }

    private Path append(int start, int count) throws Exception {
        Path input = dir.resolve("samples.jsonl");
        for (int i = start; i < start + count; i++) {
            Files.writeString(input, "{\"sessionId\":\"7\",\"answer\":\"synthetic-" + i + "\"}\n", CREATE, APPEND);
        }
        return input;
    }

    @Test void rejectedRowsDoNotTriggerPendingBatch() throws Exception {
        var input = append(0, 9);
        Files.writeString(input, """
                null
                {"answer":"no","finalGate":"false"}
                {"answer":"no","validation":{"accepted":"false"}}
                {"answer":"no","validation":{"rejectReasons":["invalid"]}}
                """, APPEND);
        assertEquals(0, worker().maybeRetrain(input, 1, null));
        verifyNoInteractions(store);
        assertFalse(Files.exists(dir.resolve("state.json")));
    }

    @AfterEach void clear() { TraceStore.clear(); }

    @Test void cumulativeThresholdSurvivesRestartAndExcludesCommittedRows() throws Exception {
        var first = worker();
        for (int n = 0; n < 9; n += 3) assertEquals(0, first.maybeRetrain(append(n, 3), 3, null));
        verifyNoInteractions(store);
        var second = worker();
        assertEquals(10, second.maybeRetrain(append(9, 1), 1, null));
        assertEquals(0, worker().maybeRetrain(append(10, 1), 1, null));
        verify(store, times(10)).enqueueWithReceipt(anyString(), anyString(), anyString(), any());
    }

    @Test void incompleteTailBlankAndInvalidRowsAndPreemptionDoNotStartIngest() throws Exception {
        var service = worker();
        var input = append(0, 9);
        Files.writeString(input, "\ninvalid\n{}\n{\"answer\":\" \"}\n{\"answer\":\"last\",\"sessionId\":\"7\"}", APPEND);
        assertEquals(0, service.maybeRetrain(input, 1, null));
        Files.writeString(input, "\n", APPEND);
        assertEquals(0, service.maybeRetrain(input, 1, () -> true));
        verifyNoInteractions(store);
        assertFalse(Files.exists(dir.resolve("state.json")));
        assertEquals(10, service.maybeRetrain(input, 1, null));
    }

    @Test void cappedRunsAndZeroAcceptanceProbeRetainTheirLimits() throws Exception {
        var service = worker();
        assertEquals(1, service.maybeRetrain(append(0, 1), 0, null));
        assertEquals(0, service.maybeRetrain(append(1, 1), 0, null));
        assertEquals("probe_cooldown", TraceStore.getString("uaw.retrain.skip.reason"));
        assertEquals(10, service.maybeRetrain(append(2, 9), 9, null));
        assertEquals(0, service.maybeRetrain(append(11, 10), 1, null));
        assertEquals("daily_cap", TraceStore.getString("uaw.retrain.skip.reason"));
        verify(store, times(11)).enqueueWithReceipt(anyString(), anyString(), anyString(), any());
    }
}
