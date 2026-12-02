package com.example.lms.service;

import com.example.lms.agent.search.GrokCliSunsetPolicy;
import com.example.lms.learning.gemini.GeminiGateway;
import com.example.lms.learning.gemini.GeminiGateway.SearchRescueResult;
import com.example.lms.search.TraceStore;
import org.springframework.core.env.Environment;

import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.List;
import java.util.Objects;
import java.util.concurrent.CancellationException;
import java.util.concurrent.atomic.AtomicReference;
import java.util.function.LongSupplier;

/** Selects among admitted rescue backends. Provider content stays with its adapter. */
final class ChatSearchRescueRouter {
    enum Provider {
        GEMINI_FLASH, GROK_CLI;

        Provider alternate() {
            return this == GEMINI_FLASH ? GROK_CLI : GEMINI_FLASH;
        }
    }

    enum Outcome {
        ACCEPTED, NOT_ADMITTED, SUNSET_DISABLED, BUSY, AUTH_FAILED, SUBSCRIPTION_EXPIRED, QUOTA_EXCEEDED,
        TIMEOUT, OUTAGE, INVALID_RESPONSE, POLICY_BLOCKED, CANCELLED;

        boolean stopsSearch() {
            return this == CANCELLED || this == POLICY_BLOCKED;
        }
    }

    record Reply(Outcome outcome, Instant retryAt, boolean searchObserved, int sources) {
        Reply {
            Objects.requireNonNull(outcome);
        }

        static Reply failure(Outcome outcome) {
            return new Reply(outcome, null, false, 0);
        }

        boolean usable() {
            return outcome == Outcome.ACCEPTED && searchObserved && sources > 0;
        }
    }

    @FunctionalInterface
    interface Backend {
        Reply search(Duration remaining) throws InterruptedException;
    }

    record Attempt(Provider provider, Outcome outcome, boolean backendInvoked) {}
    record Decision(Provider selected, List<Attempt> attempts) {}
    private record Turn(long sequence, Provider preferred) {}
    private record GrokAdmission(Outcome skipped, long authorizationRevision) {}

    private final Clock clock;
    private final Environment env;
    private Provider preferred = Provider.GEMINI_FLASH;
    private long turns;
    private long preferredAt;
    private Outcome grokBlockedBy;
    private Instant grokRetryAt = Instant.MIN;
    private long grokAuthorizationRevision;
    private boolean grokRunning;

    ChatSearchRescueRouter(Clock clock) {
        this(clock, null);
    }

    ChatSearchRescueRouter(Clock clock, Environment env) {
        this.clock = Objects.requireNonNull(clock);
        this.env = env;
    }

    GrokCliSunsetPolicy.Evaluation grokSunsetEvaluation() {
        return GrokCliSunsetPolicy.evaluate(env, clock.instant());
    }

    SearchRescueResult searchGemini(GeminiGateway gateway, String question, String query,
                                    boolean needed, LongSupplier remainingMillis) {
        if (gateway == null) return SearchRescueResult.skipped("PROVIDER_UNAVAILABLE", null);
        long initialBudget = remainingMillis.getAsLong();
        if (!needed || initialBudget <= 5_000) {
            return gateway.searchRescue(question, query, true, needed, initialBudget).block();
        }
        var display = new AtomicReference<SearchRescueResult>();
        Decision decision = search(true, remainingMillis, remaining -> {
            var receipt = gateway.searchRescue(question, query, true, true, remaining.toMillis()).block();
            display.set(receipt);
            return geminiOutcome(receipt);
        }, null);
        var receipt = display.get();
        recordRescueTrace(receipt, decision);
        if (decision.selected() == Provider.GEMINI_FLASH || (receipt != null && receipt.answer() == null)) {
            return receipt;
        }
        var outcome = decision.attempts().stream()
                .filter(attempt -> attempt.provider() == Provider.GEMINI_FLASH)
                .map(Attempt::outcome)
                .findFirst().orElse(Outcome.NOT_ADMITTED);
        if (receipt != null) {
            String reason = switch (outcome) {
                case TIMEOUT -> "TIMEOUT";
                case CANCELLED -> "CANCELLED";
                default -> receipt.searchObserved() ? "ATTRIBUTION_INVALID" : "SEARCH_NOT_OBSERVED";
            };
            return new SearchRescueResult(reason, receipt.allowed(), receipt.attempted(), receipt.searchObserved(),
                    false, receipt.durationMs(), receipt.requestedModel(), receipt.responseModel(), receipt.usage(), null);
        }
        if (outcome == Outcome.CANCELLED || Thread.currentThread().isInterrupted()) {
            return SearchRescueResult.skipped("CANCELLED", null);
        }
        return SearchRescueResult.skipped(
                remainingMillis.getAsLong() <= 0 ? "REQUEST_BUDGET" : "PROVIDER_UNAVAILABLE", null);
    }

    Decision search(boolean needed, LongSupplier remainingMillis, Backend gemini, Backend grok) {
        if (!needed) return new Decision(null, List.of());
        var turn = startTurn();
        var attempts = new ArrayList<Attempt>(2);
        for (Provider provider : List.of(turn.preferred(), turn.preferred().alternate())) {
            if (Thread.currentThread().isInterrupted() || remainingMillis.getAsLong() <= 0) break;
            var backend = provider == Provider.GEMINI_FLASH ? gemini : grok;
            var attempt = tryOnce(provider, backend, remainingMillis, turn.sequence());
            attempts.add(attempt);
            if (attempt.outcome() == Outcome.ACCEPTED) {
                if (provider == Provider.GEMINI_FLASH) remember(provider, turn.sequence());
                return new Decision(provider, List.copyOf(attempts));
            }
            if (attempt.outcome().stopsSearch()) break;
        }
        return new Decision(null, List.copyOf(attempts));
    }

    private synchronized Turn startTurn() {
        return new Turn(++turns, preferred);
    }

    private synchronized void remember(Provider provider, long sequence) {
        if (sequence <= preferredAt) return;
        preferredAt = sequence;
        preferred = provider;
    }

    private Attempt tryOnce(Provider provider, Backend backend, LongSupplier remainingMillis, long sequence) {
        if (backend == null) return new Attempt(provider, Outcome.NOT_ADMITTED, false);
        boolean grok = provider == Provider.GROK_CLI;
        var admission = grok ? admitGrok() : null;
        if (admission != null && admission.skipped() != null) {
            return new Attempt(provider, admission.skipped(), false);
        }
        var reply = Reply.failure(Outcome.CANCELLED);
        boolean invoked = false;
        try {
            long remaining = remainingMillis.getAsLong();
            if (remaining <= 0) {
                reply = Reply.failure(Outcome.TIMEOUT);
            } else {
                invoked = true;
                reply = assess(backend.search(Duration.ofMillis(remaining)), remainingMillis);
            }
        } catch (InterruptedException interrupted) {
            Thread.currentThread().interrupt();
        } catch (CancellationException cancelled) {
            reply = Reply.failure(Outcome.CANCELLED);
        } catch (RuntimeException failure) {
            reply = Reply.failure(Outcome.OUTAGE);
        } finally {
            if (admission != null) reply = settleGrok(admission.authorizationRevision(), reply, invoked, sequence);
        }
        return new Attempt(provider, reply.outcome(), invoked);
    }

    private Reply assess(Reply reply, LongSupplier remainingMillis) {
        if (Thread.currentThread().isInterrupted()) return Reply.failure(Outcome.CANCELLED);
        if (reply == null || reply.outcome() == Outcome.ACCEPTED && !reply.usable()) {
            return Reply.failure(Outcome.INVALID_RESPONSE);
        }
        return reply.usable() && remainingMillis.getAsLong() <= 0 ? Reply.failure(Outcome.TIMEOUT) : reply;
    }

    private void recordRescueTrace(SearchRescueResult receipt, Decision decision) {
        var sunset = grokSunsetEvaluation();
        TraceStore.put("search.rescue.grokSunsetState", sunset.reasonCode());
        if (receipt != null) {
            if (receipt.requestedModel() != null && !receipt.requestedModel().isBlank()) {
                TraceStore.put("search.rescue.requestedModel", receipt.requestedModel());
            }
            if (receipt.responseModel() != null && !receipt.responseModel().isBlank()) {
                TraceStore.put("search.rescue.actualModel", receipt.responseModel());
            }
            if (receipt.reasonCode() != null && !receipt.reasonCode().isBlank()) {
                TraceStore.put("search.rescue.fallbackReason", receipt.reasonCode());
            }
        }
        if (decision != null && decision.selected() != null) {
            TraceStore.put("search.rescue.provider", decision.selected().name().toLowerCase(java.util.Locale.ROOT));
        } else if (receipt != null && receipt.attempted()) {
            TraceStore.put("search.rescue.provider", "gemini_flash");
        }
    }

    private synchronized GrokAdmission admitGrok() {
        if (grokSunsetEvaluation().autoDisabled()) {
            return new GrokAdmission(Outcome.SUNSET_DISABLED, grokAuthorizationRevision);
        }
        if (grokBlockedBy != null && clock.instant().isBefore(grokRetryAt)) {
            return new GrokAdmission(grokBlockedBy, grokAuthorizationRevision);
        }
        if (grokRunning) return new GrokAdmission(Outcome.BUSY, grokAuthorizationRevision);
        grokRunning = true;
        return new GrokAdmission(null, grokAuthorizationRevision);
    }

    private synchronized Reply settleGrok(long authorizationRevision, Reply reply, boolean invoked, long sequence) {
        grokRunning = false;
        if (authorizationRevision != grokAuthorizationRevision && !reply.outcome().stopsSearch()) {
            return Reply.failure(Outcome.NOT_ADMITTED);
        }
        if (!invoked) return reply;
        Instant now = clock.instant();
        Instant next = switch (reply.outcome()) {
            case AUTH_FAILED, SUBSCRIPTION_EXPIRED -> Instant.MAX;
            case QUOTA_EXCEEDED -> reply.retryAt() == null ? now.plusSeconds(60)
                    : reply.retryAt().isAfter(now) ? reply.retryAt() : now.plusSeconds(1);
            case TIMEOUT, OUTAGE, INVALID_RESPONSE -> now.plusSeconds(15);
            default -> null;
        };
        if (next != null) {
            grokRetryAt = next;
            grokBlockedBy = reply.outcome();
        } else if (reply.usable()) {
            grokRetryAt = Instant.MIN;
            grokBlockedBy = null;
            remember(Provider.GROK_CLI, sequence);
        }
        return reply;
    }

    /** A caller with an independently verified renewal may reopen this lane. */
    synchronized void grokAuthorizationRestored() {
        grokAuthorizationRevision++;
        if (grokBlockedBy != Outcome.AUTH_FAILED && grokBlockedBy != Outcome.SUBSCRIPTION_EXPIRED) return;
        grokBlockedBy = null;
        grokRetryAt = Instant.MIN;
    }

    private static Reply geminiOutcome(SearchRescueResult receipt) {
        if (receipt == null) return Reply.failure(Outcome.INVALID_RESPONSE);
        if ("READY_FOR_DISPLAY".equals(receipt.reasonCode()) && receipt.attributionValid()
                && receipt.answer() != null && receipt.answer().metadata() != null) {
            return new Reply(Outcome.ACCEPTED, null, receipt.searchObserved(),
                    receipt.answer().metadata().groundingChunks().size());
        }
        return Reply.failure(switch (receipt.reasonCode()) {
            case "CANCELLED" -> Outcome.CANCELLED;
            case "ATTRIBUTION_INVALID", "PROMPT_BLOCKED", "SAFETY_BLOCKED" -> Outcome.POLICY_BLOCKED;
            case "HTTP_429", "QUOTA_COOLDOWN", "RATE_LIMIT" -> Outcome.QUOTA_EXCEEDED;
            case "HTTP_401", "HTTP_403", "MISSING_CREDENTIAL" -> Outcome.AUTH_FAILED;
            case "TIMEOUT" -> Outcome.TIMEOUT;
            case "PROVIDER_UNAVAILABLE", "HTTP_500", "HTTP_502", "HTTP_503", "HTTP_504" -> Outcome.OUTAGE;
            case "PROVIDER_DISABLED", "SEARCH_MODEL_NOT_ALLOWED", "REQUEST_BUDGET", "SEARCH_BUDGET",
                    "ALREADY_ATTEMPTED", "OPT_OUT", "EVIDENCE_SUFFICIENT" -> Outcome.NOT_ADMITTED;
            default -> Outcome.INVALID_RESPONSE;
        });
    }
}
