package ai.abandonware.nova.orch.web.brave;

import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

class BraveRateLimitStateResetTest {
    private static final long NOW = 1_763_510_400_000L;

    @Test void nearTermEpochSecondsAreNotAddedToCurrentEpoch() {
        for (long offset : new long[]{1, 5, 60, 61}) {
            long reset = NOW / 1000 + offset;
            assertEquals(reset * 1000, BraveRateLimitState.parseResetToEpochMs(reset, NOW));
        }
    }

    @Test void expiredEpochResetStaysInThePast() {
        long reset = NOW / 1000 - 1;
        assertEquals(reset * 1000, BraveRateLimitState.parseResetToEpochMs(reset, NOW));
    }

    @Test void secondAndMonthlyDeltaWindowsRemainRelative() {
        for (long delta : new long[]{1, 5, 60, 2_592_000}) {
            assertEquals(NOW + delta * 1000, BraveRateLimitState.parseResetToEpochMs(delta, NOW));
        }
    }

    @Test void absentAndInvalidResetValuesRemainUnknown() {
        assertEquals(0, BraveRateLimitState.parseResetToEpochMs(0, NOW));
        assertEquals(0, BraveRateLimitState.parseResetToEpochMs(-1, NOW));
    }

    @Test void epochResetDoesNotPoisonTheMonotonicQuotaLatch() {
        var state = new BraveRateLimitState();
        state.updateResets(NOW / 1000 + 5, NOW / 1000 + 60, NOW);
        state.latchQuotaUntil(state.secResetAtEpochMs());
        assertTrue(state.isBlocked(NOW));
        assertFalse(state.isBlocked(NOW + 5_001));
        assertEquals(NOW + 60_000, state.monthResetAtEpochMs());
        state.updateResets(1, 2_592_000, NOW + 10_000);
        assertEquals(NOW + 11_000, state.secResetAtEpochMs());
    }
}
