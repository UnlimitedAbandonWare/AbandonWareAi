package com.example.lms.assist;

import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;

import java.time.Clock;
import java.time.Instant;
import java.time.ZoneId;
import java.time.ZoneOffset;
import java.util.List;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;

import static org.junit.jupiter.api.Assertions.*;

class ConversateCueKindWiringTest {
    private static final String OWNER = "a".repeat(64);
    private static final String CLIENT = "b".repeat(32);

    private static final class Time extends Clock {
        long value = 100_000;
        public ZoneId getZone() { return ZoneOffset.UTC; }
        public Clock withZone(ZoneId zone) { return this; }
        public Instant instant() { return Instant.ofEpochMilli(value); }
        void advance(long millis) { value += millis; }
    }

    private static final class Pipe extends ConversateAnswerPipeline {
        final AtomicInteger calls = new AtomicInteger();
        volatile CountDownLatch called = new CountDownLatch(1);
        @Override boolean usesApiCues() { return true; }
        @Override public Outcome answerPublicDisplay(String question, List<String> context, long now, String requestId) {
            calls.incrementAndGet();
            called.countDown();
            return new Outcome("API_CUE", new ConversateSessionService.Card(
                    "SHOW", "CUE", "Synthetic cue", List.of(), now + 15_000, requestId, List.of()));
        }
    }

    private static ConversateSessionService service(Time time, Pipe pipe, boolean enabled) {
        var service = new ConversateSessionService(time, pipe);
        ReflectionTestUtils.setField(service, "cueKindEnabled", enabled);
        return service;
    }

    private static ConversateSessionService.Snapshot say(ConversateSessionService service,
                                                          ConversateSessionService.Snapshot session,
                                                          int sequence, String text) {
        return service.submit(OWNER, session.assistId(), session.epoch(),
                new ConversateQuestionPolicy.Utterance("u" + sequence, "q" + sequence, 1, true, text),
                "direct", null);
    }

    private static ConversateSessionService.Snapshot awaitCard(ConversateSessionService service, String id) throws Exception {
        for (int i = 0; i < 100; i++) {
            var snapshot = service.status(OWNER, id);
            if (snapshot.card() != null) return snapshot;
            Thread.sleep(10);
        }
        return service.status(OWNER, id);
    }

    @Test void flagOffKeepsExistingBehavior() throws Exception {
        var time = new Time(); var pipe = new Pipe();
        try (var service = service(time, pipe, false)) {
            var session = service.startPublicDisplay(OWNER);
            service.pollOutput(OWNER, session.assistId(), session.epoch(), CLIENT);
            var accepted = say(service, session, 1, "What is the deployment status?");
            assertTrue(pipe.called.await(2, TimeUnit.SECONDS));
            assertNull(accepted.diagnostics().cueKind());
            assertEquals(0, accepted.diagnostics().shown());
            assertEquals(0, accepted.diagnostics().suppressedCooldown());
            assertEquals(0, accepted.diagnostics().suppressedPriority());
        }
    }

    @Test void flagOnBackchannelSuppressesCue() throws Exception {
        var time = new Time(); var pipe = new Pipe();
        try (var service = service(time, pipe, true)) {
            var session = service.startPublicDisplay(OWNER);
            service.pollOutput(OWNER, session.assistId(), session.epoch(), CLIENT);
            var suppressed = say(service, session, 1, "okay");
            assertEquals("NONE", suppressed.diagnostics().cueKind());
            Thread.sleep(100);
            assertEquals(0, pipe.calls.get());
            assertNull(service.status(OWNER, session.assistId()).card());
        }
    }

    @Test void flagOnQuestionYieldsAnswerKindAndShownCounter() throws Exception {
        var time = new Time(); var pipe = new Pipe();
        try (var service = service(time, pipe, true)) {
            var session = service.startPublicDisplay(OWNER);
            service.pollOutput(OWNER, session.assistId(), session.epoch(), CLIENT);
            assertEquals("ANSWER", say(service, session, 1, "What is the deployment status?").diagnostics().cueKind());
            assertTrue(pipe.called.await(2, TimeUnit.SECONDS));
            var shown = awaitCard(service, session.assistId());
            assertNotNull(shown.card());
            assertEquals(1, shown.diagnostics().shown());
        }
    }

    @Test void sameKindInsideEightSecondsIsSuppressedAndCounted() throws Exception {
        var time = new Time(); var pipe = new Pipe();
        try (var service = service(time, pipe, true)) {
            var session = service.startPublicDisplay(OWNER);
            service.pollOutput(OWNER, session.assistId(), session.epoch(), CLIENT);
            say(service, session, 1, "What is the deployment status?");
            assertTrue(pipe.called.await(2, TimeUnit.SECONDS));
            assertNotNull(awaitCard(service, session.assistId()).card());
            int before = pipe.calls.get();
            time.advance(1_000);
            var second = say(service, session, 2, "Why is the deployment delayed?");
            assertEquals("NONE", second.diagnostics().cueKind());
            assertEquals(before, pipe.calls.get());
            assertEquals(1, second.diagnostics().suppressedCooldown());
        }
    }

    @Test void answerPriorityOverTermIsCounted() throws Exception {
        var time = new Time(); var pipe = new Pipe();
        try (var service = service(time, pipe, true)) {
            var session = service.startPublicDisplay(OWNER);
            service.pollOutput(OWNER, session.assistId(), session.epoch(), CLIENT);
            var accepted = say(service, session, 1, "What does RAG mean here?");
            assertEquals("ANSWER", accepted.diagnostics().cueKind());
            assertEquals(1, accepted.diagnostics().suppressedPriority());
        }
    }

    @Test void rollingAccumulatedNoneDoesNotGenerate() throws Exception { rollingBoundary(false, false, true); }
    @Test void rollingForcedNoneDoesNotGenerate() throws Exception { rollingBoundary(true, false, true); }
    @Test void rollingAccumulatedNewQuestionGeneratesOnce() throws Exception { rollingBoundary(false, true, true); }
    @Test void rollingForcedNewQuestionGeneratesOnce() throws Exception { rollingBoundary(true, true, true); }
    @Test void rollingCueKindOffPreservesExistingTrigger() throws Exception { rollingBoundary(true, false, false); }

    private static void settled(ConversateSessionService service, ConversateSessionService.Snapshot session) throws Exception {
        for (int i = 0; i < 200; i++) {
            if (service.status(OWNER, session.assistId()).metrics().inFlight() == 0) return;
            Thread.sleep(5);
        }
        fail("synthetic worker did not settle");
    }

    private static void rollingBoundary(boolean forced, boolean newQuestion, boolean enabled) throws Exception {
        var time = new Time(); var pipe = new Pipe();
        String none = "deployment details remain unchanged and the team is reviewing the release notes without requesting advice or definitions today.";
        assertEquals(ConversateCueKind.Kind.NONE, ConversateCueKind.classify(none, List.of(), java.util.Map.of(), java.util.Map.of(), time.millis(), Long.MAX_VALUE));
        try (var service = service(time, pipe, enabled)) {
            ReflectionTestUtils.setField(service, "rollingEnabled", true);
            ReflectionTestUtils.setField(service, "triggerMinDeltaChars", forced ? 600 : 120);
            var session = service.startPublicDisplay(OWNER);
            service.pollOutput(OWNER, session.assistId(), session.epoch(), CLIENT);
            service.maintain(); // Establish the empty transcript baseline through the real scheduler entry.
            service.submit(OWNER, session.assistId(), session.epoch(),
                    new ConversateQuestionPolicy.Utterance("rolling1", "rolling1", 1, true, none), "phone_voice", "rolling1");
            if (newQuestion) {
                time.advance(1);
                service.submit(OWNER, session.assistId(), session.epoch(),
                        new ConversateQuestionPolicy.Utterance("rolling2", "rolling2", 1, true,
                                "What is the deployment status, and which concrete checks are still needed before the team can approve the next release?"),
                        "phone_voice", "rolling2");
            }
            settled(service, session);
            assertEquals(0, pipe.calls.get(), "fixture must defer generation until maintenance");
            service.maintain();
            time.advance(forced ? 180_001 : 11_000);
            service.pollOutput(OWNER, session.assistId(), session.epoch(), CLIENT);
            service.maintain(); settled(service, session);
            int expected = newQuestion || !enabled ? 1 : 0;
            System.out.printf("ROLLING_OBSERVATION forced=%s newQuestion=%s enabled=%s calls=%d expected=%d%n", forced, newQuestion, enabled, pipe.calls.get(), expected);
            assertEquals(expected, pipe.calls.get());
            var observed = service.status(OWNER, session.assistId());
            if (newQuestion) { assertEquals("ANSWER", observed.diagnostics().cueKind()); assertEquals(1, observed.diagnostics().shown()); }
            if (expected == 1) {
                assertTrue(((java.util.List<?>) service.transcriptDiagnostics(OWNER, session.assistId()).get("events")).stream()
                        .anyMatch(row -> ((java.util.Map<?, ?>) row).get("event").equals(forced ? "FORCE_HINT_TRIGGERED" : "ACCUM_HINT_TRIGGERED")));
            }
            time.advance(180_001);
            service.pollOutput(OWNER, session.assistId(), session.epoch(), CLIENT);
            service.maintain(); settled(service, session);
            assertEquals(expected, pipe.calls.get(), "unchanged input cannot replay generation");
        }
    }

    @Test void rollingFocusKeepsAudioAndMaintenanceOwnership() throws Exception {
        var time = new Time(); var pipe = new Pipe();
        try (var service = service(time, pipe, true)) {
            ReflectionTestUtils.setField(service, "rollingEnabled", true);
            var focus = org.mockito.Mockito.mock(NovaFocusService.class);
            org.mockito.Mockito.when(focus.active(org.mockito.ArgumentMatchers.anyString())).thenReturn(true);
            org.mockito.Mockito.when(focus.audio(org.mockito.ArgumentMatchers.anyString(), org.mockito.ArgumentMatchers.anyString(),
                    org.mockito.ArgumentMatchers.anyLong(), org.mockito.ArgumentMatchers.any(ConversateQuestionPolicy.Utterance.class))).thenReturn(true);
            ReflectionTestUtils.setField(service, "novaFocus", focus);
            var session = service.startPublicDisplay(OWNER);
            var input = new ConversateQuestionPolicy.Utterance("focus1", "focus1", 1, true, "What is the deployment status?");
            service.submit(OWNER, session.assistId(), session.epoch(), input, "phone_voice", "focus1");
            time.advance(180_001); service.pollOutput(OWNER, session.assistId(), session.epoch(), CLIENT);
            service.maintain(); settled(service, session);
            org.mockito.Mockito.verify(focus).audio(OWNER, session.assistId(), session.epoch(), input);
            assertEquals(0, pipe.calls.get()); assertEquals("RUNNING", service.status(OWNER, session.assistId()).state());
            System.out.println("FOCUS_OBSERVATION audioOwner=focus ordinaryGeneration=0");
        }
    }
}
