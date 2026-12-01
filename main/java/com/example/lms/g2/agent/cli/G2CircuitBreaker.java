package com.example.lms.g2.agent.cli;

import java.time.Clock;
import java.util.HashMap;
import java.util.Map;

/** Synchronized backend breaker; an acquired half-open permit belongs to exactly one turn. */
public final class G2CircuitBreaker {
    public enum State { CLOSED, OPEN, HALF_OPEN }

    /** One admitted attempt pinned to the breaker generation that admitted it. */
    public static final class Lease {
        private final String backend;
        private final long generation;
        private final State state;
        private Lease(String backend, long generation, State state) {
            this.backend = backend;
            this.generation = generation;
            this.state = state;
        }
        /** Admitted state: CLOSED for an ordinary turn, HALF_OPEN for the recovery probe. */
        public State state() { return state; }
        /** Generation that admitted this attempt; callbacks on newer generations are ignored. */
        public long generation() { return generation; }
    }

    private final Clock clock;
    private final G2CliProperties.Breaker policy;
    private final Map<String, Entry> entries = new HashMap<>();

    /** Uses an injectable clock so cooldown transitions require no sleeping in tests. */
    public G2CircuitBreaker(Clock clock, G2CliProperties.Breaker policy) {
        this.clock = clock;
        this.policy = policy;
    }

    /** Null denies admission; HALF_OPEN is returned to the single recovery probe. */
    public synchronized State acquire(String backend) {
        Lease lease = acquireLease(backend);
        return lease == null ? null : lease.state();
    }

    /** Same admission, returning the attempt lease that epoch-qualifies this turn's callbacks. */
    public synchronized Lease acquireLease(String backend) {
        Entry entry = entries.computeIfAbsent(backend, ignored -> new Entry());
        if (entry.state == State.HALF_OPEN) return null;
        if (entry.state == State.OPEN) {
            if (clock.millis() < entry.retryAt) return null;
            transition(entry, State.HALF_OPEN);
        }
        return new Lease(backend, entry.generation, entry.state);
    }

    /** A successful completion closes recovery; stale closed-turn successes cannot clear a newer OPEN. */
    public synchronized void success(String backend) {
        Entry entry = entries.get(backend);
        if (entry == null) { entries.put(backend, new Entry()); return; }
        if (entry.state != State.OPEN) close(entry);
    }

    /** Same completion for a leased attempt; an older-generation success cannot touch newer state. */
    public synchronized void success(Lease lease) {
        Entry entry = entries.get(lease.backend);
        if (entry != null && entry.generation == lease.generation && entry.state != State.OPEN)
            close(entry);
    }

    /** Quota failures open immediately; a failed half-open turn always reopens. */
    public synchronized State failure(String backend, BackendFailure.Kind kind) {
        return applyFailure(entries.computeIfAbsent(backend, ignored -> new Entry()), kind);
    }

    /** Same failure for a leased attempt; an older-generation failure cannot reopen newer state. */
    public synchronized State failure(Lease lease, BackendFailure.Kind kind) {
        Entry entry = entries.get(lease.backend);
        return entry == null || entry.generation != lease.generation
                ? entry == null ? State.CLOSED : entry.state
                : applyFailure(entry, kind);
    }

    /** An unused recovery permit must not strand the backend in HALF_OPEN. */
    public synchronized void release(String backend) {
        Entry entry = entries.get(backend);
        if (entry != null && entry.state == State.HALF_OPEN) transition(entry, State.OPEN);
    }

    /** Same release for a leased attempt; an older-generation release cannot reopen newer state. */
    public synchronized void release(Lease lease) {
        Entry entry = entries.get(lease.backend);
        if (entry != null && entry.generation == lease.generation && entry.state == State.HALF_OPEN)
            transition(entry, State.OPEN);
    }

    /** Returns the last recorded state without acquiring a recovery permit. */
    public synchronized State state(String backend) {
        Entry entry = entries.get(backend);
        return entry == null ? State.CLOSED : entry.state;
    }

    private void close(Entry entry) {
        transition(entry, State.CLOSED);
        entry.failures = 0;
        entry.retryAt = 0;
    }

    private State applyFailure(Entry entry, BackendFailure.Kind kind) {
        entry.failures++;
        if (kind == BackendFailure.Kind.USAGE_LIMIT || entry.state != State.CLOSED
                || entry.failures >= policy.getFailureThreshold()) {
            transition(entry, State.OPEN);
            long delay = kind == BackendFailure.Kind.USAGE_LIMIT
                    ? policy.getUsageLimitCooldownMs() : policy.getCooldownMs();
            entry.retryAt = Math.max(entry.retryAt, clock.millis() + delay);
        }
        return entry.state;
    }

    /** A distinct-state transition starts a new generation, staling every earlier lease. */
    private static void transition(Entry entry, State next) {
        if (entry.state == next) return;
        entry.state = next;
        entry.generation++;
    }

    private static final class Entry {
        private State state = State.CLOSED;
        private int failures;
        private long retryAt;
        private long generation;
    }
}
