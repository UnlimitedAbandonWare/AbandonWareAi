package com.example.lms.g2.agent.cli;

/** Classified backend failure; message must be safe to log (no keys, no prompt text). */
public final class BackendFailure extends Exception {
    private static final long serialVersionUID = 1L;

    public enum Kind {
        /** Per-turn deadline hit. */ TIMEOUT,
        /** Usage/rate/quota limit (exit code or output). Open the breaker with a long cooldown. */ USAGE_LIMIT,
        /** Login expired / not signed in. */ AUTH,
        /** Service discontinued / model retired / 5xx outage. */ SHUTDOWN,
        /** Binary missing, cannot spawn, probe failed. */ UNAVAILABLE,
        /** Process ended 0 but output empty/garbage/not an answer. */ BAD_OUTPUT,
        /** Anything else. */ OTHER
    }

    private final Kind kind;
    private final Integer exitCode;

    public BackendFailure(Kind kind, String safeMessage, Integer exitCode) {
        super(safeMessage);
        this.kind = kind;
        this.exitCode = exitCode;
    }

    public Kind kind() { return kind; }
    public Integer exitCode() { return exitCode; }
}