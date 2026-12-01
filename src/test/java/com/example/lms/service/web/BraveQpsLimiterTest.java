package com.example.lms.service.web;

import io.github.bucket4j.TimeMeter;
import org.junit.jupiter.api.Test;

import java.time.Duration;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicLong;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

class BraveQpsLimiterTest {
    private final AtomicLong clock = new AtomicLong();
    private final TimeMeter time = new TimeMeter() {
        @Override
        public long currentTimeNanos() {
            return clock.get();
        }

        @Override
        public boolean isWallClockBased() {
            return false;
        }
    };

    @Test
    void startsWithOnePermitAndRefillsAtFractionalQps() {
        var limiter = new BraveQpsLimiter(0.8, time);
        assertTrue(limiter.tryAcquire(0, TimeUnit.MILLISECONDS));
        assertFalse(limiter.tryAcquire(0, TimeUnit.MILLISECONDS));
        assertFalse(limiter.tryAcquire(100, TimeUnit.MILLISECONDS));

        clock.addAndGet(Duration.ofMillis(1249).toNanos());
        assertFalse(limiter.tryAcquire(0, TimeUnit.MILLISECONDS));
        clock.addAndGet(Duration.ofMillis(1).toNanos());
        assertTrue(limiter.tryAcquire(0, TimeUnit.MILLISECONDS));
        assertFalse(limiter.tryAcquire(0, TimeUnit.MILLISECONDS));
    }

    @Test
    void idleWindowCarriesFractionalCreditWithoutAnImmediateSecondCall() {
        var limiter = new BraveQpsLimiter(0.8, time);
        clock.addAndGet(Duration.ofSeconds(5).toNanos());
        assertTrue(limiter.tryAcquire(0, TimeUnit.MILLISECONDS));
        assertFalse(limiter.tryAcquire(0, TimeUnit.MILLISECONDS));

        clock.addAndGet(Duration.ofMillis(249).toNanos());
        assertFalse(limiter.tryAcquire(0, TimeUnit.MILLISECONDS));
        clock.addAndGet(Duration.ofMillis(1).toNanos());
        assertTrue(limiter.tryAcquire(0, TimeUnit.MILLISECONDS));
    }

    @Test
    void adaptiveRateChangesDoNotCreateASecondToken() {
        var limiter = new BraveQpsLimiter(0.8, time);
        assertTrue(limiter.tryAcquire(0, TimeUnit.MILLISECONDS));
        limiter.setRate(0.4);

        assertEquals(0.4, limiter.getRate());
        assertFalse(limiter.tryAcquire(0, TimeUnit.MILLISECONDS));
        clock.addAndGet(Duration.ofMillis(2499).toNanos());
        assertFalse(limiter.tryAcquire(0, TimeUnit.MILLISECONDS));
        clock.addAndGet(Duration.ofMillis(1).toNanos());
        assertTrue(limiter.tryAcquire(0, TimeUnit.MILLISECONDS));
    }

    @Test
    void aPositiveWaitReservesOnlyWithinTheRequestedAllowance() {
        var limiter = new BraveQpsLimiter(200_000, time);
        assertTrue(limiter.tryAcquire(0, TimeUnit.MICROSECONDS));
        assertFalse(limiter.tryAcquire(4, TimeUnit.MICROSECONDS));
        assertTrue(limiter.tryAcquire(5, TimeUnit.MICROSECONDS));
        assertFalse(limiter.tryAcquire(5, TimeUnit.MICROSECONDS));
    }
}
