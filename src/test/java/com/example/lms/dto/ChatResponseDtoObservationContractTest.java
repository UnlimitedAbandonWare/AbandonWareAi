package com.example.lms.dto;

import com.example.lms.search.TraceStore;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import java.util.List;
import java.util.Map;
import static org.junit.jupiter.api.Assertions.*;

class ChatResponseDtoObservationContractTest {
    @AfterEach void cleanup() { TraceStore.clear(); }

    private ChatResponseDto response(Map<String, Object> captured) {
        return new ChatResponseDto("synthetic", 1L, "requested-R", false, null, 2L,
                LearningContextMetadata.empty(), List.of(), null, null, captured);
    }

    @Test void capturedIdentitySurvivesControllerTraceCleanupAndSerializesAtTopLevel() {
        TraceStore.put("observedModel", "received-M");
        TraceStore.put("observedProvider", "fixture");
        TraceStore.put("routeId", "primary");
        TraceStore.put("fallbackCount", 0);
        Map<String, Object> captured = TraceStore.getAll();
        TraceStore.clear();
        var json = new ObjectMapper().valueToTree(response(captured));
        assertEquals("received-M", json.path("observedModel").asText());
        assertEquals("fixture", json.path("observedProvider").asText());
        assertEquals("primary", json.path("routeId").asText());
        assertEquals(0, json.path("fallbackCount").asInt(-1));
    }

    @Test void explicitSnapshotWinsOverLaterAmbientTrace() {
        TraceStore.put("observedModel", "later-M");
        var dto = response(Map.of("observedModel", "received-M", "observedProvider", "fixture"));
        assertEquals("received-M", dto.getObservation().observedModel());
        assertEquals("fixture", dto.getObservation().observedProvider());
    }

    @Test void explicitMissingSnapshotDoesNotBorrowAmbientOrRequestedIdentity() {
        TraceStore.put("observedModel", "foreign-M");
        assertNull(response(null).getObservation().observedModel());
        assertNull(response(Map.of("selectedModel", "selected-M", "modelUsed", "claimed-M"))
                .getObservation().observedModel());
    }
}
