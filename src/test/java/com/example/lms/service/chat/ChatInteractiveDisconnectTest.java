package com.example.lms.service.chat;

import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;
import java.time.Duration;
import java.util.concurrent.atomic.AtomicInteger;
import static org.junit.jupiter.api.Assertions.*;

class ChatInteractiveDisconnectTest {
    private ChatRunRegistry registry() {
        var registry = new ChatRunRegistry();
        ReflectionTestUtils.setField(registry, "replayCapacity", 32);
        ReflectionTestUtils.setField(registry, "ttlSeconds", 60);
        return registry;
    }
    @Test void interactiveDetachPreservesAcknowledgedWorkUntilExplicitStopAndBridgeDoesNotCount() {
        var registry = registry(); var run = registry.beginOrJoin(501L).context();
        var cancellations = new AtomicInteger(); run.registerCancellationHandle(cancellations::incrementAndGet);
        registry.acknowledgeExact(501L, run.clientToken());
        var bridge = registry.attach(run).subscribe();
        var a = registry.attachInteractiveExact(501L, run.clientToken()).orElseThrow().subscribe();
        var b = registry.attachInteractiveExact(501L, run.clientToken()).orElseThrow().subscribe();
        // Detach preserves the accepted run (2026-10-03 deliberate contract change,
        // ChatRunRegistry.InteractiveClient.release): subscriber lifetime belongs to
        // the transport; explicit Stop owns cancellation.
        a.dispose(); assertEquals(0, cancellations.get()); assertTrue(registry.isRunning(501L));
        b.dispose(); assertEquals(0, cancellations.get()); assertFalse(run.isCancellationRequested()); assertTrue(registry.isRunning(501L));
        bridge.dispose(); assertEquals(0, cancellations.get()); assertTrue(registry.isRunning(501L));
        assertTrue(registry.cancelExact(501L, run.clientToken()));
        assertEquals(1, cancellations.get()); assertTrue(run.isCancellationRequested());
        assertEquals(ChatRunRegistry.Status.CANCELLED, registry.describeExact(501L, run.clientToken()).orElseThrow().status());
    }
    @Test void normalCompletionAndTerminalReplayDoNotBecomeCancellation() {
        var registry = registry(); var run = registry.beginOrJoin(502L).context();
        var cancellations = new AtomicInteger(); run.registerCancellationHandle(cancellations::incrementAndGet);
        var client = registry.attachInteractiveExact(502L, run.clientToken()).orElseThrow().subscribe();
        registry.markDone(run); client.dispose();
        registry.attachInteractiveExact(502L, run.clientToken()).orElseThrow().blockLast(Duration.ofSeconds(1));
        assertEquals(0, cancellations.get());
        assertEquals(ChatRunRegistry.Status.DONE, registry.describeExact(502L, run.clientToken()).orElseThrow().status());
    }
    @Test void disconnectBeforeSessionCreationPreservesLateBoundWorkerUntilExplicitStop() {
        var registry=registry();var client=registry.interactiveClient();client.disconnect();
        var run=registry.beginOrJoin(503L).context();var cancellations=new AtomicInteger();
        run.registerCancellationHandle(cancellations::incrementAndGet);client.bind(run);
        // Same 2026-10-03 deliberate contract change: a disconnect flagged before the
        // session exists still must not cancel the late-bound run; explicit Stop owns it.
        assertEquals(0,cancellations.get());assertFalse(run.isCancellationRequested());assertTrue(registry.isRunning(503L));
        assertTrue(registry.cancelExact(503L, run.clientToken()));
        assertEquals(1,cancellations.get());assertTrue(run.isCancellationRequested());
    }
    @Test void idleConnectionGetsCommentHeartbeatWithinOneSecondAndDetachPreservesRun() {
        var registry=registry();var run=registry.beginOrJoin(504L).context();
        var event=registry.attachInteractiveExact(504L,run.clientToken()).orElseThrow().blockFirst(Duration.ofSeconds(1));
        assertNotNull(event);assertNull(event.data());assertEquals("keepalive",event.comment());
        // 2026-10-03 contract: blockFirst's subscription dispose detaches only; no cancel.
        assertFalse(run.isCancellationRequested());assertTrue(registry.isRunning(504L));
    }
}
