package com.example.lms.service.web;

import io.github.bucket4j.Bandwidth;
import io.github.bucket4j.Bucket;
import io.github.bucket4j.BucketConfiguration;
import io.github.bucket4j.TimeMeter;
import io.github.bucket4j.TokensInheritanceStrategy;

import java.time.Duration;
import java.util.concurrent.TimeUnit;

/** Shared admission bucket for Brave and its adaptive transport policy. */
public final class BraveQpsLimiter {
    private static final long TOKEN_UNITS_PER_CALL = 1_000L;

    private final Bucket bucket;
    private volatile double rate;

    public BraveQpsLimiter(double rate) {
        this(rate, TimeMeter.SYSTEM_NANOTIME);
    }

    BraveQpsLimiter(double rate, TimeMeter time) {
        bucket = Bucket.builder().withCustomTimePrecision(time).addLimit(bandwidth(rate)).build();
        this.rate = rate;
    }

    public boolean tryAcquire(long timeout, TimeUnit unit) {
        long waitNanos = unit.toNanos(timeout);
        if (waitNanos <= 0) {
            return bucket.tryConsume(TOKEN_UNITS_PER_CALL);
        }
        return bucket.asBlocking().tryConsumeUninterruptibly(TOKEN_UNITS_PER_CALL, waitNanos);
    }

    public double getRate() {
        return rate;
    }

    public synchronized void setRate(double newRate) {
        if (Double.compare(rate, newRate) == 0) {
            return;
        }
        var configuration = BucketConfiguration.builder().addLimit(bandwidth(newRate)).build();
        bucket.replaceConfiguration(configuration, TokensInheritanceStrategy.AS_IS);
        rate = newRate;
    }

    private static Bandwidth bandwidth(double rate) {
        if (!Double.isFinite(rate) || rate <= 0.0) {
            throw new IllegalArgumentException("Brave QPS must be finite and positive");
        }
        long refillNanos = Math.max(1, (long) Math.ceil(1_000_000_000.0 / rate));
        // Guava SmoothBursty carried up to one second of fractional credit during idle time.
        long idleCredit = Math.min(Long.MAX_VALUE - TOKEN_UNITS_PER_CALL, (long) (rate * TOKEN_UNITS_PER_CALL));
        return Bandwidth.builder()
                .capacity(TOKEN_UNITS_PER_CALL + idleCredit)
                .refillGreedy(TOKEN_UNITS_PER_CALL, Duration.ofNanos(refillNanos))
                .initialTokens(TOKEN_UNITS_PER_CALL)
                .build();
    }
}
