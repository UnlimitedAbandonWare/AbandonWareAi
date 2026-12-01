package com.example.lms.assist;

import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;

import java.time.Clock;
import java.time.Instant;
import java.time.ZoneId;
import java.time.ZoneOffset;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;

import static org.junit.jupiter.api.Assertions.*;

class ConversateRecapWiringTest {
    private static final String OWNER = "r".repeat(64);

    private static final class Time extends Clock {
        long value = 200_000;
        public ZoneId getZone() { return ZoneOffset.UTC; }
        public Clock withZone(ZoneId zone) { return this; }
        public Instant instant() { return Instant.ofEpochMilli(value); }
    }

    private static ConversateSessionService service(boolean enabled, AtomicInteger calls, boolean fail) {
        var service = new ConversateSessionService(new Time());
        ReflectionTestUtils.setField(service, "recapEnabled", enabled);
        service.recapGenerator(input -> {
            calls.incrementAndGet();
            if (fail) throw new IllegalStateException("synthetic_recap_failure");
            return new ConversateRecapStore.Recap("Overview", "Conclusion", "Next step");
        });
        return service;
    }

    private static ConversateSessionService.Snapshot sessionWithText(ConversateSessionService service) {
        var session = service.start(OWNER);
        service.displayTest(OWNER, session.assistId(), session.epoch(),
                "Synthetic final conversation content long enough for a recap request.");
        return session;
    }

    private static boolean awaitReady(ConversateSessionService service, String id) throws Exception {
        for (int i = 0; i < 100; i++) {
            if (service.recapReady(OWNER, id)) return true;
            TimeUnit.MILLISECONDS.sleep(10);
        }
        return service.recapReady(OWNER, id);
    }

    @Test void flagOffNeverInvokesGenerator() throws Exception {
        var calls = new AtomicInteger();
        try (var service = service(false, calls, false)) {
            var session = sessionWithText(service);
            service.control(OWNER, session.assistId(), session.epoch(), "stop");
            TimeUnit.MILLISECONDS.sleep(100);
            assertEquals(0, calls.get());
            assertFalse(service.recapReady(OWNER, session.assistId()));
        }
    }

    @Test void flagOnStopInvokesOnceAndStoresResult() throws Exception {
        var calls = new AtomicInteger();
        try (var service = service(true, calls, false)) {
            var session = sessionWithText(service);
            service.control(OWNER, session.assistId(), session.epoch(), "stop");
            assertTrue(awaitReady(service, session.assistId()));
            assertEquals(1, calls.get());
        }
    }

    @Test void repeatedStopCleanupTriggerCannotInvokeAgain() throws Exception {
        var calls = new AtomicInteger();
        try (var service = service(true, calls, false)) {
            var session = sessionWithText(service);
            service.requestRecap(OWNER, session.assistId());
            service.requestRecap(OWNER, session.assistId());
            assertTrue(awaitReady(service, session.assistId()));
            service.requestRecap(OWNER, session.assistId());
            TimeUnit.MILLISECONDS.sleep(50);
            assertEquals(1, calls.get());
        }
    }

    @Test void failedGenerationIsNotRetried() throws Exception {
        var calls = new AtomicInteger();
        try (var service = service(true, calls, true)) {
            var session = sessionWithText(service);
            service.requestRecap(OWNER, session.assistId());
            for (int i = 0; i < 100 && calls.get() == 0; i++) TimeUnit.MILLISECONDS.sleep(10);
            service.requestRecap(OWNER, session.assistId());
            TimeUnit.MILLISECONDS.sleep(50);
            assertEquals(1, calls.get());
            assertFalse(service.recapReady(OWNER, session.assistId()));
        }
    }
}
