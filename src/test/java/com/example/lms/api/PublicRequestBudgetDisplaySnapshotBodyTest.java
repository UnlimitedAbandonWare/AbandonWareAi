package com.example.lms.api;

import com.abandonware.ai.addons.budget.TimeBudgetContext;
import com.example.lms.search.TraceStore;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.mock.web.MockHttpServletResponse;
import org.springframework.test.util.ReflectionTestUtils;

import java.util.concurrent.atomic.AtomicBoolean;

import static org.junit.jupiter.api.Assertions.*;

class PublicRequestBudgetDisplaySnapshotBodyTest {
    private static final String SNAPSHOT = "/api/assist/display/focus/snapshot/result";
    private final PublicRequestBudgetGuard guard = new PublicRequestBudgetGuard();

    @AfterEach void close() {
        guard.shutdownBodyReadExecutor();
        TimeBudgetContext.clear();
        TraceStore.clear();
    }

    private void boundary(String path, int bytes, boolean unknownLength, boolean accepted) throws Exception {
        ReflectionTestUtils.setField(guard, "conversateEnabled", true);
        MockHttpServletRequest request = unknownLength ? new MockHttpServletRequest("POST", path) {
            @Override public int getContentLength() { return -1; }
            @Override public long getContentLengthLong() { return -1L; }
        } : new MockHttpServletRequest("POST", path);
        request.setContentType("application/json");
        request.addHeader("X-Budget-Ms", "30000");
        byte[] body = new byte[bytes];
        request.setContent(body);
        MockHttpServletResponse response = new MockHttpServletResponse();
        AtomicBoolean reached = new AtomicBoolean();
        guard.doFilter(request, response, (req, res) -> {
            reached.set(true);
            assertArrayEquals(body, req.getInputStream().readAllBytes());
        });
        assertEquals(accepted, reached.get(), path + " bytes=" + bytes + " unknownLength=" + unknownLength);
        assertEquals(accepted ? 200 : 413, response.getStatus());
        if (!accepted) {
            assertEquals("public_request_body_too_large", TraceStore.get("public.request.budget.rejectReason"));
            assertTrue(response.getContentAsString().contains("public_request_body_too_large"));
        }
    }

    @Test void snapshotSevenHundredKiBReachesChain() throws Exception {
        boundary(SNAPSHOT, 700 * 1024, false, true);
        boundary(SNAPSHOT, 700 * 1024, true, true);
    }

    @Test void snapshotEightHundredKiBIsRejected() throws Exception {
        boundary(SNAPSHOT, 800 * 1024, false, false);
        boundary(SNAPSHOT, 800 * 1024, true, false);
    }

    @Test void exactSnapshotCeilingIsBoundedForBothLengthForms() throws Exception {
        for (boolean unknownLength : new boolean[]{false, true}) {
            boundary(SNAPSHOT, 768 * 1024, unknownLength, true);
            boundary(SNAPSHOT, 768 * 1024 + 1, unknownLength, false);
        }
    }

    @Test void otherAssistRoutesKeepSixteenKiBAndRejectSeventeenKiB() throws Exception {
        for (String path : new String[]{"/api/assist/display/focus/settings",
                "/api/assist/display/focus/input", SNAPSHOT + "/", "/demo/nova/guest/start"}) {
            for (boolean unknownLength : new boolean[]{false, true}) {
                boundary(path, 16 * 1024, unknownLength, true);
                boundary(path, 17 * 1024, unknownLength, false);
            }
        }
    }

    @Test void audioBatchKeepsExistingNinetySixKiBCeiling() throws Exception {
        for (boolean unknownLength : new boolean[]{false, true}) {
            boundary("/api/assist/display/audio/chunk-batch", 96 * 1024, unknownLength, true);
            boundary("/api/assist/display/audio/chunk-batch", 96 * 1024 + 1, unknownLength, false);
        }
    }

    @Test void configuredGlobalJsonCeilingStillWins() throws Exception {
        ReflectionTestUtils.setField(guard, "maxJsonBodyBytes", 20 * 1024);
        for (boolean unknownLength : new boolean[]{false, true}) {
            boundary(SNAPSHOT, 20 * 1024, unknownLength, true);
            boundary(SNAPSHOT, 20 * 1024 + 1, unknownLength, false);
        }
    }
}
