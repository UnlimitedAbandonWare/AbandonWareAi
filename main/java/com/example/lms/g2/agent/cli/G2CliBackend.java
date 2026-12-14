package com.example.lms.g2.agent.cli;

import java.time.Duration;
import java.util.List;

/**
 * One answering backend in the Even/G2 conversation chain (codex CLI, agy CLI, devin CLI, in-server API path).
 * Contract written by Grok Bot (even3) so adapters, manager and tests can be built in parallel.
 * Implementations must never log keys/tokens/prompt bodies and must kill any child process on timeout.
 */
public interface G2CliBackend {
    /** Stable id used in config/logs: "codex", "agy", "devin", "api". */
    String id();

    /** Cheap local probe (binary present, auth file/config readable...). Must not call a model; must finish in about 2 s. */
    Health probe();

    /** Blocking. Must return within {@code timeout} or throw {@link BackendFailure.Kind#TIMEOUT}. */
    Answer answer(Turn turn, Duration timeout) throws BackendFailure;

    record Health(boolean available, String detail) {}

    /** role is "user" or "assistant"; content already clipped by the memory store. */
    record Message(String role, String content) {
        @Override public String toString() { return "G2Message[redacted]"; }
    }

    /**
     * sessionKey is server-owned and stable per Even credential (never the raw token).
     * recent = previous turns, oldest first, WITHOUT the current question.
     */
    record Turn(String sessionKey, String question, List<Message> recent, String persona, boolean webSearch) {
        public Turn { recent = recent == null ? List.of() : List.copyOf(recent); }
        @Override public String toString() { return "G2Turn[redacted]"; }
    }

    record Answer(String content, String backendId, String model, long elapsedMs,
                  String fallbackReason, List<String> usedEvidenceIds,
                  @com.fasterxml.jackson.annotation.JsonIgnore String recallContent) {
        public Answer(String content, String backendId, String model, long elapsedMs,
                      String fallbackReason, List<String> usedEvidenceIds) {
            this(content, backendId, model, elapsedMs, fallbackReason, usedEvidenceIds, content);
        }

        public Answer(String content, String backendId, String model, long elapsedMs) {
            this(content, backendId, model, elapsedMs, "none", List.of());
        }
        public Answer {
            fallbackReason = fallbackReason == null ? "none" : fallbackReason;
            usedEvidenceIds = usedEvidenceIds == null ? List.of() : List.copyOf(usedEvidenceIds);
        }
        public boolean memoryEligible() { return "none".equals(fallbackReason); }
        @Override public String toString() { return "G2Answer[redacted]"; }
    }
}
