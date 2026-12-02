package com.example.lms.agent.search;

import org.junit.jupiter.api.Test;
import org.springframework.mock.env.MockEnvironment;

import java.time.Duration;

import static org.junit.jupiter.api.Assertions.*;

class GrokCliSearchBridgeCleanupTest {
    @Test void disabledFlagStartsNoProcess() {
        var bridge = new GrokCliSearchBridge(new MockEnvironment());
        var answer = bridge.search("synthetic", Duration.ofSeconds(5));
        assertFalse(bridge.enabled());
        assertFalse(bridge.usableAdapter());
        assertFalse(bridge.processStarted());
        assertFalse(answer.attempted());
        assertEquals("grok_public_disabled", answer.result().reasonCode());
    }

    @Test void trueFlagStillStartsNoProcessUntilServerAdapterIsProven() {
        var env = new MockEnvironment().withProperty(GrokCliSearchBridge.FLAG, "true");
        var bridge = new GrokCliSearchBridge(env);
        var answer = bridge.search("synthetic", Duration.ofSeconds(5));
        assertTrue(bridge.enabled());
        assertFalse(bridge.usableAdapter());
        assertFalse(bridge.processStarted());
        assertFalse(answer.attempted());
        assertEquals("grok_public_disabled", answer.result().reasonCode());
    }
}
