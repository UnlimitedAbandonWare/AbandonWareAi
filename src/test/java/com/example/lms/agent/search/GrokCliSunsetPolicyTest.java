package com.example.lms.agent.search;

import org.junit.jupiter.api.Test;
import org.springframework.mock.env.MockEnvironment;

import java.time.Instant;

import static org.junit.jupiter.api.Assertions.*;

class GrokCliSunsetPolicyTest {

    @Test
    void preCutoffIsActivePostCutoffAutoDisabledAndOverrideReenables() {
        var env = new MockEnvironment();
        Instant pre = Instant.parse("2026-12-12T14:59:59Z"); // 2026-12-12 23:59:59 KST
        Instant atCutoff = Instant.parse("2026-12-12T15:00:00Z"); // 2026-12-13 00:00:00 KST

        var preEval = GrokCliSunsetPolicy.evaluate(env, pre);
        assertFalse(preEval.autoDisabled());
        assertFalse(preEval.pastCutoff());
        assertEquals("grok_cli_active_window", preEval.reasonCode());

        var postEval = GrokCliSunsetPolicy.evaluate(env, atCutoff);
        assertTrue(postEval.autoDisabled());
        assertTrue(postEval.pastCutoff());
        assertFalse(postEval.overrideActive());
        assertEquals(GrokCliSunsetPolicy.REASON_AUTO_DISABLED, postEval.reasonCode());

        var overridden = new MockEnvironment().withProperty(GrokCliSunsetPolicy.PROP_OVERRIDE_ENABLED, "true");
        var overrideEval = GrokCliSunsetPolicy.evaluate(overridden, atCutoff);
        assertFalse(overrideEval.autoDisabled());
        assertTrue(overrideEval.pastCutoff());
        assertTrue(overrideEval.overrideActive());
        assertEquals("grok_cli_sunset_override_active", overrideEval.reasonCode());
    }

    @Test
    void bridgeRespectsKstCutoffWithoutDeletingCode() {
        var env = new MockEnvironment().withProperty(GrokCliSearchBridge.FLAG, "true");
        var preClock = java.time.Clock.fixed(Instant.parse("2026-12-12T14:59:59Z"), java.time.ZoneOffset.UTC);
        var postClock = java.time.Clock.fixed(Instant.parse("2026-12-12T15:00:00Z"), java.time.ZoneOffset.UTC);

        var preBridge = new GrokCliSearchBridge(env, preClock);
        assertTrue(preBridge.enabled());
        assertFalse(preBridge.autoDisabledBySchedule());
        assertEquals("grok_public_disabled", preBridge.search("q", java.time.Duration.ofSeconds(5)).result().reasonCode());

        var postBridge = new GrokCliSearchBridge(env, postClock);
        assertFalse(postBridge.enabled());
        assertTrue(postBridge.autoDisabledBySchedule());
        assertEquals(GrokCliSunsetPolicy.REASON_AUTO_DISABLED,
                postBridge.search("q", java.time.Duration.ofSeconds(5)).result().reasonCode());
    }
}
