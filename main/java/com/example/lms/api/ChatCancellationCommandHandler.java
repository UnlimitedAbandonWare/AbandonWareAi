package com.example.lms.api;

import com.example.lms.service.chat.ChatRunRegistry;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.stereotype.Component;

import java.util.Map;
import java.util.Objects;
import java.util.function.BooleanSupplier;

/** Owns the bounded outcome policy for one exact chat-run cancellation. */
@Component
public final class ChatCancellationCommandHandler {
    private static final Logger log = LoggerFactory.getLogger(ChatCancellationCommandHandler.class);


    public Result cancel(
            Long sessionId,
            String runToken,
            BooleanSupplier authorized,
            ChatRunRegistry runRegistry,
            Runnable stoppedMarker) {
        return cancel(sessionId, runToken, authorized, runRegistry, stoppedMarker, () -> false);
    }

    public Result cancel(Long sessionId, String runToken, BooleanSupplier authorized,
            ChatRunRegistry runRegistry, Runnable stoppedMarker, BooleanSupplier cancelDerivedExact) {
        if (sessionId == null) {
            return Result.notCancelled("session_id_required");
        }
        if (runToken == null || runToken.isBlank()) {
            return Result.notCancelled("run_not_found_or_not_cancellable");
        }
        Objects.requireNonNull(authorized, "authorized");
        Objects.requireNonNull(stoppedMarker, "stoppedMarker");
        try {
            if (!authorized.getAsBoolean()) {
                return Result.notCancelled("run_not_found_or_not_cancellable");
            }
        } catch (RuntimeException authorizationFailure) {
            return Result.notCancelled("run_not_found_or_not_cancellable");
        }
        boolean cancelled = false;
        boolean derivedCancelled = false;
        try {
            cancelled = runRegistry != null
                    && runRegistry.cancelExact(sessionId, runToken, stoppedMarker);
            // Durable owner/session/run lookup also works after the origin run's registry TTL or a restart.
            derivedCancelled = cancelDerivedExact.getAsBoolean();
        } catch (Exception cancellationFailure) {
            if (!cancelled) {
                return Result.notCancelled("cancel_failed");
            }
            log.warn("[AWX][chat-cancel] derived cancellation failed after exact stop type={}",
                    cancellationFailure.getClass().getSimpleName());
        }
        return cancelled || derivedCancelled
                ? new Result(cancelled, derivedCancelled, "cancelled")
                : Result.notCancelled("run_not_found_or_not_cancellable");
    }

    public record Result(boolean mainCancelled, boolean derivedCancelled, String reason) {
        // Compatibility for callers interested in either cancellation, not a main-run terminal receipt.
        public boolean cancelled() { return mainCancelled || derivedCancelled; }

        private static Result notCancelled(String reason) {
            return new Result(false, false, reason);
        }

        public Map<String, Object> body() {
            return Map.of("cancelled", cancelled(), "mainCancelled", mainCancelled,
                    "derivedCancelled", derivedCancelled, "reason", reason);
        }
    }
}
