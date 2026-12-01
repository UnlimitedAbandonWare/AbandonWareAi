package com.example.lms.assist;

import com.example.lms.service.AcceptedSyncDelivery;
import com.example.lms.service.ChatService;
import java.time.Clock;
import java.util.List;
import java.util.Objects;
import java.util.function.BooleanSupplier;
import java.util.function.Consumer;
import java.util.function.Function;
import org.apache.commons.codec.digest.DigestUtils;
import static com.example.lms.assist.ConversateSessionService.*;

/** Projection into an existing live binding. It owns no bindings, producer or generation. */
final class DisplayAcceptedSyncProjection {
    private static final long TTL_MS = 20_000;
    private final Object monitor;
    private final Clock clock;
    private final ConversateSessionService sessions;
    private final DisplayRelay relay;
    private final Function<String, Target> lookup;
    private final BooleanSupplier enabled;
    private final Function<String, Consumer<AcceptedSyncDelivery.Accepted>> registration = this::capture;
    private long lifecycle;
    private boolean connected;

    DisplayAcceptedSyncProjection(Object monitor, Clock clock, ConversateSessionService sessions,
                                  DisplayRelay relay, Function<String, Target> lookup, BooleanSupplier enabled) {
        this.monitor = monitor;
        this.clock = clock;
        this.sessions = sessions;
        this.relay = relay;
        this.lookup = lookup;
        this.enabled = enabled;
    }

    void connect(ChatService chat) {
        synchronized (monitor) {
            if (chat == null) return;
            connected = chat.registerAcceptedSyncTarget(registration);
            lifecycle++;
        }
    }

    void disconnect(ChatService chat) {
        synchronized (monitor) {
            connected = false;
            lifecycle++;
            if (chat != null) chat.unregisterAcceptedSyncTarget(registration);
        }
    }

    private Consumer<AcceptedSyncDelivery.Accepted> capture(String rawOwner) {
        synchronized (monitor) {
            if (!connected || !enabled.getAsBoolean() || rawOwner == null || rawOwner.isBlank()
                    || "system:no-request".equals(rawOwner)) return null;
            Target target = lookup.apply(DigestUtils.sha256Hex("public-display:" + rawOwner));
            if (target == null || !"live".equals(target.channel())) return null;
            Snapshot snapshot = sessions.status(target.owner(), target.assistId());
            long generation = relay.generation(target.channel(), producer(target), true);
            if (!running(target, snapshot) || generation < 0) return null;
            var ticket = new Ticket(target, snapshot.epoch(), generation, ++target.state().revision, lifecycle);
            return accepted -> accept(ticket, accepted);
        }
    }

    private void accept(Ticket ticket, AcceptedSyncDelivery.Accepted accepted) {
        synchronized (monitor) {
            Target target = ticket.target();
            if (!valid(ticket, true) || target.state().revision != ticket.revision()) return;
            long now = clock.millis();
            if (accepted.acceptedAtEpochMs() > now || now - accepted.acceptedAtEpochMs() >= TTL_MS) return;
            String hash = DigestUtils.sha256Hex(accepted.answer());
            Projection prior = target.state().projection;
            if (prior != null && prior.eventId().equals(accepted.eventId())) return;
            String text = NovaFocusAnswerService.displayText(accepted.answer(), true).replaceAll("\\s+", " ").trim();
            if (text.isEmpty()) return;
            int count = text.codePointCount(0, text.length());
            if (count > HINT_TEXT_MAX) text = text.substring(0, text.offsetByCodePoints(0, HINT_TEXT_MAX));
            var card = new Card("SHOW", "ANSWER", text, List.of(), accepted.acceptedAtEpochMs() + TTL_MS,
                    accepted.eventId(), List.of(), ConversateAnswerPipeline.detailPages(text));
            target.state().projection = new Projection(ticket, accepted.eventId(), hash, accepted.metadata(), card);
        }
    }

    DisplayContentView.TextCard hint(String owner, Snapshot snapshot, DisplayContentView.TextCard fallback) {
        synchronized (monitor) {
            Target target = lookup.apply(owner);
            if (target == null) return fallback;
            Projection projection = target.state().projection;
            if (projection == null) return fallback;
            if (!valid(projection.ticket(), false) || !running(target, snapshot)) {
                target.state().projection = null;
                return fallback;
            }
            var card = DisplayContentView.card(projection.card(), clock.millis());
            if (card == null) target.state().projection = null;
            return card == null ? fallback : card;
        }
    }

    void invalidate(State state) {
        state.revision++;
        state.projection = null;
    }

    private boolean valid(Ticket ticket, boolean requirePresence) {
        Target target = ticket.target();
        Target current = lookup.apply(target.owner());
        if (!connected || !enabled.getAsBoolean() || lifecycle != ticket.lifecycle()
                || current == null || current.identity() != target.identity()
                || !Objects.equals(current.assistId(), target.assistId())
                || !Objects.equals(current.client(), target.client())
                || !Objects.equals(current.channel(), target.channel())) return false;
        Snapshot snapshot = sessions.status(target.owner(), target.assistId());
        return snapshot.epoch() == ticket.epoch() && running(target, snapshot)
                && relay.generation(target.channel(), producer(target), requirePresence) == ticket.generation();
    }

    private boolean running(Target target, Snapshot snapshot) {
        return "RUNNING".equals(snapshot.state()) && sessions.hintsEnabled(target.owner(), target.assistId());
    }

    private static DisplayRelay.Producer producer(Target target) {
        return new DisplayRelay.Producer(target.owner(), target.client(), target.assistId());
    }

    record Target(Object identity, String owner, String assistId, String client, String channel, State state) {
        @Override public String toString() { return "AcceptedTarget[redacted]"; }
    }

    static final class State {
        private long revision;
        private Projection projection;
    }

    private record Ticket(Target target, long epoch, long generation, long revision, long lifecycle) {
        @Override public String toString() { return "AcceptedTicket[redacted]"; }
    }

    private record Projection(Ticket ticket, String eventId, String answerHash,
                              AcceptedSyncDelivery.Metadata metadata, Card card) {
        @Override public String toString() { return "AcceptedProjection[redacted]"; }
    }
}
