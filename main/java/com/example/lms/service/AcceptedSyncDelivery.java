package com.example.lms.service;

import com.example.lms.dto.ChatResponseDto;
import com.example.lms.dto.RagEvidenceMetadata;
import dev.langchain4j.model.output.FinishReason;
import java.util.List;
import java.util.concurrent.atomic.AtomicReference;
import java.util.function.Consumer;
import reactor.core.scheduler.Scheduler;

/** Request-local handoff of an already persisted sync answer; never generates an answer. */
public final class AcceptedSyncDelivery {
    private static final org.slf4j.Logger LOG = org.slf4j.LoggerFactory.getLogger(AcceptedSyncDelivery.class);
    private final Consumer<Accepted> target;
    private final Scheduler scheduler;
    private final AtomicReference<Snapshot> captured = new AtomicReference<>();

    AcceptedSyncDelivery(Consumer<Accepted> target, Scheduler scheduler) {
        this.target = target;
        this.scheduler = scheduler;
    }

    /** Preserve canonical metadata before the native wire envelope intentionally drops it. */
    public void capture(ChatResponseDto response, ChatResult.ProviderCompletion receipt,
                        String causeEventId, boolean persistedAndVisible) {
        if (target == null || !persistedAndVisible || response == null || receipt == null
                || receipt.finishReason() != FinishReason.STOP || receipt.observedModel() == null
                || receipt.observedModel().isBlank() || "unknown".equalsIgnoreCase(receipt.observedModel())
                || response.getContent() == null || response.getContent().isBlank()) return;
        try {
            var metadata = new Metadata(response.getModelUsed(), receipt.observedModel(),
                    response.isRagUsed(), response.getEvidence());
            captured.compareAndSet(null, new Snapshot(causeEventId, System.currentTimeMillis(),
                    response.getContent(), metadata));
        } catch (RuntimeException unavailable) {
            LOG.debug("accepted sync metadata unavailable");
        }
    }

    /** Schedule once after the existing durable boundary, without delaying the HTTP handoff. */
    public void deliver(boolean durableAccepted, String eventId) {
        Snapshot snapshot = captured.getAndSet(null);
        if (!durableAccepted || snapshot == null || eventId == null || scheduler == null) return;
        var accepted = new Accepted(eventId, snapshot.causeEventId(), snapshot.acceptedAtEpochMs(),
                snapshot.answer(), snapshot.metadata());
        try {
            scheduler.schedule(() -> {
                try { target.accept(accepted); }
                catch (RuntimeException unavailable) { LOG.debug("accepted sync target unavailable"); }
            });
        } catch (RuntimeException unavailable) {
            LOG.debug("accepted sync scheduling unavailable");
        }
    }

    /** Immutable canonical metadata; display shaping cannot change the original response. */
    public record Metadata(String modelUsed, String observedModel, boolean ragUsed,
                           List<RagEvidenceMetadata> evidence) {
        public Metadata { evidence = evidence == null ? List.of() : List.copyOf(evidence); }
        @Override public String toString() { return "AcceptedMetadata[redacted]"; }
    }

    /** One server-issued completion identity and its accepted, unmodified answer. */
    public record Accepted(String eventId, String causeEventId, long acceptedAtEpochMs,
                           String answer, Metadata metadata) {
        @Override public String toString() { return "AcceptedSync[redacted]"; }
    }

    private record Snapshot(String causeEventId, long acceptedAtEpochMs, String answer, Metadata metadata) {
        @Override public String toString() { return "AcceptedSnapshot[redacted]"; }
    }
}
